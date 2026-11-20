"""Проверка доступности моделей AI Manager.

URL и пароль (API-ключ) берутся из .env в корне проекта (см. .env.example):
AI_MANAGER_URL, AI_MANAGER_PASSWORD.
"""
import json, os, time, urllib.request, urllib.error
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

url = os.environ.get("AI_MANAGER_URL",
                     "https://iox-ai-manager.duckdns.org:8443/").rstrip("/") \
      + "/v1/chat/completions"
pw = os.environ.get("AI_MANAGER_PASSWORD", "")
if not pw:
    raise SystemExit("Задайте AI_MANAGER_PASSWORD в .env (или переменной окружения)")
for model in ("gpt-oss-20b", "qwen36-35b-a3b"):
    payload = {"model": model,
               "messages": [{"role": "user", "content": "Ответь одним словом: готов"}],
               "temperature": 0.3}
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {pw}", "X-API-Password": pw})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=150) as r:
            body = json.loads(r.read().decode())
        print(model, "OK", round(time.time()-t0, 1), "s ->", str(body)[:300], flush=True)
    except urllib.error.HTTPError as e:
        print(model, "HTTP", e.code, e.read().decode()[:200], flush=True)
    except Exception as e:
        print(model, "ERR", type(e).__name__, str(e)[:120],
              round(time.time()-t0, 1), "s", flush=True)
print("done", flush=True)
