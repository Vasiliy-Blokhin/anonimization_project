"""Дождаться освобождения очереди AI Manager и выполнить один expand."""
import json
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.ai import AiManagerClient

s = json.loads(Path("storage/service_settings.json").read_text(encoding="utf-8"))
ai = s["ai"]
URL = ai["url"].rstrip("/")
PW = ai["password"]


def queue_len():
    req = urllib.request.Request(URL + "/api/queue",
        headers={"X-API-Password": PW, "Authorization": f"Bearer {PW}"})
    with urllib.request.urlopen(req, timeout=15) as r:
        q = json.loads(r.read().decode())
    return len(q.get("running", [])) + len(q.get("waiting", []))


for i in range(60):  # до ~30 минут
    try:
        n = queue_len()
    except Exception as e:  # noqa: BLE001
        print("queue check ERR:", e, flush=True)
        time.sleep(30)
        continue
    print(f"[{i}] заданий в очереди: {n}", flush=True)
    if n == 0:
        break
    time.sleep(30)

c = AiManagerClient(ai["url"], PW, ai.get("model") or "")
print("resolve_model:", c.resolve_model(), flush=True)
t0 = time.time()
try:
    terms = c.expand_terms("биллинг оператора связи", ["customer"], timeout=2400)
    print("EXPAND OK за", round(time.time() - t0, 1), "с:", terms, flush=True)
except Exception as e:  # noqa: BLE001
    print("EXPAND FAIL:", type(e).__name__, str(e)[:300],
          "через", round(time.time() - t0, 1), "с", flush=True)
