#!/usr/bin/env python3
"""회귀 테스트 — 여러 유형의 실제 작업을 돌려 성공/실패를 기록한다.

사용법: python3 regress.py [작업번호...]
결과는 ~/agent/logs/regress-<시각>.json 에 남는다.
"""
import json
import sys
import time
import traceback
from pathlib import Path

import paths as _paths
AGENT = _paths.HOME
OUT = AGENT / "out"
QUEUE = AGENT / "queue"
APP = AGENT / "app"
sys.path.insert(0, str(APP))

TASKS = [
    ("weather", "네이버에서 광주 날씨 알려줘", 6),
    ("search", "네이버에서 '부산 여행' 검색해서 블로그 글 제목 3개 알려줘", 8),
    ("youtube", "유튜브에서 '파이썬 강의' 검색해서 첫 영상 제목과 조회수 알려줘", 8),
    ("news", "다음 뉴스에서 오늘 IT 관련 기사 제목 하나 알려줘", 8),
    ("form", "네이버 검색창에 '서울 맛집' 입력하고 결과 개수 알려줘", 8),
    ("multi", "네이버에서 대전 날씨랑 울산 날씨 둘 다 알려줘", 10),
    ("scroll", "네이버 뉴스에서 스크롤해서 세 번째 기사 제목 알려줘", 8),
    ("tabs", "유튜브 열고 네이버도 열어서 두 사이트 제목 알려줘", 10),
]


def run_one(name, goal, steps):
    import agent
    t0 = time.time()
    events = []
    try:
        # 회귀 실행도 job_id 를 남긴다. 안 남기면 token_usage 에 빈 값이 쌓여
        # 실제 사용자 작업과 구분이 안 된다(2026-12-08: 116건이 이 경로였다).
        ans = agent.run(goal, "gemini-3.8-flash", steps,
                        job_id="regress-" + name[:12],
                        progress=lambda e: events.append(e))
        ok = bool(ans) and "⚠️" not in (ans or "")[:4]
        return {"name": name, "goal": goal, "ok": ok, "sec": round(time.time() - t0, 1),
                "answer": (ans or "")[:400],
                "tools": [e.get("tool") for e in events if e.get("kind") == "step"]}
    except Exception as e:
        return {"name": name, "goal": goal, "ok": False,
                "sec": round(time.time() - t0, 1),
                "error": f"{type(e).__name__}: {e}",
                "trace": traceback.format_exc()[-500:]}


def main():
    picks = sys.argv[1:]
    tasks = [t for t in TASKS if not picks or t[0] in picks]
    results = []
    for name, goal, steps in tasks:
        print(f"\n=== {name}: {goal}", flush=True)
        r = run_one(name, goal, steps)
        print(("  성공" if r["ok"] else "  실패"), f"{r['sec']}초", flush=True)
        print("  ", (r.get("answer") or r.get("error") or "")[:180].replace("\n", " "), flush=True)
        results.append(r)
        time.sleep(2)

    path = AGENT / "logs" / f"regress-{time.strftime('%m%d-%H%M')}.json"
    path.write_text(json.dumps(results, ensure_ascii=False, indent=2))
    ok = sum(1 for r in results if r["ok"])
    print(f"\n결과: {ok}/{len(results)} 성공 → {path}", flush=True)


if __name__ == "__main__":
    main()
