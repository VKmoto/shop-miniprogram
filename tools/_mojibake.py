"""Поиск кракозябр (UTF-8, прочитанный как cp1251) в исходниках мини-аппа."""
from __future__ import annotations

import pathlib

ROOT = pathlib.Path("src/shop/web/miniapp/src")
OUT = pathlib.Path(".git/mojibake_report.txt")

hits: list[str] = []
for path in sorted(ROOT.rglob("*")):
    if path.suffix not in (".ts", ".tsx", ".css", ".html", ".json"):
        continue
    text = path.read_text(encoding="utf-8", errors="replace")
    for no, line in enumerate(text.splitlines(), 1):
        # «Р°», «С‚» и подобные пары — верный признак двойного перекодирования
        marks = sum(line.count(pair) for pair in ("Р°", "Рµ", "С‚", "СЃ", "Рё", "Рѕ", "РЅ", "Р»"))
        if marks >= 2:
            hits.append(f"{path}:{no}: {line.strip()[:120]}")

OUT.write_text("\n".join(hits) or "нет кракозябр", encoding="utf-8")
print("hits", len(hits))
