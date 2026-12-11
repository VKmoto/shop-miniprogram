"""Стража единого словаря: в коде мини-аппа не должно быть русского текста.

Весь пользовательский текст лежит в `src/shop/i18n/ru.json` (тот же файл, что
использует бот/API), компоненты обращаются к нему через `t("app.…")`.
Этот тест ловит возврат к хардкоду — именно так текст и расползся по коду.
"""
from __future__ import annotations

import pathlib
import re

MINIAPP_SRC = pathlib.Path("src/shop/web/miniapp/src")
I18N_MODULE = MINIAPP_SRC / "lib" / "i18n.ts"
CYRILLIC = re.compile(r"[А-Яа-яЁё]")

_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_LINE_COMMENT = re.compile(r"//[^\n]*")


def _strip_comments(text: str) -> str:
    return _LINE_COMMENT.sub("", _BLOCK_COMMENT.sub("", text))


def _sources() -> list[pathlib.Path]:
    return [
        p for p in MINIAPP_SRC.rglob("*")
        if p.is_file() and p.suffix in (".ts", ".tsx") and p != I18N_MODULE
    ]


def test_no_cyrillic_outside_dictionary():
    offenders: list[str] = []
    for path in _sources():
        text = _strip_comments(path.read_text(encoding="utf-8", errors="replace"))
        for no, line in enumerate(text.splitlines(), 1):
            if CYRILLIC.search(line):
                offenders.append(f"{path}:{no}: {line.strip()[:100]}")
    assert not offenders, (
        "русский текст в коде — вынесите в src/shop/i18n/ru.json и вызывайте t():\n"
        + "\n".join(offenders[:25])
    )


def test_dictionary_contains_app_keys():
    import json

    dict_path = pathlib.Path("src/shop/i18n/ru.json")
    data = json.loads(dict_path.read_text(encoding="utf-8"))
    app_keys = [k for k in data if k.startswith("app.")]
    assert len(app_keys) > 200, (
        f"в словаре подозрительно мало ключей интерфейса: {len(app_keys)}"
    )


def test_every_used_key_exists_in_dictionary():
    import json

    data = json.loads(pathlib.Path("src/shop/i18n/ru.json").read_text(encoding="utf-8"))
    used: set[str] = set()
    for path in _sources():
        text = path.read_text(encoding="utf-8", errors="replace")
        used.update(re.findall(r'\bt\(\s*"(app\.[^"]+)"', text))
    missing = sorted(k for k in used if k not in data)
    assert not missing, f"ключи без перевода: {missing[:10]}"
