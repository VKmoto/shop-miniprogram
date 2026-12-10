"""Пробник размера тела: где Amvera обрывает запрос."""
import sys
import urllib.request
import uuid

SIZE_MB = float(sys.argv[1]) if len(sys.argv) > 1 else 2
SIZE = int(SIZE_MB * 1024 * 1024)
boundary = "----dsh" + uuid.uuid4().hex
body = (
    f"--{boundary}\r\n"
    'Content-Disposition: form-data; name="file"; filename="big.mp4"\r\n'
    "Content-Type: video/mp4\r\n\r\n"
).encode() + (b"\x00" * SIZE) + f"\r\n--{boundary}--\r\n".encode()

req = urllib.request.Request(
    "https://rawferma-rawferma.mia0.amvera.tech/api/owner/header-photo",
    data=body,
    method="POST",
    headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
)
try:
    with urllib.request.urlopen(req, timeout=240) as resp:
        print(f"{SIZE_MB} MB -> status {resp.status}")
except urllib.error.HTTPError as exc:
    print(f"{SIZE_MB} MB -> HTTP {exc.code} {exc.read()[:200]}")
except Exception as exc:  # noqa: BLE001
    print(f"{SIZE_MB} MB -> error {type(exc).__name__}: {exc}")
