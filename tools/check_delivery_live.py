"""Живая проверка подбора ПВЗ: геокодер + три службы (без нашего сервера)."""
import asyncio
import sys

import aiohttp

sys.path.insert(0, "src")

from shop.services import delivery as d  # noqa: E402


async def main() -> None:
    async with aiohttp.ClientSession() as session:
        try:
            lat, lon, name = await d.geocode_city(session, "Тверь")
            print("geocode ok:", lat, lon, name)
        except Exception as exc:  # noqa: BLE001
            print("geocode FAIL:", type(exc).__name__, exc)
            return
        for provider in ("pochta", "cdek", "fivepost"):
            try:
                points = await d.find_points(session, provider, "Тверь")
                print(provider, "ok:", len(points), "точек;", points[0]["title"] if points else "-")
            except Exception as exc:  # noqa: BLE001
                print(provider, "FAIL:", type(exc).__name__, exc)


asyncio.run(main())
