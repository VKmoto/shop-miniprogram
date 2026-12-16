"""Клиент узкого API host-agent (Nginx/certbot, бэкапы, почта)."""
from __future__ import annotations

import os
from pathlib import Path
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


async def host_agent_download_backup(name: str, output: str | Path) -> int:
    """Скачать .sql бэкапа через host-agent (потоково) в локальный файл."""
    base = (os.getenv("HOST_AGENT_URL") or "").rstrip("/")
    token = (os.getenv("HOST_AGENT_TOKEN") or "").strip()
    if not base or not token:
        raise HostAgentError("HOST_AGENT_URL/HOST_AGENT_TOKEN не заданы")
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    timeout = aiohttp.ClientTimeout(total=3600, sock_read=300)
    async with aiohttp.ClientSession(timeout=timeout) as client:
        async with client.get(
            f"{base}/download-backup", params={"name": name},
            headers={"X-Agent-Token": token},
        ) as resp:
            if resp.status != 200:
                try:
                    detail = await resp.json(content_type=None)
                except Exception:  # noqa: BLE001
                    detail = {"error": f"HTTP {resp.status}"}
                raise HostAgentError(str(detail.get("error") or f"HTTP {resp.status}"))
            total = 0
            with target.open("wb") as dst:
                async for chunk in resp.content.iter_chunked(1024 * 1024):
                    dst.write(chunk)
                    total += len(chunk)
            return total
