"""Unit-тесты i18n-механизма (DoD Этапа 10): переключение локали — без правок кода.

Проверяем, что пользовательские строки НЕ зашиты в Python, а читаются из
src/shop/i18n/<locale>.json, и что смена локали через set_locale меняет ТЕКСТЫ,
не затрагивая ни одного модуля-потребителя.
"""
from __future__ import annotations

import pytest

from shop.kit import i18n
from shop.bot import buyer_handlers as bh
from shop.bot import notify
from shop.domain.orders import OrderStatus, apply_transition, IllegalTransition


@pytest.fixture(autouse=True)
def _reset_locale():
    """После каждого теста вернуть локаль по умолчанию, чтобы не протекать дальше."""
    yield
    i18n.set_locale("ru")


# ------------------------------------------------------------------ базовый t()
def test_t_returns_template_and_formats_params():
    i18n.set_locale("ru")
    # Прямая подстановка параметра.
    assert i18n.t("notify.new_order", number="#1") == "🆕 Новый заказ #1"
    # Без параметров — сырой шаблон.
    assert i18n.t("notify.composition") == "🧺 Состав:"


def test_t_unknown_key_returns_key_itself():
    # Отсутствие ключа НЕ валит UI — возвращаем сам ключ (видно на проде).
    assert i18n.t("нет.такого.ключа") == "нет.такого.ключа"


def test_days_unit_russian_declension():
    i18n.set_locale("ru")
    assert i18n.days_unit(1) == "день"
    assert i18n.days_unit(2) == "дня"
    assert i18n.days_unit(5) == "дней"
    assert i18n.days_unit(11) == "дней"
    assert i18n.days_unit(21) == "день"


# ------------------------------------------------------------------ DoD: смена локали без правок кода
def test_switching_locale_changes_texts_without_code_edits():
    """Тот же вызов, что и в проде, даёт ДРУГОЙ текст после set_locale('en')."""
    i18n.set_locale("ru")
    ru_text = notify.build_owner_order_text({
        "number": "#1", "customer_name": "Мария", "total": "331.00",
        "items": [{"title_snap": "Мёд", "qty": 1, "price_snap": "331.00"}],
    })
    assert "Новый заказ" in ru_text and "Итого: 331.00" in ru_text

    # Меняем ТОЛЬКО локаль — код модулей notify/serialize не трогаем.
    i18n.set_locale("en")
    en_text = notify.build_owner_order_text({
        "number": "#1", "customer_name": "Мария", "total": "331.00",
        "items": [{"title_snap": "Мёд", "qty": 1, "price_snap": "331.00"}],
    })
    assert "New order" in en_text and "Total: 331.00" in en_text
    # Русского в английском выводе быть не должно.
    assert "Новый заказ" not in en_text


def test_status_label_follows_locale():
    i18n.set_locale("ru")
    assert i18n.status_label("approved") == "Одобрен"
    assert i18n.status_label(OrderStatus.NEW) == "Новый"

    i18n.set_locale("en")
    assert i18n.status_label("approved") == "Approved"
    # Неизвестный код статуса → сам код, без падения (и в en).
    assert i18n.status_label("weird_status") == "weird_status"


def test_illegal_transition_message_localized():
    """Сообщение статус-машины о запрещённом переходе тоже идёт через i18n."""
    i18n.set_locale("ru")
    with pytest.raises(IllegalTransition) as ru_exc:
        apply_transition(OrderStatus.NEW, OrderStatus.SHIPPED)
    assert "Новый" in str(ru_exc.value) and "Отправлен" in str(ru_exc.value)

    i18n.set_locale("en")
    with pytest.raises(IllegalTransition) as en_exc:
        apply_transition(OrderStatus.NEW, OrderStatus.SHIPPED)
    assert "New" in str(en_exc.value) and "Shipped" in str(en_exc.value)


def test_all_locales_have_same_key_set():
    """ru и en не разъезжаются: набор ключей идентичен (иначе перевод неполон).

    Исключение — ключи `app.*`: это тексты мини-аппа, он пока одноязычный (ru).
    Когда появится английский интерфейс, они появятся в en.json и сравнение
    станет полным.
    """
    ru = i18n._catalog("ru")
    en = i18n._catalog("en")
    assert ru, "ru-каталог пуст"
    assert en, "en-каталог пуст"
    assert {k for k in ru if not k.startswith("app.")} == {
        k for k in en if not k.startswith("app.")
    }
