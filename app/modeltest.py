"""신규 모델 3종 실호출 + thinkingConfig 수용 여부 사전 테스트."""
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
print("key:", "있음" if key else "없음")

MODELS = ["gemini-2.5-flash-lite", "gemini-3.1-flash-lite", "gemini-4-hydrogen"]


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
        with urllib.request.urlopen(req, timeout=45) as r:
            d = json.load(r)
            ms = int((time.time() - t0) * 1000)
            um = d.get("usageMetadata") or {}
            txt = ""
            for c in (d.get("candidates") or []):
                for p in ((c.get("content") or {}).get("parts") or []):
                    txt += p.get("text") or ""
            return {"http": r.status, "ms": ms, "text": txt.strip()[:40],
                    "thoughts": um.get("thoughtsTokenCount", 0),
                    "in": um.get("promptTokenCount", 0),
                    "out": um.get("candidatesTokenCount", 0)}
    except urllib.error.HTTPError as e:
        return {"http": e.code, "ms": int((time.time() - t0) * 1000),
                "err": e.read().decode()[:200]}
    except Exception as e:
        return {"http": "EXC", "ms": int((time.time() - t0) * 1000), "err": str(e)[:150]}


for m in MODELS:
    print("\n==", m)
    print(" 기본   :", call(m))
    print(" think512:", call(m, {"thinkingBudget": 512}))
    if m == "gemini-4-hydrogen":
        print(" think1024:", call(m, {"thinkingBudget": 1024}))
    else:
        print(" think0  :", call(m, {"thinkingBudget": 0}))
