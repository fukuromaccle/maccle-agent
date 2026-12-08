"""대체 후보 모델 실호출 테스트."""
import json
import os
import time
import urllib.request
from pathlib import Path

HOME = Path(os.environ.get("MACCLE_SHARED_DIR") or Path.home() / "agent")
key = ""
for cand in (HOME / "secrets/gemini.key", HOME / "gemini.key"):
    if cand.exists():
        key = cand.read_text().strip()
        break

MODELS = ["gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-flash-latest",
          "gemma-4-31b-it", "gemini-4-neon", "gemini-4-carbon", "gemini-omni-1.2-flash",
          "gemini-3.8-flash", "gemini-3.5-flash", "gemini-4-argon"]


def call(model, thinking=None):
    body = {"contents": [{"parts": [{"text": "1+5는? 숫자만."}]}]}
    if thinking is not None:
        body["generationConfig"] = {"thinkingConfig": thinking}
    url = ("https://generativelanguage.googleapis.com/v1beta/models/"
           f"{model}:generateContent?key={key}")
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            d = json.load(r)
            um = d.get("usageMetadata") or {}
            return {"http": r.status, "ms": int((time.time() - t0) * 1000),
                    "th": um.get("thoughtsTokenCount", 0)}
    except urllib.error.HTTPError as e:
        msg = ""
        try:
            msg = json.loads(e.read().decode()).get("error", {}).get("message", "")[:90]
        except Exception:
            pass
        return {"http": e.code, "ms": int((time.time() - t0) * 1000), "err": msg}
    except Exception as e:
        return {"http": "EXC", "err": str(e)[:90]}


for m in MODELS:
    print(f"{m:28s}", call(m), "| think512:", call(m, {"thinkingBudget": 512}))
