"""Живая проверка AI Manager: probe и expand_terms реальными запросами."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.ai import AiManagerClient

s = json.loads(Path("storage/service_settings.json").read_text(encoding="utf-8"))
ai = s["ai"]
client = AiManagerClient(ai["url"], ai["password"], ai.get("model") or "")

print("configured:", client.configured)
models = client.models_info()
print("models:", [(m.get("id"), m.get("active")) for m in models])
print("active_model:", client.active_model())
print("resolve_model:", client.resolve_model())

try:
    r = client.probe(timeout=900)
    print("PROBE OK:", r)
except Exception as e:
    print("PROBE FAIL:", type(e).__name__, e)

try:
    t = client.expand_terms("биллинг оператора связи", ["customer"], timeout=900)
    print("EXPAND OK:", t)
except Exception as e:
    print("EXPAND FAIL:", type(e).__name__, e)
