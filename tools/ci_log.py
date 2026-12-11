"""Скачать лог упавшего job'а CI в файл (UTF-8), чтобы прочитать без cp1251."""
import io
import json
import subprocess
import sys
import zipfile

REPO = "VKmoto/shop-miniprogram"
API = f"https://api.github.com/repos/{REPO}"
RUN_ID = sys.argv[1] if len(sys.argv) > 1 else ""
OUT = sys.argv[2] if len(sys.argv) > 2 else ".git/ci_fail.log"


def token() -> str:
    proc = subprocess.run(
        ["git", "credential", "fill"],
        input="protocol=https\nhost=github.com\n\n",
        capture_output=True, text=True, encoding="utf-8",
    )
    for line in proc.stdout.splitlines():
        if line.startswith("password="):
            return line[len("password="):].strip()
    raise SystemExit("нет токена")


def curl(url: str, tok: str, binary: bool = False):
    cmd = ["curl.exe", "-sL", "-m", "60",
           "-H", f"Authorization: Bearer {tok}",
           "-H", "Accept: application/vnd.github+json",
           "-H", "User-Agent: ci-log"]
    if binary:
        cmd += ["-o", ".git/ci_logs.zip", url]
        subprocess.run(cmd, capture_output=True)
        return None
    cmd.append(url)
    return subprocess.run(cmd, capture_output=True).stdout


def main() -> None:
    tok = token()
    run_id = RUN_ID
    if not run_id:
        data = json.loads(curl(f"{API}/actions/runs?per_page=1", tok).decode())
        run_id = str(data["workflow_runs"][0]["id"])
    print("run:", run_id)
    jobs = json.loads(curl(f"{API}/actions/runs/{run_id}/jobs", tok).decode())
    for j in jobs.get("jobs", []):
        print("job:", j["name"], j["conclusion"])
        for st in j.get("steps", []):
            if st.get("conclusion") == "failure":
                # имена шагов бывают с юникод-стрелками → печатаем безопасно
                name = str(st.get("name") or "")
                print("  failed step:", name.encode("ascii", "replace").decode("ascii"))
    curl(f"{API}/actions/runs/{run_id}/logs", tok, binary=True)
    try:
        with zipfile.ZipFile(".git/ci_logs.zip") as z:
            texts = []
            for name in z.namelist():
                if name.endswith(".txt"):
                    texts.append(f"\n===== {name} =====\n" + z.read(name).decode("utf-8", "replace"))
        io.open(OUT, "w", encoding="utf-8").write("".join(texts))
        print("saved:", OUT)
    except Exception as exc:  # noqa: BLE001
        print("не распаковал лог:", exc)


main()
