"""Клиент узкого API host-agent (Nginx/certbot, бэкапы, почта)."""
from __future__ import annotations

import os
from typing import Any

import aiohttp


class HostAgentError(RuntimeError):
    pass


async def host_agent_post(path: str, payload: dict[str, Any], *, timeout: float = 300.0) -> dict:
    base = (os.getenv("HOST_AGENT_URL") or "").rstrip("/")
    token = (os.getenv("HOST_AGENT_TOKEN") or "").strip()
    if not base or not token:
        raise HostAgentError("HOST_AGENT_URL/HOST_AGENT_TOKEN не заданы")
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as client:
        async with client.post(
            f"{base}{path}", json=payload, headers={"X-Agent-Token": token}
        ) as resp:
            try:
                data = await resp.json(content_type=None)
            except Exception:  # noqa: BLE001
                data = {"ok": False, "error": f"HTTP {resp.status}"}
            if resp.status != 200 or not data.get("ok"):
                raise HostAgentError(str(data.get("error") or f"HTTP {resp.status}"))
            return data
