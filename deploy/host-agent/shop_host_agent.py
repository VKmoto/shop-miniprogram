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
import shlex
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

CONF = Path(os.environ.get("SHOP_NGINX_CONF", "/home/deploy/apps/proxy/data/nginx/custom/http.conf"))
TOKEN = (os.environ.get("SHOP_HOST_AGENT_TOKEN") or "").strip()
DOMAIN = (os.environ.get("PLATFORM_DOMAIN") or "aikeybot.ru").strip().lower()
HOST = "0.0.0.0"
PORT = int(os.environ.get("SHOP_HOST_AGENT_PORT") or "18100")
BACKUP_SSH_TARGET = os.environ.get("BACKUP_SSH_TARGET", "root@82.148.241.98")
BACKUP_REMOTE_DIR = os.environ.get("BACKUP_REMOTE_DIR", "/home/deploy/backups/shop")
BACKUP_LIMIT_BYTES = int(os.environ.get("BACKUP_LIMIT_BYTES") or str(5 * 1024 ** 3))
BACKUP_RETENTION_DAYS = int(os.environ.get("BACKUP_RETENTION_DAYS") or "30")
HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")
DB_RE = re.compile(r"^[a-z0-9_]{1,63}$")
BACKUP_NAME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}__[a-z0-9_]{1,63}__\d{8}T\d{6}\.sql$")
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


REMOTE_CLEANUP = r'''
import glob, json, os, sys, time
root = sys.argv[1]; limit = int(sys.argv[2]); days = int(sys.argv[3])
files = []
for p in glob.glob(os.path.join(root, '*.sql')):
    try:
        st = os.stat(p); name = os.path.basename(p); parts = name.split('__')
        if len(parts) != 4: continue
        files.append({'path': p, 'name': name, 'date': parts[0], 'key': parts[2], 'mtime': st.st_mtime, 'size': st.st_size})
    except OSError:
        pass
latest = {}
for f in sorted(files, key=lambda x: x['name']):
    latest[f['key']] = f['name']
keep_names = set(latest.values())
deleted = []
now = time.time()
for f in list(files):
    if f['name'] in keep_names: continue
    if now - f['mtime'] > days * 86400:
        try: os.remove(f['path']); deleted.append(f['name'])
        except OSError: pass
files = [f for f in files if f['name'] not in deleted]
total = sum(f['size'] for f in files)
while total > limit:
    candidates = [f for f in files if f['name'] not in keep_names]
    if not candidates: break
    oldest_date = sorted(c['date'] for c in candidates)[0]
    batch = [f for f in candidates if f['date'] == oldest_date]
    if not batch: break
    for f in batch:
        try:
            os.remove(f['path']); deleted.append(f['name']); total -= f['size']; files.remove(f)
        except OSError:
            pass
print(json.dumps({'usage_bytes': total, 'deleted': deleted, 'kept_latest': sorted(keep_names)}))
'''


def ensure_backup(database: str) -> dict:
    if not DB_RE.fullmatch(database):
        return {"ok": False, "error": "bad database name"}
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    date = datetime.now().strftime("%Y-%m-%d")
    filename = f"{date}__{database}__{stamp}.sql"
    local = Path("/tmp") / ("shop-backup-" + os.urandom(6).hex() + ".sql")
    try:
        with local.open("wb") as out:
            proc = subprocess.run(
                ["docker", "exec", "postgres", "pg_dump", "--no-owner", "--clean", "--if-exists", "-U", "app", database],
                stdout=out, stderr=subprocess.PIPE, timeout=1800,
            )
        if proc.returncode != 0:
            return {"ok": False, "error": "pg_dump failed", "detail": (proc.stderr or b"").decode("utf-8", "replace")[-2000:]}
        size = local.stat().st_size
        remote_path = f"{BACKUP_REMOTE_DIR}/{filename}"
        with local.open("rb") as src:
            up = subprocess.run(
                ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", BACKUP_SSH_TARGET,
                 f"cat > {shlex.quote(remote_path)}"],
                stdin=src, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=1800,
            )
        if up.returncode != 0:
            return {"ok": False, "error": "upload failed", "detail": (up.stderr or b"").decode("utf-8", "replace")[-2000:]}
        _run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", BACKUP_SSH_TARGET,
              f"chown deploy:deploy {shlex.quote(remote_path)} && chmod 600 {shlex.quote(remote_path)}"], timeout=60)
        cleanup = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", BACKUP_SSH_TARGET,
             f"python3 - {shlex.quote(BACKUP_REMOTE_DIR)} {BACKUP_LIMIT_BYTES} {BACKUP_RETENTION_DAYS}"],
            input=REMOTE_CLEANUP.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300,
        )
        if cleanup.returncode != 0:
            return {"ok": False, "error": "remote cleanup failed", "detail": (cleanup.stderr or b"").decode("utf-8", "replace")[-2000:]}
        meta = json.loads((cleanup.stdout or b"{}").decode("utf-8").strip() or "{}")
        return {"ok": True, "path": remote_path, "size_bytes": size, "usage_bytes": int(meta.get("usage_bytes") or 0), "deleted": meta.get("deleted", [])}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    finally:
        try:
            local.unlink()
        except OSError:
            pass


def send_mail(subject: str, text: str) -> dict:
    subject = (subject or "").strip()
    if not subject or len(subject) > 180 or not text:
        return {"ok": False, "error": "bad subject/text"}
    try:
        proc = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", BACKUP_SSH_TARGET,
             "bbx mail --subject " + shlex.quote(subject) + " --text-file -"],
            input=text.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120,
        )
        if proc.returncode != 0:
            return {"ok": False, "error": (proc.stderr or b"").decode("utf-8", "replace")[-1000:]}
        return {"ok": True}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def _psql(database: str, sql: str, *, timeout: int = 300) -> tuple[int, str]:
    return _run(
        ["docker", "exec", "postgres", "psql", "-U", "app", "-d", database,
         "-v", "ON_ERROR_STOP=1", "-Atc", sql],
        timeout=timeout,
    )


def _psql_file(database: str, path: Path, *, timeout: int = 1800) -> tuple[int, str]:
    try:
        with path.open("rb") as src:
            proc = subprocess.run(
                ["docker", "exec", "-i", "postgres", "psql", "-U", "app", "-d", database,
                 "-v", "ON_ERROR_STOP=1"],
                stdin=src, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout,
            )
        return proc.returncode, (proc.stdout or b"").decode("utf-8", "replace")[-2000:]
    except Exception as exc:  # noqa: BLE001
        return 1, f"{type(exc).__name__}: {exc}"


def _remove_managed_host(hostname: str) -> tuple[bool, str]:
    text = CONF.read_text(encoding="utf-8")
    new = text
    removed = False
    for marker in (
        f"# shop-platform: managed host: {hostname}",
        f"# shop-platform: managed https: {hostname}",
    ):
        while marker in new:
            start = new.index(marker)
            brace = new.find("{", start)
            if brace < 0:
                break
            depth = 0
            end = None
            for pos in range(brace, len(new)):
                if new[pos] == "{":
                    depth += 1
                elif new[pos] == "}":
                    depth -= 1
                    if depth == 0:
                        end = pos + 1
                        break
            if end is None:
                return False, "unbalanced nginx block"
            new = new[:start] + new[end:]
            removed = True
    if not removed:
        return False, "managed nginx block not found"
    backup = CONF.with_name(CONF.name + ".bak.agent-" + str(int(time.time())))
    backup.write_bytes(CONF.read_bytes())
    CONF.write_text(new.rstrip() + "\n", encoding="utf-8")
    ok, detail = _nginx(True, reload=True)
    if not ok:
        CONF.write_bytes(backup.read_bytes())
        _nginx(True, reload=True)
        return False, detail
    return True, backup.name


def restore_backup(database: str, name: str, confirm: str) -> dict:
    if confirm != database:
        return {"ok": False, "error": "confirmation must equal database"}
    if not DB_RE.fullmatch(database) or database in ("postgres", "shop_control"):
        return {"ok": False, "error": "database not allowed"}
    if not BACKUP_NAME_RE.fullmatch(name):
        return {"ok": False, "error": "bad backup name"}
    remote = f"{BACKUP_REMOTE_DIR}/{name}"
    rc, _ = _run(["ssh", "-o", "BatchMode=yes", BACKUP_SSH_TARGET,
                  f"test -s {shlex.quote(remote)}"], timeout=30)
    if rc != 0:
        return {"ok": False, "error": "backup file not found"}
    safety = ensure_backup(database)
    if not safety.get("ok"):
        return {"ok": False, "error": "safety backup failed", "detail": safety}
    rc, out = _psql("postgres", f"SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = '{database}'")
    owner = (out.splitlines()[-1].strip() if rc == 0 and out.strip() else "")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,62}", owner):
        return {"ok": False, "error": "database owner not found"}
    local = Path("/tmp") / ("shop-restore-" + os.urandom(6).hex() + ".sql")
    try:
        with local.open("wb") as dst:
            dl = subprocess.run(
                ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", BACKUP_SSH_TARGET,
                 f"cat {shlex.quote(remote)}"], stdout=dst, stderr=subprocess.PIPE, timeout=1800,
            )
        if dl.returncode != 0:
            return {"ok": False, "error": "download failed", "detail": (dl.stderr or b"").decode("utf-8", "replace")[-1000:]}
        for sql in (
            f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)',
            f'CREATE DATABASE "{database}" OWNER "{owner}"',
        ):
            rc, out = _psql("postgres", sql, timeout=600)
            if rc != 0:
                return {"ok": False, "error": "database recreate failed", "detail": out}
        rc, out = _psql_file(database, local)
        if rc != 0:
            return {"ok": False, "error": "psql restore failed", "detail": out}
        # Дамп налит от суперюзера app — таблицы/последовательности становятся её
        # владельцами, и рантайм (роль shop) теряет права (инцидент 2026-12-17).
        # Возвращаем владение владельцу БД поштучно (REASSIGN не работает из-за
        # системных объектов в схеме pg_toast).
        fix = (
            "DO $$ DECLARE r record; BEGIN "
            "FOR r IN SELECT c.relname, c.relkind FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relowner = 'app'::regrole LOOP "
            f"EXECUTE format('ALTER %s %I OWNER TO \"{owner}\"', "
            "CASE r.relkind WHEN 'r' THEN 'TABLE' WHEN 'i' THEN 'INDEX' "
            "WHEN 'S' THEN 'SEQUENCE' WHEN 'v' THEN 'VIEW' "
            "WHEN 'm' THEN 'MATERIALIZED VIEW' ELSE 'TABLE' END, r.relname); "
            "END LOOP; END $$;"
        )
        rc, out = _psql(database, fix, timeout=600)
        if rc != 0:
            return {"ok": False, "error": "ownership restore failed", "detail": out}
        return {"ok": True, "restored": database, "from": name, "safety_backup": safety.get("path")}
    finally:
        try:
            local.unlink()
        except OSError:
            pass


def delete_tenant(database: str, hostname: str, confirm: str) -> dict:
    if confirm != database:
        return {"ok": False, "error": "confirmation must equal database"}
    if not DB_RE.fullmatch(database) or database in ("postgres", "shop_control"):
        return {"ok": False, "error": "database not allowed"}
    if hostname in (f"admin.{DOMAIN}", f"hooks.{DOMAIN}") or not hostname.endswith("." + DOMAIN):
        return {"ok": False, "error": "hostname not allowed"}
    safety = ensure_backup(database)
    if not safety.get("ok"):
        return {"ok": False, "error": "final backup failed", "detail": safety}
    if hostname not in (f"admin.{DOMAIN}", f"hooks.{DOMAIN}") and hostname.endswith("." + DOMAIN):
        ok, detail = _remove_managed_host(hostname)
        if not ok:
            return {"ok": False, "error": "nginx remove failed", "detail": detail}
    rc, out = _psql("postgres", f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)', timeout=600)
    if rc != 0:
        return {"ok": False, "error": "database drop failed", "detail": out}
    return {"ok": True, "deleted": database, "hostname": hostname, "final_backup": safety.get("path")}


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
            return
        if self.path.startswith("/download-backup"):
            if not self._auth():
                self._json(403, {"ok": False, "error": "forbidden"})
                return
            name = (parse_qs(urlparse(self.path).query).get("name") or [""])[0]
            if not BACKUP_NAME_RE.fullmatch(name):
                self._json(400, {"ok": False, "error": "bad backup name"})
                return
            remote = f"{BACKUP_REMOTE_DIR}/{name}"
            rc, _ = _run(["ssh", "-o", "BatchMode=yes", BACKUP_SSH_TARGET,
                          f"test -s {shlex.quote(remote)}"], timeout=30)
            if rc != 0:
                self._json(404, {"ok": False, "error": "backup file not found"})
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/sql")
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
            self.end_headers()
            proc = subprocess.Popen(
                ["ssh", "-o", "BatchMode=yes", BACKUP_SSH_TARGET, f"cat {shlex.quote(remote)}"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            )
            try:
                assert proc.stdout is not None
                shutil.copyfileobj(proc.stdout, self.wfile, 1024 * 1024)
                self.wfile.flush()
            except BrokenPipeError:
                pass
            finally:
                if proc.stdout is not None:
                    proc.stdout.close()
                proc.wait()
            return
        self._json(404, {"ok": False, "error": "not found"})

    def do_POST(self):  # noqa: N802
        if self.path not in ("/ensure-host", "/backup", "/mail", "/restore-backup", "/delete-tenant"):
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
            if self.path == "/ensure-host":
                hostname = str(data.get("hostname") or "").strip().lower()
                root_redirect = bool(data.get("root_redirect", True))
                result = ensure_host(hostname, root_redirect)
            elif self.path == "/backup":
                result = ensure_backup(str(data.get("database") or "").strip())
            elif self.path == "/restore-backup":
                result = restore_backup(
                    str(data.get("database") or "").strip(),
                    str(data.get("name") or "").strip(),
                    str(data.get("confirm") or ""),
                )
            elif self.path == "/delete-tenant":
                result = delete_tenant(
                    str(data.get("database") or "").strip(),
                    str(data.get("hostname") or "").strip().lower(),
                    str(data.get("confirm") or ""),
                )
            else:
                result = send_mail(str(data.get("subject") or ""), str(data.get("text") or ""))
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
