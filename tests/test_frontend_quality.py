"""Страж качества фронтенда: кодировка текстов и подключение админки.

Два реальных сбоя, которые эти тесты не дают повторить:
1. Файлы мини-аппа правились через PowerShell и превратились в кракозябры
   («РљР°СЂС‚РѕС‡РєР°») — на экране это выглядело как битый текст.
2. Админские экраны были подключены ленивыми чанками (React.lazy), а в образ
   Amvera эти файлы не попадали → 404 и пустая админка.
"""
from __future__ import annotations

import pathlib
import re

MINIAPP = pathlib.Path("src/shop/web/miniapp")
SRC = MINIAPP / "src"

# Пары, которыми выглядит UTF-8, прочитанный как cp1251.
_MOJIBAKE_PAIRS = ("Р°", "Рµ", "С‚", "СЃ", "Рё", "Рѕ", "РЅ", "Р»", "Рє", "РІ", "С‹", "СЏ")
_TEXT_SUFFIXES = {".ts", ".tsx", ".css", ".html", ".json"}


def _iter_text_files() -> list[pathlib.Path]:
    files: list[pathlib.Path] = []
    for path in SRC.rglob("*"):
        if path.is_file() and path.suffix in _TEXT_SUFFIXES:
            files.append(path)
    return files


def test_no_mojibake_in_miniapp_sources():
    bad: list[str] = []
    for path in _iter_text_files():
        text = path.read_text(encoding="utf-8", errors="replace")
        for no, line in enumerate(text.splitlines(), 1):
            hits = sum(line.count(pair) for pair in _MOJIBAKE_PAIRS)
            if hits >= 2:
                bad.append(f"{path}:{no}: {line.strip()[:100]}")
    assert not bad, "кракозябры в исходниках мини-аппа:\n" + "\n".join(bad[:20])


def test_admin_chunks_are_built_and_imported_lazily():
    """Админка грузится ленивыми чанками. Тест ловит две поломки разом:
    чанк перестали собирать (нет файла в dist) — на проде будет 404."""
    app = (SRC / "App.tsx").read_text(encoding="utf-8")
    lazy_targets = re.findall(
        r'lazy\(\(\) => import\("\./screens/owner/(\w+)"\)', app
    )
    assert lazy_targets, "ожидались ленивые импорты экранов админки"
    for screen in lazy_targets:
        assert (SRC / "screens" / "owner" / f"{screen}.tsx").is_file(), (
            f"нет исходника экрана админки: {screen}"
        )
    assets = MINIAPP / "dist" / "assets"
    if not assets.is_dir():
        return
    newest_src = max(p.stat().st_mtime for p in _iter_text_files())
    newest_dist = max(p.stat().st_mtime for p in assets.glob("*.js"))
    if newest_dist < newest_src:
        return  # бандл устарел — его пересоберёт CI
    built = {p.name.split("-")[0] for p in assets.glob("*.js")}
    missing = [s for s in lazy_targets if s not in built]
    assert not missing, (
        "чанки админки не собраны в dist/assets: " + ", ".join(missing)
    )


def test_built_bundle_has_no_mojibake():
    """Проверяем и собранный бандл: dist коммитится, в нём тоже не должно быть
    кракозябр (иначе они попадут на прод, даже если исходники чистые).

    Бандл проверяем только если он не старше исходников: в CI тесты и сборка
    идут параллельно, и на момент проверки dist может быть от прошлого коммита.
    """
    assets = MINIAPP / "dist" / "assets"
    if not assets.is_dir():
        return
    newest_src = max(p.stat().st_mtime for p in _iter_text_files())
    newest_dist = max(p.stat().st_mtime for p in assets.glob("*.js"))
    if newest_dist < newest_src:
        return  # бандл устарел — его пересоберёт CI
    bad: list[str] = []
    for path in assets.glob("*.js"):
        text = path.read_text(encoding="utf-8", errors="replace")
        for pair in _MOJIBAKE_PAIRS:
            if text.count(pair) >= 3:
                bad.append(f"{path.name}: похоже на кракозябры ({pair})")
                break
    assert not bad, "кракозябры в собранном бандле:\n" + "\n".join(bad[:10])
