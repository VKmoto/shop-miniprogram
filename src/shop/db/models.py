"""Модели SQLAlchemy 2 (асинхронные). Схема — SPEC.md §2.

Почему PostgreSQL и не SQLite: эфемерная ФС Amvera теряет файл БД; плюс нужны
JSONB (атрибуты доставки), NUMERIC (деньги) и pg_trgm (поиск товаров).
Время храним в UTC (timezone=True); показываем через kit.timefmt по TIMEZONE.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone as dt_timezone
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(dt_timezone.utc)


class Base(DeclarativeBase):
    pass


# ------------------------------------------------------------------ аккаунты
class PlatformAccount(Base):
    """Аккаунт человека в конкретном мессенджере (TG и MAX — разные аккаунты)."""

    __tablename__ = "platform_accounts"
    __table_args__ = (UniqueConstraint("platform", "external_id", name="uq_account_platform_ext"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    platform: Mapped[str] = mapped_column(String(16))          # telegram | max
    external_id: Mapped[str] = mapped_column(String(64))       # id в мессенджере (TEXT под обе)
    display_name: Mapped[Optional[str]] = mapped_column(String(255))
    username: Mapped[Optional[str]] = mapped_column(String(64))
    photo_url: Mapped[Optional[str]] = mapped_column(Text)
    phone: Mapped[Optional[str]] = mapped_column(String(32))
    profile_link: Mapped[Optional[str]] = mapped_column(Text)
    contact_shared: Mapped[bool] = mapped_column(Boolean, default=False)
    person_id: Mapped[Optional[int]] = mapped_column(ForeignKey("people.id"))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Person(Base):
    """Человек: агрегат аккаунтов + признак владельца."""

    __tablename__ = "people"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    is_owner: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ------------------------------------------------------------------ каталог
class Category(Base):
    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    parent_id: Mapped[Optional[int]] = mapped_column(ForeignKey("categories.id"))
    name: Mapped[str] = mapped_column(String(120))
    emoji: Mapped[Optional[str]] = mapped_column(String(8))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    children: Mapped[list["Category"]] = relationship(
        "Category", back_populates="parent",
        cascade="all, delete-orphan",
    )
    parent: Mapped[Optional["Category"]] = relationship(
        "Category", back_populates="children", remote_side=[id]
    )


class Product(Base):
    __tablename__ = "products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    category_id: Mapped[Optional[int]] = mapped_column(ForeignKey("categories.id"))
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    stock: Mapped[Optional[int]] = mapped_column(Integer)      # NULL = учёт не ведём
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    hidden_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    media: Mapped[list["ProductMedia"]] = relationship(
        back_populates="product", cascade="all, delete-orphan", order_by="ProductMedia.sort_order"
    )
    variants: Mapped[list["ProductVariant"]] = relationship(
        back_populates="product", cascade="all, delete-orphan",
        order_by="ProductVariant.position",
    )


class ProductVariant(Base):
    """Фасовка товара: «100 г», «1 кг», «250 мл».

    Один товар может продаваться в нескольких фасовках; у каждой своя цена и
    остаток. Покупатель набирает несколько фасовок за один заход, поэтому в
    корзине позиция = товар + фасовка.

    У товара БЕЗ фасовок цена и остаток берутся из products (старое поведение) —
    поэтому поле не обязательное и ничего не ломает.
    """

    __tablename__ = "product_variants"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    label: Mapped[str] = mapped_column(String(64))          # «100 г», «1 кг», «250 мл», «1 л»
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    stock: Mapped[Optional[int]] = mapped_column(Integer)   # NULL = учёт не ведём
    position: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    product: Mapped["Product"] = relationship(back_populates="variants")
    media: Mapped[list["ProductMedia"]] = relationship(
        back_populates="variant", cascade="all, delete-orphan",
        order_by="ProductMedia.sort_order",
    )


class ProductMedia(Base):
    """Медиа живёт в мессенджерах; в базе только идентификаторы (SPEC §2.5)."""

    __tablename__ = "product_media"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # product_id NULL ⇒ это не медиа товара, а обложка промо-сообщения (SPEC §6.6):
    # её на себя ссылает promo_messages.cover_media_id и она не должна удаляться
    # вместе с товаром (у неё товара просто нет).
    product_id: Mapped[Optional[int]] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"))
    # variant_id NULL ⇒ фото самого товара; заполнено ⇒ фото конкретной фасовки
    # (конфеты / плитка / бутылка). Если у фасовки фото нет — витрина показывает
    # фото товара, поэтому поле необязательное.
    variant_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("product_variants.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(8))               # photo | video
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    tg_file_id: Mapped[Optional[str]] = mapped_column(Text)
    tg_file_unique_id: Mapped[Optional[str]] = mapped_column(String(64))
    max_token: Mapped[Optional[str]] = mapped_column(Text)
    # mid сообщения мессенджера, где опубликовано это медиа (MAX: GET /messages
    # нужен message_id, чтобы найти свежую ссылку на фото; без него фото в
    # мини-аппе не показывалось — эндпоинт /videos/{token} принимает только видео).
    messenger_mid: Mapped[Optional[str]] = mapped_column(String(128))
    width: Mapped[Optional[int]] = mapped_column(Integer)
    height: Mapped[Optional[int]] = mapped_column(Integer)
    duration: Mapped[Optional[int]] = mapped_column(Integer)
    is_broken: Mapped[bool] = mapped_column(Boolean, default=False)
    # Постер видео: кадр-обложка, который мессенджер делает сам. Хранится как
    # отдельная строка-фото, но в галерею не попадает — только как «первый кадр»
    # для превью и плеера (иначе в списках видно пустое место и мигает плеер).
    is_poster: Mapped[bool] = mapped_column(Boolean, default=False)
    # К какому видео относится постер (для видео-строки; NULL у обычных фото)
    poster_for_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("product_media.id", ondelete="CASCADE"), index=True
    )

    product: Mapped["Product"] = relationship(back_populates="media")
    variant: Mapped[Optional["ProductVariant"]] = relationship(back_populates="media")


# ------------------------------------------------------------------ заказы
class ApiAgent(Base):
    """Внешний агент (ассистент покупателя или владельца).

    Токен хранится только хешем; владелец может отозвать его мгновенно.
    Включение типов агентов и режим подтверждения заказа — в настройках
    (`settings["agents"]`), а не здесь: это политика магазина, а не свойство
    конкретного агента.
    """

    __tablename__ = "api_agents"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), default="")
    kind: Mapped[str] = mapped_column(String(16), default="buyer", index=True)  # buyer|owner
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    token_hint: Mapped[str] = mapped_column(String(16), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    number: Mapped[str] = mapped_column(String(24), unique=True)   # #2026-000123
    person_id: Mapped[Optional[int]] = mapped_column(ForeignKey("people.id"))
    account_id: Mapped[Optional[int]] = mapped_column(ForeignKey("platform_accounts.id"))
    # NULL = заказ сделал человек; иначе — агент (видно владелице в админке)
    agent_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("api_agents.id", ondelete="SET NULL"), index=True
    )
    platform: Mapped[Optional[str]] = mapped_column(String(16))     # telegram|max|manual
    source: Mapped[str] = mapped_column(String(32), default="miniapp")  # + phone|other|promo_код
    status: Mapped[str] = mapped_column(String(16), default="new", index=True)
    customer_name: Mapped[str] = mapped_column(String(255), default="")
    customer_phone: Mapped[str] = mapped_column(String(32), default="")
    delivery: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)  # ФИО/адрес/вариант
    comment: Mapped[str] = mapped_column(Text, default="")
    paid: Mapped[bool] = mapped_column(Boolean, default=False)
    total: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("0"))
    checkout_token: Mapped[Optional[str]] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_activity_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )  # таймер «не собирается N дней»

    items: Mapped[list["OrderItem"]] = relationship(
        back_populates="order", cascade="all, delete-orphan"
    )
    history: Mapped[list["OrderStatusHistory"]] = relationship(
        back_populates="order", cascade="all, delete-orphan", order_by="OrderStatusHistory.created_at"
    )
    messages: Mapped[list["OrderMessage"]] = relationship(
        back_populates="order", cascade="all, delete-orphan",
        order_by="OrderMessage.created_at",
    )


class OrderItem(Base):
    """Позиция: снапшоты цены/названия на момент заказа (SPEC §2.7)."""

    __tablename__ = "order_items"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[Optional[int]] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"))
    # фасовка (если товар продавался в вариантах); SET NULL — история остаётся,
    # название и цена уже зафиксированы в снапшотах ниже.
    variant_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("product_variants.id", ondelete="SET NULL")
    )
    title_snap: Mapped[str] = mapped_column(String(255))
    price_snap: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    qty: Mapped[int] = mapped_column(Integer, default=1)

    order: Mapped["Order"] = relationship(back_populates="items")
    checklist: Mapped[list["OrderItemChecklist"]] = relationship(
        back_populates="item", cascade="all, delete-orphan"
    )


class OrderStatusHistory(Base):
    __tablename__ = "order_status_history"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    from_status: Mapped[str] = mapped_column(String(16))
    to_status: Mapped[str] = mapped_column(String(16))
    actor: Mapped[str] = mapped_column(String(16), default="owner")  # owner|buyer|system
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    order: Mapped["Order"] = relationship(back_populates="history")


class OrderMessage(Base):
    """Сообщение чата продавец↔покупатель внутри одного заказа (решение владелицы:
    весь диалог — в мини-аппе, бот только пушит «новый заказ / ответили»).

    author: buyer|owner|system. Первое сообщение (is_system=True) — карточка заказа,
    которую система кладёт при оформлении; дальше пишут покупатель и владелица.
    """

    __tablename__ = "order_messages"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    order_id: Mapped[int] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), index=True
    )
    author: Mapped[str] = mapped_column(String(16))          # buyer|owner|system
    author_id: Mapped[Optional[str]] = mapped_column(String(64), default="")  # внешний id
    text: Mapped[str] = mapped_column(Text, default="")
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    # Фото в чате (Этап «чат»): байты транзитом ушли в мессенджер, здесь только
    # идентификатор (SPEC §2.5 «медиа не в нашей базе»). Отдача — по подписанному
    # токену (id сообщения последовательны → их нельзя перебирать).
    photo_tg_file_id: Mapped[Optional[str]] = mapped_column(Text)
    photo_max_token: Mapped[Optional[str]] = mapped_column(Text)
    photo_platform: Mapped[Optional[str]] = mapped_column(String(16))  # telegram|max
    # mid сообщения-носителя в MAX: по нему GET /messages отдаёт свежую ссылку
    # на фото (у /videos только видео-токены). Без него фото в чате не показывает.
    photo_mid: Mapped[Optional[str]] = mapped_column(String(128))
    # Сообщение написал агент (ассистент): показываем имя, чтобы человек понимал,
    # что говорит не сотрудник. NULL — обычное сообщение человека.
    agent_id: Mapped[Optional[int]] = mapped_column(BigInteger)
    agent_name: Mapped[Optional[str]] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )

    order: Mapped["Order"] = relationship(back_populates="messages")


class OrderItemChecklist(Base):
    """Чек-лист сборки: отметка «упаковано» на каждую позицию."""

    __tablename__ = "order_items_checklist"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    order_item_id: Mapped[int] = mapped_column(
        ForeignKey("order_items.id", ondelete="CASCADE"), index=True
    )
    done: Mapped[bool] = mapped_column(Boolean, default=False)
    done_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    item: Mapped["OrderItem"] = relationship(back_populates="checklist")


# ------------------------------------------------------------------ корзина
class Cart(Base):
    __tablename__ = "carts"
    __table_args__ = (UniqueConstraint("account_id", name="uq_cart_account"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("platform_accounts.id"), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    items: Mapped[list["CartItem"]] = relationship(cascade="all, delete-orphan")


class CartItem(Base):
    __tablename__ = "cart_items"
    # Один товар может лежать в корзине несколькими фасовками, поэтому ключ
    # «cart + product» не годится: позицию определяет пара (product_id, variant_id).
    # Уникальность держит БД, а не код: два одновременных нажатия «в корзину»
    # иначе создавали дубль или теряли единицу количества. Индексы частичные,
    # потому что Postgres считает NULL-ы разными (variant_id = NULL у товара
    # без фасовки). Те же индексы создаёт миграция 0014 для прода.
    __table_args__ = (
        Index("ix_cart_items_cart_product", "cart_id", "product_id"),
        Index(
            "uq_cart_items_novariant", "cart_id", "product_id", "variant_id",
            unique=True, postgresql_where=text("variant_id IS NULL"),
        ),
        Index(
            "uq_cart_items_variant", "cart_id", "product_id", "variant_id",
            unique=True, postgresql_where=text("variant_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    cart_id: Mapped[int] = mapped_column(ForeignKey("carts.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    # фасовка; NULL — товар без фасовок (старое поведение)
    variant_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("product_variants.id", ondelete="CASCADE"), index=True
    )
    qty: Mapped[int] = mapped_column(Integer, default=1)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ------------------------------------------------------------------ служебное
class PaymentDetail(Base):
    """Реквизиты оплаты — редактируются владелицей (SPEC §2.11)."""

    __tablename__ = "payment_details"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    label: Mapped[str] = mapped_column(String(120))
    value: Mapped[str] = mapped_column(Text)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB)


class WebLoginCode(Base):
    """Одноразовый код входа в браузерную версию магазина (выдаёт бот).

    Зачем: Telegram Login Widget требует загрузки telegram.org в браузере, а он
    в РФ часто недоступен. Код выдаётся ботом в мессенджере (там Telegram
    доступен) и вводится на странице /web — так вход работает у всех.

    Храним сам код (6 цифр, короткий срок жизни) и привязку к аккаунту: после
    ввода код «сгорает» (used=True), повторно им войти нельзя.
    """

    __tablename__ = "web_login_codes"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    code: Mapped[str] = mapped_column(String(12), unique=True, index=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("platform_accounts.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used: Mapped[bool] = mapped_column(Boolean, default=False)


class ContactGrant(Base):
    """Согласие покупателя поделиться контактом (152-ФЗ, SPEC §2.13)."""

    __tablename__ = "contact_grants"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("platform_accounts.id"), index=True)
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class OrderContact(Base):
    """История открытия контактов (кто/что/когда увидел)."""

    __tablename__ = "order_contacts"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    channel: Mapped[str] = mapped_column(String(16))   # telegram | max | phone
    value: Mapped[str] = mapped_column(Text)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PromoMessage(Base):
    """Промо-материал и цели для MAX-постинга (SPEC §6.6).

    Два вида промо:
    - классическое: text + обложка (cover_media_id);
    - товарное («промо с товаром»): привязка к товару (product_id) — медиа,
      описание и телефон подтягиваются автоматически (см. services.promo).
      У товарного промо text/cover_media_id не используются.
    """

    __tablename__ = "promo_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)   # атрибуция start_param
    text: Mapped[str] = mapped_column(Text)
    cover_media_id: Mapped[Optional[int]] = mapped_column(ForeignKey("product_media.id"))
    targets: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # targets: [{"platform":"max","chat_id":"...","message_id":...,"pinned":true}]
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # ---- товарное промо ----
    product_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("products.id", ondelete="SET NULL"), index=True
    )
    # Включённые блоки: media | description | phone | link (всё по умолчанию).
    sections: Mapped[list[str]] = mapped_column(JSONB, default=list)
    # Медиа товара, которые владелица убрала из этого промо (строки ProductMedia
    # НЕ удаляются — товар не трогаем; храним id, порядок не важен).
    excluded_media_ids: Mapped[list[int]] = mapped_column(JSONB, default=list)
    # Описание, поправленное владелицей для этого промо (пусто → описание товара).
    description_override: Mapped[str] = mapped_column(Text, default="")


class MiniAppAttempt(Base):
    """Идемпотентность сабмитов без Redis (перенос паттерна референса)."""

    __tablename__ = "miniapp_attempts"

    attempt_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    order_number: Mapped[Optional[str]] = mapped_column(String(24))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


def new_attempt_key() -> str:
    return uuid.uuid4().hex


# ------------------------------------------------------------------ надёжность (этап 3)
class OutboxEvent(Base):
    """Транзакционный outbox магазина: задача, переживающая падение воркера."""

    __tablename__ = "outbox_events"
    __table_args__ = (
        Index("ix_outbox_status_available", "status", "available_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    event_type: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    dedupe_key: Mapped[Optional[str]] = mapped_column(String(255), unique=True)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=5)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    locked_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class WebhookInbox(Base):
    """Дедупликация входящих обновлений ботов в tenant DB."""

    __tablename__ = "webhook_inbox"
    __table_args__ = (
        UniqueConstraint("platform", "bot_id", "update_key", name="uq_webhook_inbox_update"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    platform: Mapped[str] = mapped_column(String(16))
    bot_id: Mapped[str] = mapped_column(String(64), default="")
    update_key: Mapped[str] = mapped_column(String(255))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="received")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    outbox_id: Mapped[Optional[int]] = mapped_column(BigInteger)
    last_error: Mapped[Optional[str]] = mapped_column(Text)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    processed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
