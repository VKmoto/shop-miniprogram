"""Этап 8: лёгкий нагрузочный тест на 10 магазинов.

Создаём 10 фиктивных магазинов в реестре (все tenant DB указывают на ту же
тестовую БД — физическое разделение в CI не эмулируем, контракты те же) и
проверяем, что рантайм/воркер/планировщик корректно обслуживают 10 арендаторов:
resolve по Host, active_contexts, scheduler ставит задачи каждому, outbox-воркер
обрабатывает события каждого магазина.
"""
from __future__ import annotations

import os
from urllib.parse import unquote, urlparse

import pytest
import pytest_asyncio

from shop.control.crypto import generate_master_key
from shop.control.models import ControlBase
from shop.control.registry import BotSpec, create_tenant
from shop.control.runtime import TenantRuntime
from shop.db.models import Base
from shop.db.session import Database
from shop.outbox.scheduler import TenantScheduler
from shop.outbox.worker import TenantOutboxWorker

TEST_URL = os.environ.get("TEST_DATABASE_URL", "")

pytestmark = pytest.mark.skipif(
    not TEST_URL, reason="TEST_DATABASE_URL не задан — интеграционные тесты пропущены"
)

TENANTS = 10


def _db_params():
    parsed = urlparse(TEST_URL)
    return {
        "db_host": parsed.hostname or "localhost",
        "db_port": parsed.port or 5432,
        "db_name": (parsed.path or "/shop_test").lstrip("/"),
        "db_user": unquote(parsed.username or "shop"),
        "db_password": unquote(parsed.password or "shop"),
    }


@pytest_asyncio.fixture
async def control_db():
    database = Database(TEST_URL)
    async with database._engine.begin() as conn:
        await conn.run_sync(ControlBase.metadata.drop_all)
        await conn.run_sync(ControlBase.metadata.create_all)
        # tenant-таблицы (outbox_events, webhook_inbox) в той же тестовой БД
        await conn.run_sync(Base.metadata.create_all)
    yield database
    await database.dispose()


def _bot_specs(i: int):
    return [BotSpec(platform="telegram", token=f"tg-{i}-token", owner_id=str(100 + i))]


async def _seed_tenants(control_db, key: str):
    async with control_db.session() as session:
        for i in range(TENANTS):
            await create_tenant(
                session,
                slug=f"shop{i}",
                name=f"Shop {i}",
                bots=_bot_specs(i),
                status="active",
                master_key=key,
                **_db_params(),
            )


class FakeDispatcher:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def supports(self, platform: str) -> bool:
        return platform in ("telegram", "max")

    async def process_now(self, platform: str, raw: dict) -> bool:
        self.calls.append((platform, raw))
        return True


async def _noop(ctx, payload, event) -> None:
    """Пустой обработчик для нагрузочного события test.ping."""
    return None


class FakeRuntime:
    """Обёртка над настоящим TenantRuntime для outbox-воркера."""

    def __init__(self, runtime: TenantRuntime, dispatcher: FakeDispatcher) -> None:
        self._runtime = runtime
        self._dispatcher = dispatcher

    async def active_contexts(self):
        return await self._runtime.active_contexts()

    def get_dispatcher(self, ctx):
        return self._dispatcher


async def test_runtime_resolves_all_tenants(control_db, monkeypatch):
    monkeypatch.setenv("PLATFORM_DOMAIN", "aikeybot.ru")
    key = generate_master_key()
    await _seed_tenants(control_db, key)

    legacy = Database(TEST_URL)
    control = Database(TEST_URL)
    runtime = TenantRuntime(legacy, legacy_slug="shop", control_db=control, master_key=key)
    try:
        contexts = await runtime.active_contexts()
        assert len(contexts) == TENANTS
        slugs = {ctx.slug for ctx in contexts}
        assert slugs == {f"shop{i}" for i in range(TENANTS)}
        # resolve по host каждого магазина
        for i in range(TENANTS):
            ctx = await runtime.resolve_host(f"shop{i}.aikeybot.ru")
            assert ctx is not None and ctx.slug == f"shop{i}"
        # неизвестный host — None
        assert await runtime.resolve_host("ghost.aikeybot.ru") is None
    finally:
        await runtime.close()
        await legacy.dispose()


async def test_scheduler_enqueues_for_all_tenants(control_db, monkeypatch):
    monkeypatch.setenv("PLATFORM_DOMAIN", "aikeybot.ru")
    key = generate_master_key()
    await _seed_tenants(control_db, key)

    legacy = Database(TEST_URL)
    control = Database(TEST_URL)
    runtime = TenantRuntime(legacy, legacy_slug="shop", control_db=control, master_key=key)
    try:
        scheduler = TenantScheduler(runtime)
        result = await scheduler.tick()
        # reminders + cleanup на каждый магазин
        assert result["tenants"] == TENANTS
        assert result["enqueued"] == TENANTS * 2
        # повторный тик в тот же период — дублей нет
        assert (await scheduler.tick())["enqueued"] == 0
    finally:
        await runtime.close()
        await legacy.dispose()


async def test_outbox_worker_processes_all_tenants(control_db, monkeypatch):
    monkeypatch.setenv("PLATFORM_DOMAIN", "aikeybot.ru")
    key = generate_master_key()
    await _seed_tenants(control_db, key)

    legacy = Database(TEST_URL)
    control = Database(TEST_URL)
    runtime = TenantRuntime(legacy, legacy_slug="shop", control_db=control, master_key=key)
    try:
        contexts = await runtime.active_contexts()
        # очищаем общий outbox от событий предыдущих тестов (БД одна на все магазины)
        from shop.outbox import repo as outbox_repo

        async with contexts[0].database.session() as session:
            from shop.db.models import OutboxEvent

            await session.execute(
                __import__("sqlalchemy").delete(OutboxEvent)
            )
        # кладём по одному событию в outbox каждого магазина
        for ctx in contexts:
            async with ctx.database.session() as session:
                await outbox_repo.enqueue(session, "test.ping", {"slug": ctx.slug})
        dispatcher = FakeDispatcher()
        worker = TenantOutboxWorker(
            FakeRuntime(runtime, dispatcher),
            handlers={
                "test.ping": _noop,
                "tenant.reminders": _noop,
                "tenant.cleanup": _noop,
            },
        )
        result = await worker.tick()
        assert result["tenants"] == TENANTS
        assert result["processed"] == TENANTS
    finally:
        await runtime.close()
        await legacy.dispose()