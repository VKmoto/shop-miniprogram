"""Интеграционные тесты outbox/webhook_inbox/воркера на настоящей Postgres."""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from sqlalchemy import select

from shop.db.models import Base, OutboxEvent, WebhookInbox
from shop.db.session import Database
from shop.outbox import repo as outbox_repo
from shop.outbox.ingest import ingest_webhook, update_key
from shop.outbox.scheduler import TenantScheduler
from shop.outbox.worker import TenantOutboxWorker
from shop.tenant_runtime import TenantContext

TEST_URL = os.environ.get("TEST_DATABASE_URL", "")

pytestmark = pytest.mark.skipif(
    not TEST_URL, reason="TEST_DATABASE_URL не задан — интеграционные тесты пропущены"
)


@pytest_asyncio.fixture
async def db():
    database = Database(TEST_URL)
    async with database._engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield database
    await database.dispose()


def _ctx(db: Database, slug: str = "linda") -> TenantContext:
    return TenantContext(
        tenant_id="tenant-1",
        slug=slug,
        name="Linda",
        primary_host=f"{slug}.aikeybot.ru",
        database=db,
        telegram_token="tg-token",
        telegram_owner_id="42",
        max_token="max-token",
        max_owner_id="7",
        webhook_secrets={"telegram": "tg-secret", "max": "max-secret"},
        features={"agent_api": True},
    )


class FakeDispatcher:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def supports(self, platform: str) -> bool:
        return platform in ("telegram", "max")

    async def process_now(self, platform: str, raw: dict) -> bool:
        self.calls.append((platform, raw))
        return True


class FakeRuntime:
    def __init__(self, ctx: TenantContext, dispatcher: FakeDispatcher) -> None:
        self.ctx = ctx
        self.dispatcher = dispatcher

    async def active_contexts(self):
        return [self.ctx]

    def get_dispatcher(self, ctx):
        return self.dispatcher


async def test_ingest_deduplicates_webhook(db):
    raw = {"update_id": 1001, "message": {"message_id": 5, "from": {"id": 1},
                                          "chat": {"id": 1}, "text": "hi"}}
    async with db.session() as session:
        first = await ingest_webhook(session, "telegram", raw)
    async with db.session() as session:
        second = await ingest_webhook(session, "telegram", raw)
    assert first is not None
    assert second is None
    async with db.session() as session:
        inbox = await session.scalar(select(WebhookInbox))
        event = await session.get(OutboxEvent, first)
        assert inbox is not None
        assert event is not None
        assert event.event_type == "webhook.update"
        assert event.status == "pending"
        assert event.payload["inbox_id"] == inbox.id


async def test_claim_and_retry_dead_letter(db):
    async with db.session() as session:
        event = await outbox_repo.enqueue(session, "test.job", {"x": 1}, max_attempts=2)
        event_id = event.id
    async with db.session() as session:
        claimed = await outbox_repo.claim_batch(session, limit=10)
        assert [e.id for e in claimed] == [event_id]
        assert claimed[0].status == "processing"
        assert claimed[0].attempts == 1
    # после ошибки доступно повторно, но available_at в будущем
    async with db.session() as session:
        e = await session.get(OutboxEvent, event_id)
        await outbox_repo.mark_failed(session, e, "boom")
        assert e.status == "pending"
        assert e.last_error == "boom"
        assert e.attempts == 1
    # эмулируем наступление ретрая
    async with db.session() as session:
        e = await session.get(OutboxEvent, event_id)
        e.available_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    async with db.session() as session:
        claimed = await outbox_repo.claim_batch(session, limit=10)
        assert len(claimed) == 1
        assert claimed[0].attempts == 2
    async with db.session() as session:
        e = await session.get(OutboxEvent, event_id)
        await outbox_repo.mark_failed(session, e, "boom2")
        assert e.status == "failed"


async def test_worker_processes_webhook_and_marks_inbox(db):
    raw = {"update_id": 2001, "message": {"message_id": 7, "from": {"id": 42},
                                          "chat": {"id": 42}, "text": "start"}}
    async with db.session() as session:
        await ingest_webhook(session, "telegram", raw)
    ctx = _ctx(db)
    dispatcher = FakeDispatcher()
    worker = TenantOutboxWorker(FakeRuntime(ctx, dispatcher))
    result = await worker.tick()
    assert result["processed"] == 1
    assert dispatcher.calls == [("telegram", raw)]
    async with db.session() as session:
        inbox = await session.scalar(select(WebhookInbox))
        event = await session.scalar(select(OutboxEvent))
        assert inbox.status == "processed"
        assert event.status == "done"


async def test_scheduler_enqueues_once_per_period(db):
    ctx = _ctx(db)
    runtime = FakeRuntime(ctx, FakeDispatcher())
    scheduler = TenantScheduler(runtime)
    now = datetime(2026, 12, 16, 21, 0, tzinfo=timezone.utc)
    assert (await scheduler.tick(now))["enqueued"] == 2
    assert (await scheduler.tick(now))["enqueued"] == 0
    assert (await scheduler.tick(now + timedelta(hours=1)))["enqueued"] == 1


def test_update_key_is_stable():
    raw = {"update_id": 55, "message": {"message_id": 1}}
    assert update_key("telegram", raw) == "update:55"
    max_raw = {"update_type": "message_created", "message": {"body": {"mid": "m1"}}}
    assert update_key("max", max_raw) == "message:m1"


def test_long_max_callback_key_fits_varchar_255():
    """MAX callback_id длиннее 100 символов — ключ должен влезать в VARCHAR(255).

    Инцидент 2026-12-17: dedupe_key «webhook:max::callback:<id>» не влезал в
    VARCHAR(128), вставка outbox_events падала с DataError, вебхук отдавал 500,
    и кнопка «Мои заказы» в MAX молчала. Колонки расширены до VARCHAR(255)
    (миграция 0019_widen_dedupe_keys), ключ остаётся полным и уникальным.
    """
    from shop.outbox.ingest import max_update_key

    long_id = "f" * 120
    raw = {"update_type": "message_callback", "callback": {"callback_id": long_id}}
    key = max_update_key(raw)
    assert key.startswith("callback:")
    full = f"webhook:max::{key}"
    assert len(full) <= 255
    # разные длинные id дают разные ключи (уникальность сохранена)
    other = f"webhook:max::callback:{'g' * 120}"
    assert full != other


async def test_expired_lease_is_reclaimed_after_worker_death(db):
    """Убитый воркер не теряет задачу: аренда истекает — событие захватывается снова."""
    async with db.session() as session:
        event = await outbox_repo.enqueue(session, "test.job", {"x": 1})
        event_id = event.id
    # воркер захватил событие и «умер» (аренда 1 секунда, статус processing)
    async with db.session() as session:
        claimed = await outbox_repo.claim_batch(session, limit=10, lease_seconds=1)
        assert [e.id for e in claimed] == [event_id]
        assert claimed[0].status == "processing"
    # другой воркер видит занятую задачу и НЕ берёт её (аренда ещё жива)
    async with db.session() as session:
        assert await outbox_repo.claim_batch(session, limit=10) == []
    # аренда истекла — задача возвращается в очередь и обрабатывается заново
    async with db.session() as session:
        e = await session.get(OutboxEvent, event_id)
        e.locked_until = datetime.now(timezone.utc) - timedelta(seconds=1)
    async with db.session() as session:
        claimed = await outbox_repo.claim_batch(session, limit=10)
        assert [e.id for e in claimed] == [event_id]
        assert claimed[0].attempts == 2
        assert claimed[0].status == "processing"
    # после успешной обработки событие закрывается
    async with db.session() as session:
        e = await session.get(OutboxEvent, event_id)
        await outbox_repo.mark_done(session, e)
    async with db.session() as session:
        e = await session.get(OutboxEvent, event_id)
        assert e.status == "done"
        assert e.locked_until is None
