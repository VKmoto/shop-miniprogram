"""Починка кракозябр: текст, прочитанный как cp1251, возвращаем в UTF-8.

Применяется к файлам, найденным сканером: каждая строка пробует обратное
преобразование cp1251 → utf-8; если получается валидный русский текст,
строка заменяется.
"""
from __future__ import annotations

import pathlib

FILES = [
    "src/shop/web/miniapp/src/components/TopBar.tsx",
    "src/shop/web/miniapp/src/screens/buyer/ProductScreen.tsx",
]


def repair_line(line: str) -> str:
    try:
        fixed = line.encode("cp1251").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return line
    # принимаем только если «кракозябр» стало меньше
    before = sum(line.count(p) for p in ("Р°", "Рµ", "С‚", "СЃ", "Рё", "Рѕ", "РЅ", "Р»"))
    after = sum(fixed.count(p) for p in ("Р°", "Рµ", "С‚", "СЃ", "Рё", "Рѕ", "РЅ", "Р»"))
    return fixed if after < before else line


for name in FILES:
    path = pathlib.Path(name)
    text = path.read_text(encoding="utf-8")
    lines = [repair_line(line) for line in text.split("\n")]
    path.write_text("\n".join(lines), encoding="utf-8")
    print("fixed", name)
