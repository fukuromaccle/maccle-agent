#!/usr/bin/env python3
"""토큰 사용량 요약.

~/agent/logs/token_usage.jsonl 을 읽어 일별·모듈별·모델별로
입력/캐시/출력 토큰, 캐시 적중률, 추정 비용을 보여 준다.

    python token_stats.py              # 최근 7일, 모듈별
    python token_stats.py --days 1     # 오늘만
    python token_stats.py --by model   # 모델별
"""
import argparse
import json
import os
import time
from collections import defaultdict

LOG = os.path.expanduser("~/agent/logs/token_usage.jsonl")

# 대략 단가(USD/1M). 청구서가 아니라 상대 비교용.
PRICE = {
    "gemini-3.8-flash": {"in": 0.30, "cached": 0.075, "out": 2.50},
    "gemini-3.5-flash-lite": {"in": 0.10, "cached": 0.025, "out": 0.40},
}


def cost(model, prompt, cached, out):
    p = PRICE.get(model or "")
    if not p:
        return 0.0
    fresh = max(0, (prompt or 0) - (cached or 0))
    return (fresh * p["in"] + (cached or 0) * p["cached"] +
            (out or 0) * p["out"]) / 1_000_000.0


def load(days):
    cutoff = time.time() - days * 86400
    rows = []
    if not os.path.exists(LOG):
        return rows
    with open(LOG, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except Exception:
                continue
            if r.get("ts", 0) >= cutoff:
                rows.append(r)
    return rows


def summarize(rows, key):
    agg = defaultdict(lambda: {"n": 0, "prompt": 0, "cached": 0, "out": 0,
                               "cost": 0.0, "local": 0})
    for r in rows:
        k = r.get(key) or "(없음)"
        a = agg[k]
        a["n"] += 1
        a["prompt"] += r.get("prompt") or 0
        a["cached"] += r.get("cached") or 0
        a["out"] += r.get("out") or 0
        a["local"] += 1 if r.get("is_local") else 0
        # 레코드에 cost_usd 가 있으면 그것을 쓴다. 여기 PRICE 표는 일부 모델만
        # 담고 있어서, 표에 없는 모델(이미지 생성 등)이 0 으로 잡혔다(2026-12-09).
        if r.get("is_local"):
            pass
        elif r.get("cost_usd") is not None:
            a["cost"] += r["cost_usd"]
        else:
            a["cost"] += cost(r.get("model"), r.get("prompt"), r.get("cached"),
                              r.get("out"))
    return agg


def pct(cached, prompt):
    if not prompt:
        return 0.0
    return 100.0 * cached / prompt


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--by", default="caller",
                    choices=["caller", "model", "day", "job_id"])
    a = ap.parse_args()

    rows = load(a.days)
    if not rows:
        print(f"최근 {a.days}일 기록이 없습니다: {LOG}")
        return

    if a.by == "day":
        for r in rows:
            r["day"] = time.strftime("%Y-%m-%d", time.localtime(r.get("ts", 0)))

    agg = summarize(rows, a.by)
    print(f"=== 최근 {a.days}일 · {a.by} 별 ===")
    print(f"{a.by:<22} {'호출':>5} {'입력':>10} {'캐시':>10} {'출력':>8} {'적중률':>7} {'비용$':>9} {'로컬':>5}")
    tot = {"n": 0, "prompt": 0, "cached": 0, "out": 0, "cost": 0.0}
    for k in sorted(agg, key=lambda x: -agg[x]["prompt"]):
        v = agg[k]
        for f in tot:
            tot[f] += v[f]
        print(f"{str(k)[:22]:<22} {v['n']:>5} {v['prompt']:>10,} {v['cached']:>10,} "
              f"{v['out']:>8,} {pct(v['cached'], v['prompt']):>6.1f}% "
              f"{v['cost']:>9.4f} {v['local']:>5}")
    print("-" * 82)
    print(f"{'합계':<22} {tot['n']:>5} {tot['prompt']:>10,} {tot['cached']:>10,} "
          f"{tot['out']:>8,} {pct(tot['cached'], tot['prompt']):>6.1f}% "
          f"{tot['cost']:>9.4f}")


if __name__ == "__main__":
    main()
