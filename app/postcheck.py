"""배포 후 검증: 5계층 라우팅·단가표·ideas 폴백·API 필터."""
import json
import os
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, os.getcwd())
import router  # noqa
import telemetry  # noqa
import config  # noqa

BASE = "http://127.0.0.1:8765"

CASES = [
    ("오늘 날씨 알려줘", "local"),
    ("1+5는?", "nano"),
    ("example.com 열어서 제목 알려줘", "lite"),
    ("전자소송 확인해줘", "main"),
    ("사이버트럭 법인 vs 개인 출고 세무 비교 보고서 정리해 줘", "pro"),
]

print("=== 1) 5계층 라우팅 ===")
ok = 0
for goal, want in CASES:
    m, r = router.decide(goal)
    hit = "OK" if m == want else "MISS"
    if m == want:
        ok += 1
    print(f"  [{hit}] {goal[:36]:38s} → {m:6s} ({r})")
print(f"  {ok}/{len(CASES)} 일치")

print("\n=== 2) 계층별 실제 모델 ===")
for t in ("local", "nano", "lite", "main", "pro"):
    print(f"  {t:6s} → {config.tier(t)}")

print("\n=== 3) 단가표 (1M 토큰 기준) ===")
for m, want in [("gemini-3.5-flash-lite", 0.30), ("gemini-3.1-flash-lite", 0.25),
                ("gemini-3.8-flash", 0.75), ("gemini-4-hydrogen", 1.50),
                ("gemini-2.5-flash-lite", 0.10), ("gemini-4-neon", 3.00),
                ("gemini-4-carbon", 4.00), ("gemini-3.1-pro-preview", 2.00)]:
    got = telemetry._price(m, 1_000_000, 0, 0, 0)
    hit = "OK" if got is not None and abs(got - want) < 1e-9 else "MISS"
    print(f"  [{hit}] {m:28s} in=${got} (기대 ${want})")
out_test = telemetry._price("gemini-3.8-flash", 0, 0, 1_000_000, 1_000_000)
print(f"  출력+thoughts 합산(2M out) = ${out_test} (기대 $7.50)")

print("\n=== 4) /api/engine 필터·tiers ===")
with urllib.request.urlopen(BASE + "/api/engine", timeout=30) as r:
    d = json.load(r)
names = [m["name"] for m in d.get("api", [])]
bad = ["antigravity-preview-05-2026", "antigravity-preview-09-2026",
       "antigravity-preview-latest", "gemini-omni-1.1-flash",
       "gemini-4-argon", "gemini-2.5-flash-lite"]
print("  남은 제외대상:", [b for b in bad if b in names] or "없음")
print("  api 모델 수:", len(names))
print("  tiers:", {k: v["now"] for k, v in (d.get("tiers") or {}).items()})

print("\n=== 5) ideas 폴백 순서 (소스 확인) ===")
src = Path("ideas.py").read_text()
i_loc = src.find("_gen_local(prompt)")
i_api = src.find("model_nano()")
print("  로컬 먼저:", 0 < i_loc < i_api if i_api > 0 else "확인불가")
print("  nano 폴백:", i_api > 0)
print("  model_lite 잔존:", "model_lite" in src)
