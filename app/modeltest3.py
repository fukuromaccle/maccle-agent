"""제외 대상 6개 모델 실제 상태 확인."""
import json
import os
import urllib.request
from pathlib import Path

HOME = Path(os.environ.get("MACCLE_SHARED_DIR") or Path.home() / "agent")
key = ""
for cand in (HOME / "secrets/gemini.key", HOME / "gemini.key"):
    if cand.exists():
        key = cand.read_text().strip()
        break

MODELS = ["antigravity-preview-05-2026", "antigravity-preview-09-2026",
          "antigravity-preview-latest", "gemini-3.5-flash",
          "gemini-omni-1.1-flash", "gemini-4-argon",
          "gemini-3.1-pro-preview", "gemini-4-neon"]


def call(model):
    body = {"contents": [{"parts": [{"text": "hi"}]}]}
    url = ("https://generativelanguage.googleapis.com/v1beta/models/"
           f"{model}:generateContent?key={key}")
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return f"{r.status} OK"
    except urllib.error.HTTPError as e:
        msg = ""
        try:
            msg = json.loads(e.read().decode()).get("error", {}).get("message", "")[:70]
        except Exception:
            pass
        return f"{e.code} {msg}"
    except Exception as e:
        return f"EXC {str(e)[:60]}"


for m in MODELS:
    print(f"{m:32s} {call(m)}")
