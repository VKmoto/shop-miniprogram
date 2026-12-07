"""Почему Почта России отвечает 417: перебор вариантов заголовков.

Проверяем один и тот же запрос прямоугольника с разными наборами заголовков —
ищем, что именно сервер требует (антибот-фильтры часто смотрят Origin/Referer).
"""
import asyncio
import json
import sys

import aiohttp

URL = "https://www.pochta.ru/suggestions/v2/postoffices.find-from-rectangle"

# Тверь (примерно): прямоугольник вокруг центра
BODY = {
    "extFilters": ["NOT_TEMPORARY_CLOSED", "NOT_PRIVATE", "NOT_CLOSED", "ONLY_ATI"],
    "topLeftPoint": {"latitude": 57.05, "longitude": 35.75},
    "bottomRightPoint": {"latitude": 56.75, "longitude": 36.05},
    "precision": 42,
    "onlyCoordinate": False,
    "offset": 0,
    "limit": 10,
}

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

VARIANTS = {
    "как сейчас (UA только)": {"User-Agent": UA},
    "UA + Accept": {"User-Agent": UA, "Accept": "application/json, text/plain, */*"},
    "UA + Origin/Referer": {
        "User-Agent": UA,
        "Accept": "application/json, text/plain, */*",
        "Origin": "https://www.pochta.ru",
        "Referer": "https://www.pochta.ru/",
    },
    "браузерный (Accept-Language + Origin)": {
        "User-Agent": UA,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "ru-RU,ru;q=0.9",
        "Origin": "https://www.pochta.ru",
        "Referer": "https://www.pochta.ru/offices",
        "Content-Type": "application/json;charset=UTF-8",
    },
    "без User-Agent": {},
}


async def main() -> None:
    async with aiohttp.ClientSession() as session:
        for name, headers in VARIANTS.items():
            try:
                async with session.post(
                    URL, json=BODY, headers=headers,
                    timeout=aiohttp.ClientTimeout(total=25),
                ) as resp:
                    raw = await resp.text()
                    info = ""
                    if resp.status == 200:
                        try:
                            data = json.loads(raw)
                            offices = data.get("offices") or data.get("postoffices") or []
                            info = f"offices={len(offices)}"
                        except Exception:  # noqa: BLE001
                            info = "не JSON"
                    print(f"{resp.status} | {name} | {info or raw[:120]!r}")
            except Exception as exc:  # noqa: BLE001
                print(f"ERR | {name} | {type(exc).__name__}: {exc}")


asyncio.run(main())
sys.exit(0)
