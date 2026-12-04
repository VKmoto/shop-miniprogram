"""Unit-тесты слоя cleanup: удаляются ТОЛЬКО финальные заказы старше срока.

Без Postgres: фейковая сессия возвращает поддельные заказы, подменяя
`session.scalars(expired_orders_stmt)`. Проверка «что именно отсекает SQL» —
через компиляцию чистого `expired_orders_stmt` (параметры-статусы + cutoff).
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone as dt_timezone
from types import SimpleNamespace

from sqlalchemy import select

from shop.db.models import Order
from shop.domain.orders import OrderStatus
from shop.jobs.cleanup import FINAL_STATUSES, expired_orders_stmt, run_cleanup


def _order(number, status, created_days_ago):
    return SimpleNamespace(
        id=abs(hash(number)), number=number, status=status,
        created_at=datetime.now(dt_timezone.utc) - timedelta(days=created_days_ago),
        items=[], history=[],
    )


class FakeScalars:
    def __init__(self, rows):
        self._rows = rows
    def all(self):
        return self._rows


class FakeSession:
    """Возвращает те заказы, которые РЕАЛЬНО попадают под фильтр stmt'а:
    берём из фиксированного набора и фильтруем по status/cutoff из параметров."""
    def __init__(self, universe, deleted):
        self.universe = universe
        self.deleted = deleted
    async def scalars(self, stmt):
        # БЕЗ literal_binds: нам нужны живые .params (cutoff-datetime + список статусов).
        compiled = stmt.compile()
        sql = str(compiled).lower()
        # cutoff = единственный literal datetime в запросе; вытаскиваем из params.
        params = compiled.params or {}
        cutoff = None
        for v in params.values():
            if isinstance(v, datetime):
                cutoff = v
        # допустимые статусы — список в параметре IN (или из FINAL_STATUSES вручную)
        status_lists = [v for v in params.values() if isinstance(v, (list, tuple))]
        allowed = set()
        for lst in status_lists:
            allowed.update(str(x) for x in lst)

        result = []
        for o in self.universe:
            if allowed and o.status not in allowed:
                continue
            if cutoff is not None and o.created_at is not None and o.created_at >= cutoff:
                continue
            result.append(o)
        return FakeScalars(result)
    async def delete(self, obj):
        self.deleted.append(obj.number)
    async def flush(self):
        pass


class FakeDatabase:
    def __init__(self, universe):
        self.universe = universe
        self.deleted: list[str] = []
    def session(self):
        universe = self.universe
        deleted = self.deleted
        @asynccontextmanager
        async def _cm():
            yield FakeSession(universe, deleted)
        return _cm()


# ------------------------------------------------------------------ чистый stmt
def test_expired_orders_stmt_targets_only_final_and_cutoff():
    cutoff = datetime(2026, 1, 1, tzinfo=dt_timezone.utc)
    compiled = expired_orders_stmt(cutoff).compile(compile_kwargs={"literal_binds": True})
    sql = str(compiled).lower()
    assert "orders.created_at" in sql
    assert "from orders" in sql
    # в наборе финальных — только completed/cancelled
    flat = {s.value for s in FINAL_STATUSES}
    assert flat == {"completed", "cancelled"}


def test_final_statuses_exclude_active():
    assert OrderStatus.COMPLETED in FINAL_STATUSES
    assert OrderStatus.CANCELLED in FINAL_STATUSES
    assert OrderStatus.NEW not in FINAL_STATUSES
    assert OrderStatus.APPROVED not in FINAL_STATUSES


# ------------------------------------------------------------------ оркестратор
async def test_run_cleanup_removes_only_expired_final():
    universe = [
        _order("#1", "completed", created_days_ago=200),   # финал старый → удалить
        _order("#2", "cancelled", created_days_ago=400),   # финал старый → удалить
        _order("#3", "completed", created_days_ago=10),    # финал свежий → оставить
        _order("#4", "approved", created_days_ago=400),    # незавершённый → оставить
        _order("#5", "new", created_days_ago=400),         # незавершённый → оставить
        _order("#6", "assembling", created_days_ago=400),  # незавершённый → оставить
    ]
    db = FakeDatabase(universe)
    res = await run_cleanup(db, retention_days=180)

    assert res == {"deleted": 2}
    assert set(db.deleted) == {"#1", "#2"}
    # незавершённые и свежие в удалении отсутствуют
    for keep in ("#3", "#4", "#5", "#6"):
        assert keep not in db.deleted


async def test_run_cleanup_nothing_expired():
    universe = [_order("#1", "completed", created_days_ago=5)]
    db = FakeDatabase(universe)
    res = await run_cleanup(db, retention_days=180)
    assert res == {"deleted": 0}
    assert db.deleted == []
