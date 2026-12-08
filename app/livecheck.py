"""배포 후 신규 모델 3종 실호출 + cost_usd 기록 확인."""
import json
import os
import sys
import time

sys.path.insert(0, os.getcwd())
import agent  # noqa
import telemetry  # noqa
import config  # noqa

print("=== 신규 계층 실호출 (agent.gemini_call 경유) ===")
for tier in ("nano", "lite", "pro"):
    m = config.tier(tier)
    t0 = time.time()
    try:
        r = agent.gemini_call(m, [{"role": "user", "parts": [{"text": "1+5는? 숫자만."}]}],
                              caller="postcheck")
        ms = int((time.time() - t0) * 1000)
        um = (r or {}).get("usageMetadata") or {}
        txt = ""
        for c in (r.get("candidates") or []):
            for p in ((c.get("content") or {}).get("parts") or []):
                txt += p.get("text") or ""
        cost = telemetry._price(m, um.get("promptTokenCount", 0),
                                um.get("cachedContentTokenCount", 0),
                                um.get("candidatesTokenCount", 0),
                                um.get("thoughtsTokenCount", 0))
        print(f"  {tier:5s} {m:22s} {ms:5d}ms thoughts={um.get('thoughtsTokenCount',0):4d} "
              f"in={um.get('promptTokenCount',0)} out={um.get('candidatesTokenCount',0)} "
              f"cost=${cost} 답={txt.strip()[:12]!r}")
    except Exception as e:
        print(f"  {tier:5s} {m:22s} 실패: {str(e)[:110]}")

print("\n=== 최근 기록된 cost_usd (token_usage.jsonl 마지막 3줄) ===")
p = os.path.expanduser("~/agent/logs/token_usage.jsonl")
try:
    with open(p) as f:
        lines = f.readlines()[-3:]
    for ln in lines:
        d = json.loads(ln)
        print(f"  {d.get('model')} caller={d.get('caller')} cost={d.get('cost_usd')} "
              f"th={d.get('thoughts')}")
except Exception as e:
    print("  읽기 실패:", e)
