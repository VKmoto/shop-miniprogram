"""Временная диагностика медиа: где обрывается цепочка (без токенов и ссылок).

Публичный, но отдаёт только статусы/флаги/размеры. Удалить после отладки.
"""
from __future__ import annotations


async def debug_media(request):
    from shop.media.proxy import _deps_from_app, fetch_max_url, plan_source

    from shop.db import catalog_repo

    deps = _deps_from_app(request.app)
    try:
        media_id = int(request.match_info["id"])
    except ValueError:
        return {"error": "bad id"}

    async with deps.database.session() as session:
        media = await catalog_repo.get_media(session, media_id)
    if media is None:
        return {"exists": False}

    plan = plan_source(media, request.query.get("platform", "max"))
    out: dict = {
        "exists": True,
        "kind": getattr(media, "kind", None),
        "is_broken": bool(getattr(media, "is_broken", False)),
        "plan": plan.get("mode"),
        "has_token": bool(getattr(media, "max_token", None)),
        "token_len": len(getattr(media, "max_token", "") or ""),
        "has_mid": bool(getattr(media, "messenger_mid", None)),
        "has_tg": bool(getattr(media, "tg_file_id", None)),
    }
    client = deps.max_client
    if client is None:
        out["max_client"] = False
        return out
    out["max_client"] = True

    token = plan.get("token") or ""
    mid = getattr(media, "messenger_mid", None)
    # 1) что отдаёт /videos по сохранённому токену
    info = await client.get_video_info(token) if token else None
    out["videos_ok"] = bool(info)
    if isinstance(info, dict):
        urls = info.get("urls")
        out["videos_urls_keys"] = sorted(urls.keys()) if isinstance(urls, dict) else None
    # 2) пробуем собрать ссылку штатным путём
    url = await fetch_max_url(client, token, message_ids=[str(mid)] if mid else [], kind="video")
    out["url_found"] = bool(url)
    if not url:
        return out
    out["url_host"] = url.split("/")[2]
    # 3) качаем байты так же, как прокси
    data = await deps.fetch_url(url)
    out["bytes"] = len(data) if data else 0
    return out
