#!/usr/bin/env python3
"""Host-agent для VPS: узкий HTTP API для доменов/сертификатов магазинов.

Запускается от root на хосте (systemd), не внутри контейнера. Умеет только:
- проверить hostname (разрешены admin/hooks и поддомены домена платформы);
- добавить Nginx HTTP-блок ACME + HTTPS reverse proxy на shop-app:8080;
- выпустить сертификат существующим certbot внутри npm-контейнера;
- проверить конфиг и перезагрузить Nginx.

Авторизация: заголовок X-Agent-Token = SHOP_HOST_AGENT_TOKEN.
"""
from __future__ import annotations

import hmac
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CONF = Path(os.environ.get("SHOP_NGINX_CONF", "/home/deploy/apps/proxy/data/nginx/custom/http.conf"))
TOKEN = (os.environ.get("SHOP_HOST_AGENT_TOKEN") or "").strip()
DOMAIN = (os.environ.get("PLATFORM_DOMAIN") or "aikeybot.ru").strip().lower()
HOST = "0.0.0.0"
PORT = int(os.environ.get("SHOP_HOST_AGENT_PORT") or "18100")
HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")
_LOCK = threading.Lock()


def _allowed(hostname: str) -> bool:
    if not HOST_RE.fullmatch(hostname) or len(hostname) > 253:
        return False
    if hostname in (f"admin.{DOMAIN}", f"hooks.{DOMAIN}"):
        return True
    return hostname.endswith("." + DOMAIN) and hostname != DOMAIN


def _run(cmd: list[str], timeout: int = 180) -> tuple[int, str]:
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=timeout)
        return proc.returncode, (proc.stdout or "").strip()
    except Exception as exc:  # noqa: BLE001
        return 1, f"{type(exc).__name__}: {exc}"


def _nginx(test: bool, reload: bool = False) -> tuple[bool, str]:
    if test:
        rc, out = _run(["docker", "exec", "npm", "nginx", "-t"], timeout=60)
        if rc != 0:
            return False, out[-2000:]
    if reload:
        rc, out = _run(["docker", "exec", "npm", "nginx", "-s", "reload"], timeout=60)
        if rc != 0:
            return False, out[-2000:]
    return True, ""


def _http_block(hostname: str) -> str:
    return f"""
# shop-platform: managed host: {hostname}
server {{
    listen 80;
    listen [::]:80;
    server_name {hostname};
    location /.well-known/acme-challenge/ {{
        root /data/letsencrypt-acme-challenge;
    }}
    location / {{
        return 301 https://$host$request_uri;
    }}
}}
"""


def _https_block(hostname: str, root_redirect: bool) -> str:
    root = """
    location = / {
        return 302 /app/$is_args$args;
    }
""" if root_redirect else ""
    return f"""
# shop-platform: managed https: {hostname}
server {{
    listen 443 ssl;
    listen [::]:443 ssl;
    http2 on;
    server_name {hostname};

    ssl_certificate     /etc/letsencrypt/live/{hostname}/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/{hostname}/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_prefer_server_ciphers off;
    server_tokens off;

    client_max_body_size 60m;
    access_log /data/logs/shop_access.log;
    error_log  /data/logs/shop_error.log warn;

    resolver 127.0.0.11 valid=10s ipv6=off;
    set $shop_upstream shop-app;
{root}
    location / {{
        proxy_pass http://$shop_upstream:8080;
        proxy_http_version 1.1;
        proxy_set_header Host              $host;
        proxy_set_header X-Real-IP         $remote_addr;
        proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 60s;
    }}
}}
"""


def ensure_host(hostname: str, root_redirect: bool) -> dict:
    if not _allowed(hostname):
        return {"ok": False, "error": "hostname not allowed"}
    with _LOCK:
        text = CONF.read_text(encoding="utf-8")
        if f"server_name {hostname};" in text and f"# shop-platform: managed host: {hostname}" not in text:
            return {"ok": True, "existing": True, "hostname": hostname}
        backup = CONF.with_name(CONF.name + ".bak.agent-" + str(int(time.time())))
        backup.write_bytes(CONF.read_bytes())
        http_mark = f"# shop-platform: managed host: {hostname}"
        https_mark = f"# shop-platform: managed https: {hostname}"
        if http_mark not in text:
            CONF.write_text(text.rstrip() + "\n" + _http_block(hostname), encoding="utf-8")
            ok, detail = _nginx(True, reload=True)
            if not ok:
                CONF.write_bytes(backup.read_bytes())
                return {"ok": False, "error": "nginx HTTP test failed", "detail": detail}
            text = CONF.read_text(encoding="utf-8")
        if https_mark not in text:
            rc, out = _run([
                "docker", "exec", "npm", "certbot", "certonly", "--webroot",
                "-w", "/data/letsencrypt-acme-challenge", "-d", hostname,
                "--non-interactive", "--agree-tos", "--no-eff-email",
                "--key-type", "ecdsa", "--expand",
            ], timeout=240)
            if rc != 0:
                return {"ok": False, "error": "certbot failed", "detail": out[-2000:]}
            CONF.write_text(text.rstrip() + "\n" + _https_block(hostname, root_redirect), encoding="utf-8")
            ok, detail = _nginx(True, reload=True)
            if not ok:
                CONF.write_bytes(backup.read_bytes())
                return {"ok": False, "error": "nginx HTTPS test failed", "detail": detail}
        return {"ok": True, "hostname": hostname, "backup": backup.name}


class Handler(BaseHTTPRequestHandler):
    server_version = "ShopHostAgent/1.0"

    def log_message(self, fmt, *args):  # noqa: A003
        sys.stderr.write("%s %s\n" % (datetime.now().isoformat(timespec="seconds"), fmt % args))

    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass

    def _auth(self) -> bool:
        incoming = self.headers.get("X-Agent-Token", "")
        return bool(TOKEN) and hmac.compare_digest(incoming, TOKEN)

    def do_GET(self):  # noqa: N802
        if self.path == "/health":
            self._json(200, {"ok": True})
        else:
            self._json(404, {"ok": False, "error": "not found"})

    def do_POST(self):  # noqa: N802
        if self.path != "/ensure-host":
            self._json(404, {"ok": False, "error": "not found"})
            return
        if not self._auth():
            self._json(403, {"ok": False, "error": "forbidden"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 65536:
                raise ValueError("bad body size")
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            hostname = str(data.get("hostname") or "").strip().lower()
            root_redirect = bool(data.get("root_redirect", True))
            result = ensure_host(hostname, root_redirect)
            self._json(200 if result.get("ok") else 502, result)
        except Exception as exc:  # noqa: BLE001
            self._json(400, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})


def main() -> None:
    if not TOKEN:
        raise SystemExit("SHOP_HOST_AGENT_TOKEN is required")
    print(f"shop-host-agent listening on {HOST}:{PORT}", flush=True)
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
