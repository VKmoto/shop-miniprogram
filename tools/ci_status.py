"""Показывает статус последних прогонов GitHub Actions для репозитория.

Токен берётся из хранилища учётных данных git (`git credential fill`) —
в репозитории и выводе он не появляется. HTTP — через curl.exe: на этом
ноутбуке у Python-сборки обломана цепочка сертификатов (urllib не верит TLS).

Использование:  python tools/ci_status.py [--watch] [--n 3]
--watch — опрашивает последний прогон до завершения.
"""
import argparse
import json
import subprocess
import sys
import time

REPO = "VKmoto/shop-miniprogram"
API = f"https://api.github.com/repos/{REPO}"


def _token() -> str:
    proc = subprocess.run(
        ["git", "credential", "fill"],
        input="protocol=https\nhost=github.com\n\n",
        capture_output=True, text=True, encoding="utf-8",
    )
    for line in proc.stdout.splitlines():
        if line.startswith("password="):
            return line[len("password="):].strip()
    raise SystemExit("Токен не найден в git-credentials")


def _get(path: str, token: str) -> dict:
    proc = subprocess.run(
        ["curl.exe", "-s", "-m", "30",
         "-H", f"Authorization: Bearer {token}",
         "-H", "Accept: application/vnd.github+json",
         "-H", "User-Agent: ci-status",
         "-H", "X-GitHub-Api-Version: 2022-11-28",
         API + path],
        capture_output=True, text=True, encoding="utf-8",
    )
    if proc.returncode != 0:
        raise SystemExit(f"curl failed rc={proc.returncode}: {proc.stderr[:200]}")
    return json.loads(proc.stdout)


def _report(runs: list) -> None:
    for r in runs:
        print(f"{r['id']} | {r['head_branch']} | {r['head_sha'][:7]} | "
              f"status={r['status']} conclusion={r['conclusion']} | {r['name']}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--n", type=int, default=3)
    args = parser.parse_args()

    token = _token()
    runs = _get(f"/actions/runs?per_page={args.n}", token)["workflow_runs"]
    _report(runs)

    if args.watch and runs and runs[0]["status"] != "completed":
        run_id = runs[0]["id"]
        deadline = time.time() + 600
        while time.time() < deadline:
            time.sleep(10)
            r = _get(f"/actions/runs/{run_id}", token)
            print(f"... status={r['status']} conclusion={r['conclusion']}")
            if r["status"] == "completed":
                jobs = _get(f"/actions/runs/{run_id}/jobs", token)["jobs"]
                for j in jobs:
                    print(f"job: {j['name']} -> {j['status']} {j['conclusion']}")
                    if j["conclusion"] not in ("success", "skipped"):
                        for s in j.get("steps", []):
                            if s["conclusion"] == "failure":
                                print(f"  failed step: {s['name']}")
                        print(f"log: https://github.com/{REPO}/actions/runs/{run_id}")
                return 0 if r["conclusion"] == "success" else 1
        print("timeout: прогон не завершился за 10 минут")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
