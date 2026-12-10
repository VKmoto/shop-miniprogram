"""Ссылка на видео MAX: реальная схема ответа GET /videos/{token}.

MAX отдаёт ссылки во вложенном `urls` (mp4_1080/mp4_720/…/hls), а не плоским
`url`. Из-за этого видео в мини-аппе не находилось: прокси отвечал 404, плеер
оставался пустым (прод-баг).
"""
from __future__ import annotations

import pytest

from shop.media.proxy import _pick_video_url, fetch_max_url

VIDEO_INFO = {
    "token": "vtok",
    "urls": {
        "mp4_1080": "https://cdn/1080.mp4",
        "mp4_720": "https://cdn/720.mp4",
        "mp4_360": "https://cdn/360.mp4",
        "hls": "https://cdn/stream.m3u8",
    },
    "thumbnail": {"url": "https://cdn/poster.jpg", "width": 720, "height": 1280},
    "width": 720,
    "height": 1280,
    "duration": 12,
}


class _Client:
    def __init__(self, info):
        self.info = info
        self.calls: list[str] = []

    async def _request(self, method, path):
        self.calls.append(path)
        return self.info

    async def get_messages(self, message_ids):
        return []


@pytest.mark.asyncio
async def test_video_url_from_nested_urls():
    client = _Client(VIDEO_INFO)
    url = await fetch_max_url(client, "vtok", kind="video")
    assert url == "https://cdn/720.mp4"      # 720p предпочтительнее для телефона
    assert client.calls == ["/videos/vtok"]


def test_pick_video_url_handles_wrapped_data():
    assert _pick_video_url({"data": VIDEO_INFO}) == "https://cdn/720.mp4"


def test_pick_video_url_none_when_unavailable():
    assert _pick_video_url({"token": "t", "urls": None}) is None
    assert _pick_video_url({"error": "not.found"}) is None


@pytest.mark.asyncio
async def test_video_url_falls_back_to_hls():
    info = {"token": "t", "urls": {"hls": "https://cdn/stream.m3u8"}}
    client = _Client(info)
    assert await fetch_max_url(client, "t", kind="video") == "https://cdn/stream.m3u8"


@pytest.mark.asyncio
async def test_max_api_get_video_url_parses_urls(monkeypatch):
    from shop.messengers.max_client import MaxAPI

    api = MaxAPI("token")
    async def fake_request(method, path, **kwargs):
        assert path == "/videos/vtok"
        return VIDEO_INFO
    monkeypatch.setattr(api, "_request", fake_request)
    assert await api.get_video_url("vtok") == "https://cdn/720.mp4"
