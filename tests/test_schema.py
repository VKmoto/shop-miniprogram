"""Схема БД: модели собираются, метаданные валидны для Postgres."""
from sqlalchemy import inspect
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from shop.db.models import Base


def test_all_expected_tables_present():
    expected = {
        "platform_accounts", "people", "categories", "products", "product_media",
        "orders", "order_items", "order_status_history", "order_items_checklist",
        "order_messages",
        "carts", "cart_items", "payment_details", "settings", "contact_grants",
        "order_contacts", "promo_messages", "miniapp_attempts",
        # одноразовые коды входа в браузерную версию (выдаёт бот)
        "web_login_codes",
        # фасовки товара (цена/остаток/фото на каждую)
        "product_variants",
        # внешние агенты (ветка feature/agent-api): токен и тип ассистента
        "api_agents",
        # надёжность мультитенантного рантайма (этап 3)
        "outbox_events", "webhook_inbox",
    }
    assert set(Base.metadata.tables) == expected


def test_ddl_compiles_for_postgres():
    # Метод не требует живой БД — просто компилируем DDL в диалекте Postgres.
    for table in Base.metadata.sorted_tables:
        ddl = str(CreateTable(table).compile(dialect=postgresql.dialect()))
        assert "CREATE TABLE" in ddl


def test_unique_constraints_declared():
    t = Base.metadata.tables["platform_accounts"]
    uniques = [c for c in t.constraints if c.__class__.__name__ == "UniqueConstraint"]
    assert any(sorted(col.name for col in c.columns) == ["external_id", "platform"] for c in uniques)


def test_money_columns_are_numeric():
    for name in ("price", "total", "price_snap"):
        found = [
            col for table in Base.metadata.tables.values() for col in table.columns
            if col.name == name
        ]
        assert found, name
        assert all(str(c.type) == "NUMERIC(12, 2)" for c in found)
