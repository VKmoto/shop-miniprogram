"""Сервис пунктов выдачи (ПВЗ) для выбора покупателем на оформлении.

Принцип (docs/DELIVERY.md, решение владельца «минимум бота, максимум мини-аппа»):
покупатель пишет город → сервер резолвит координаты (Nominatim, без ключей) →
запрашивает у службы доставки её ОТКРЫТЫЙ список точек вокруг города → возвращает
первые N карточек, отсортированных по расстоянию до центра города. Выбранную
точку мини-апп закрепляет в заказе (Order.delivery.point).

Всё без договоров и ключей, подтверждено живыми запросами 2026-12-05:
- Почта:   POST https://www.pochta.ru/suggestions/v2/postoffices.find-from-rectangle
- СДЭК:    GET  https://widget.cdek.ru/service.php?...&action=byCoordinate
- 5Post:   GET  https://fivepost.ru/api/public/geo/markers/ (дамп ВСЕЙ сети ~8 МБ,
           кэшируется на сутки — один запрос на сутки, не на пользователя)

Слои разделены: чистые парсеры parse_* работают только с JSON-подобными данными
(тестируются на фикстурах tests/fixtures/pochta_*.json, cdek_tver.json,
fivepost_tver.json), сетевые функции — тонкая обёртка над aiohttp + кэш.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from typing import Any, Optional

import aiohttp

logger = logging.getLogger("shop.delivery")

# Пользовательский агент для чужих открытых API: честный, с контактом —
# того требует политика Nominatim (osm.org/Geocoding_policy), да и Почта/СДЭК
# к анонимным UA без имени лояльнее, чем к пустому.
HTTP_USER_AGENT = (
    "shop-miniprogram/1.0 (+https://github.com/VKmoto/shop-miniprogram)"
)

# Браузерный набор заголовков для повторной попытки. Антибот-фильтры служб
# (Qrator у Почты) отвечают 417 «Expectation Failed» на «ботоподобные» запросы
# с дата-центровых адресов — с браузерными заголовками проходит чаще.
BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
}

# Радиус «окрестностей города» при поиске точек, км. Для малого города хватает,
# для Москвы центр ±25 км покрывает большую часть ПВЗ в черте (покупатель всё
# равно выбирает из первых LIMIT, отсортированных по расстоянию).
DEFAULT_RADIUS_KM = 25.0
# Сколько карточек максимум отдаём мини-аппу.
POINTS_LIMIT = 20

_POCHTA_RECT_URL = "https://www.pochta.ru/suggestions/v2/postoffices.find-from-rectangle"
_CDEK_SERVICE_URL = "https://widget.cdek.ru/service.php"
_FIVEPOST_MARKERS_URL = "https://fivepost.ru/api/public/geo/markers/"
_NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"


class DeliveryLookupError(Exception):
    """Внешний сервис недоступен/отдал неожиданное — фронт покажет мягкую ошибку.

    `detail` — техническая причина (тело ответа, HTML антибот-страницы). Он идёт
    ТОЛЬКО в лог: в интерфейс покупателя такой текст выводить нельзя (разметка
    ломает экран), поэтому str(exc) всегда короткий и человеческий.
    """

    def __init__(self, message: str, *, detail: str = "") -> None:
        super().__init__(message)
        self.detail = detail


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Расстояние между точками на сфере, км (радиус-фильтры и сортировка)."""
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _as_float(value: Any) -> Optional[float]:
    """Широты/долготы у Почты и 5Post приходят СТРОКАМИ — приводим устойчиво."""
    try:
        return float(str(value).replace(",", ".").strip())
    except (TypeError, ValueError):
        return None


def point_view(
    *, provider: str, pid: str, title: str, address: str,
    lat: float, lon: float, work_time: str = "", kind_label: str = "",
) -> dict[str, Any]:
    """Единая карточка точки для мини-аппа (все три службы приводятся к ней)."""
    return {
        "provider": provider,
        "id": pid,
        "title": title,
        "address": address,
        "lat": lat,
        "lon": lon,
        "work_time": work_time,
        "kind_label": kind_label,
    }


_PROVIDER_LABELS = {"pochta": "Почта России", "cdek": "СДЭК", "fivepost": "5Post"}


def service_line(delivery: Any) -> str:
    """Человекочитаемая строка службы из заказа: «Почта России · пункт выдачи».

    Пусто, если ПВЗ не выбирали (обычный адрес словами / «Другое») — тогда
    карточка показывает только адрес. Чистая функция: без сети, без БД.
    """
    if not isinstance(delivery, dict):
        return ""
    point = delivery.get("point")
    if not isinstance(point, dict):
        return ""
    base = _PROVIDER_LABELS.get(str(point.get("provider") or ""), "") or str(
        point.get("title") or "")
    kind = str(point.get("kind_label") or "").strip()
    if base and kind and kind not in base:
        return f"{base} · {kind}"
    return base or kind


# ---------------------------------------------------------------- парсеры (чистые)
def parse_nominatim(data: Any) -> Optional[tuple[float, float, str]]:
    """Ответ Nominatim (список) → (lat, lon, display_name) первого совпадения."""
    if not isinstance(data, list) or not data:
        return None
    first = data[0]
    if not isinstance(first, dict):
        return None
    lat, lon = _as_float(first.get("lat")), _as_float(first.get("lon"))
    if lat is None or lon is None:
        return None
    return lat, lon, str(first.get("display_name") or "")


def parse_pochta_offices(
    data: Any, center_lat: float, center_lon: float,
    radius_km: float = DEFAULT_RADIUS_KM, limit: int = POINTS_LIMIT,
) -> list[dict[str, Any]]:
    """postoffices.find-from-rectangle → карточки ПВЗ Почты вокруг центра.

    Ответ: {"postOffices":[{address:{fullAddress,shortAddress,...}, latitude:"..",
    longitude:"..", isClosed, isTemporaryClosed, workingHours?, postalCode?}], ...}.
    Координаты — строки. Закрытые отсекаем, остальные сортируем по расстоянию.
    """
    offices = data.get("postOffices") if isinstance(data, dict) else data
    if not isinstance(offices, list):
        return []
    out: list[dict[str, Any]] = []
    for o in offices:
        if not isinstance(o, dict) or o.get("isClosed") or o.get("isTemporaryClosed"):
            continue
        lat, lon = _as_float(o.get("latitude")), _as_float(o.get("longitude"))
        if lat is None or lon is None:
            continue
        dist = haversine_km(center_lat, center_lon, lat, lon)
        if dist > radius_km:
            continue
        addr = o.get("address") or {}
        full = str(addr.get("fullAddress") or o.get("addressSource") or "")
        short = str(addr.get("shortAddress") or full)
        postal = str(o.get("postalCode") or "")
        settlement = str(addr.get("settlementOrCity") or "")
        hours = ""
        wh = o.get("workingHours") or []
        if wh:
            first = wh[0]
            begin, end = first.get("beginWorkTime"), first.get("endWorkTime")
            if begin and end:
                hours = f"{begin}-{end}"
        code = postal or short
        out.append(dict(
            _dist=dist,
            view=point_view(
                provider="pochta", pid=code,
                title=f"Отделение {postal}".strip() if postal else short,
                address=full or short, lat=lat, lon=lon, work_time=hours,
                kind_label=settlement,
            ),
        ))
    out.sort(key=lambda x: x["_dist"])
    return [x["view"] for x in out[:limit]]


def parse_cdek_offices(
    data: Any, center_lat: float, center_lon: float,
    radius_km: float = DEFAULT_RADIUS_KM, limit: int = POINTS_LIMIT,
) -> list[dict[str, Any]]:
    """service.php?action=byCoordinate → карточки ПВЗ СДЭК.

    Ответ: [{code, name, address_comment, work_time, type, is_handout, ...}] —
    координат в объекте НЕТ (прямоугольник уже ограничил выборку), поэтому
    сортируем по алфавиту и отдаём code как идентификатор.
    """
    if not isinstance(data, list):
        return []
    out: list[dict[str, Any]] = []
    for o in data:
        if not isinstance(o, dict) or not o.get("code"):
            continue
        if o.get("take_only"):  # постамат «только отдача» — не наш случай выдачи
            continue
        code = str(o["code"])
        # name у СДЭК вида "TVR13, Тверь, пр-т Победы" — код дублируем не будем
        title = str(o.get("name") or code)
        if title.startswith(code):
            title = title[len(code):].lstrip(", ").strip() or code
        comment = str(o.get("address_comment") or "")
        address = f"{title}, {comment}" if comment else title
        out.append(point_view(
            provider="cdek", pid=code, title=title, address=address,
            lat=center_lat, lon=center_lon,  # координат точки сервис не отдаёт
            work_time=str(o.get("work_time") or ""),
            kind_label="постамат" if o.get("type") == "POSTAMAT" else "пункт выдачи",
        ))
    out.sort(key=lambda v: v["id"])
    return out[:limit]


_FIVEPOST_PRESETS = {
    "custom#POSTAMAT": "постамат",
    "custom#TOBACCO": "пункт в магазине",
    "custom#ISSUE_POINT": "пункт выдачи",
}


def parse_fivepost_features(
    data: Any, center_lat: float, center_lon: float,
    radius_km: float = DEFAULT_RADIUS_KM, limit: int = POINTS_LIMIT,
) -> list[dict[str, Any]]:
    """GeoJSON-дамп fivepost.ru/api/public/geo/markers/ → карточки вокруг центра.

    features[i] = {geometry:{coordinates:[lat, lon]}, options:{id, address,
    preset}}. Дамп — вся сеть РФ (≈26 тыс.), радиус-фильтр обязателен.
    """
    features = data.get("features") if isinstance(data, dict) else None
    if not isinstance(features, list):
        return []
    out: list[dict[str, Any]] = []
    for f in features:
        if not isinstance(f, dict):
            continue
        opts = f.get("options") or {}
        geom = (f.get("geometry") or {}).get("coordinates") or []
        if len(geom) < 2 or not opts.get("id"):
            continue
        lat, lon = _as_float(geom[0]), _as_float(geom[1])
        if lat is None or lon is None:
            continue
        dist = haversine_km(center_lat, center_lon, lat, lon)
        if dist > radius_km:
            continue
        address = str(opts.get("address") or "")
        preset = _FIVEPOST_PRESETS.get(str(opts.get("preset")), "")
        out.append(dict(
            _dist=dist,
            view=point_view(
                provider="fivepost", pid=str(opts["id"]),
                title=preset or "Пункт выдачи",
                address=address, lat=lat, lon=lon, kind_label=preset,
            ),
        ))
    out.sort(key=lambda x: x["_dist"])
    return [x["view"] for x in out[:limit]]


# ------------------------------------------------------------------- сетевой слой
class _TtlCache:
    """Кэш в памяти процесса с TTL. Амвера — один воркер на наш объём, этого
    достаточно; при рестарте кэш холодный — переживём (дешёвые GET)."""

    def __init__(self) -> None:
        self._items: dict[str, tuple[float, Any]] = {}

    def get(self, key: str) -> Optional[Any]:
        hit = self._items.get(key)
        if not hit:
            return None
        expires, value = hit
        if time.monotonic() > expires:
            self._items.pop(key, None)
            return None
        return value

    def put(self, key: str, value: Any, ttl_s: float) -> None:
        self._items[key] = (time.monotonic() + ttl_s, value)


_geo_cache = _TtlCache()      # город → координаты: живём месяцами
_points_cache = _TtlCache()   # points:provider:lat:lon → список: сутки
_fivepost_dump_cache = _TtlCache()  # весь дамп 5Post: сутки

# Nominatim требует ≤1 запрос/с; глобальный lock грубо, но надёжно соблюдает
# порядок даже при параллельных заказах (кэш снимает 99% обращений).
_nominatim_lock = asyncio.Lock()


async def _fetch_json(
    session: aiohttp.ClientSession, method: str, url: str,
    *, timeout_s: float = 20, retry_browser_headers: bool = False, **kwargs: Any,
) -> Any:
    """Запрос к внешнему сервису с JSON-ответом. Не-200 → DeliveryLookupError.

    retry_browser_headers: при 417/403 (антибот-фильтр) повторить запрос с
    браузерными заголовками — на дата-центровых адресах это часто спасает.
    """
    async def _once(headers: Optional[dict]) -> tuple[int, str]:
        try:
            async with session.request(
                method, url, timeout=aiohttp.ClientTimeout(total=timeout_s),
                headers=headers, **kwargs,
            ) as resp:
                return resp.status, await resp.text()
        except aiohttp.ClientError as exc:
            raise DeliveryLookupError("сервис недоступен") from exc

    extra = (kwargs.pop("headers", None) or {})
    status, raw = await _once(extra or None)
    if retry_browser_headers and status in (403, 417):
        logger.warning(
            "доставка: %s ответил %s — повторяю с браузерными заголовками",
            url, status,
        )
        merged = {**extra, **BROWSER_HEADERS}
        status, raw = await _once(merged)

    if status != 200:
        # Тело при ошибке нужно ТОЛЬКО для лога (у Почты это HTML антибот-страницы
        # с длинным data:image — в интерфейсе он ломал разметку). Поэтому в текст
        # ошибки кладём короткий человеческий смысл, а тело — в detail/лог.
        snippet = " ".join(raw.split())[:200]
        logger.warning("доставка: %s ответил %s: %s", url, status, snippet)
        raise DeliveryLookupError(f"сервис ответил {status}", detail=snippet)
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise DeliveryLookupError("сервис прислал не JSON") from exc


async def geocode_city(session: aiohttp.ClientSession, city: str) -> tuple[float, float, str]:
    """Название города → (lat, lon, каноническое имя). Nominatim, без ключей.

    countrycodes=ru — ищем только по России; limit=1. Ответ кэшируется на 30 дней.
    """
    key = city.strip().casefold()
    cached = _geo_cache.get(key)
    if cached:
        return cached
    async with _nominatim_lock:
        # пока ждали лока, параллельный вызов мог уже наполнить кэш
        cached = _geo_cache.get(key)
        if cached:
            return cached
        data = await _fetch_json(
            session, "GET", _NOMINATIM_URL,
            params={
                "q": city, "format": "json", "limit": "1",
                "countrycodes": "ru", "addressdetails": "0",
            },
            headers={"User-Agent": HTTP_USER_AGENT},
        )
        parsed = parse_nominatim(data)
        if not parsed:
            raise DeliveryLookupError("город не найден")
        _geo_cache.put(key, parsed, ttl_s=30 * 86400)
        return parsed


def _rect_params(lat: float, lon: float, radius_km: float) -> dict[str, Any]:
    """Прямоугольник вокруг центра: широта ≈ 111 км/град, долгота с cos(lat)."""
    dlat = radius_km / 111.0
    dlon = radius_km / max(111.0 * math.cos(math.radians(lat)), 1.0)
    return {
        "top": lat + dlat, "bottom": lat - dlat,
        "left": lon - dlon, "right": lon + dlon,
    }


async def _pochta_points(
    session: aiohttp.ClientSession, lat: float, lon: float,
) -> list[dict[str, Any]]:
    rect = _rect_params(lat, lon, DEFAULT_RADIUS_KM)
    body = {
        "extFilters": ["NOT_TEMPORARY_CLOSED", "NOT_PRIVATE", "NOT_CLOSED", "ONLY_ATI"],
        "topLeftPoint": {"latitude": rect["top"], "longitude": rect["left"]},
        "bottomRightPoint": {"latitude": rect["bottom"], "longitude": rect["right"]},
        "precision": 42, "onlyCoordinate": False, "offset": 0, "limit": 10000,
    }
    data = await _fetch_json(session, "POST", _POCHTA_RECT_URL, json=body,
                             headers={"User-Agent": HTTP_USER_AGENT}, timeout_s=25,
                             retry_browser_headers=True)
    return parse_pochta_offices(data, lat, lon)


async def _cdek_points(
    session: aiohttp.ClientSession, lat: float, lon: float,
) -> list[dict[str, Any]]:
    rect = _rect_params(lat, lon, DEFAULT_RADIUS_KM)
    params = {
        "action": "byCoordinate", "is_handout": "true",
        "latitude_right_top": rect["top"], "longitude_right_top": rect["right"],
        "latitude_left_bottom": rect["bottom"], "longitude_left_bottom": rect["left"],
    }
    data = await _fetch_json(session, "GET", _CDEK_SERVICE_URL, params=params,
                             headers={"User-Agent": HTTP_USER_AGENT}, timeout_s=25,
                             retry_browser_headers=True)
    return parse_cdek_offices(data, lat, lon)


async def _fivepost_points(
    session: aiohttp.ClientSession, lat: float, lon: float,
) -> list[dict[str, Any]]:
    dump = _fivepost_dump_cache.get("all")
    if dump is None:
        # Дамп всей сети ≈8 МБ — ходим раз в сутки (timeout щедрый).
        dump = await _fetch_json(session, "GET", _FIVEPOST_MARKERS_URL,
                                 headers={"User-Agent": HTTP_USER_AGENT}, timeout_s=60,
                                 retry_browser_headers=True)
        if not isinstance(dump, dict) or not isinstance(dump.get("features"), list):
            raise DeliveryLookupError("5Post прислал неожиданный ответ")
        _fivepost_dump_cache.put("all", dump, ttl_s=86400)
    return parse_fivepost_features(dump, lat, lon)


_PROVIDERS = {"pochta": _pochta_points, "cdek": _cdek_points, "fivepost": _fivepost_points}


async def find_points(
    session: aiohttp.ClientSession, provider: str, city: str,
) -> list[dict[str, Any]]:
    """Публичная точка входа: город → карточки точек выдачи выбранной службы."""
    fetch = _PROVIDERS.get(provider)
    if fetch is None:
        raise DeliveryLookupError("неизвестная служба доставки")
    lat, lon, _display = await geocode_city(session, city)
    key = f"{provider}:{round(lat, 3)}:{round(lon, 3)}"
    cached = _points_cache.get(key)
    if cached is not None:
        return cached
    points = await fetch(session, lat, lon)
    _points_cache.put(key, points, ttl_s=86400)
    return points
