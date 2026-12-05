#!/usr/bin/env python3
"""주 1회 회귀 테스트를 돌려 스스로 상태를 확인한다.

사용자에게 매번 알리지 않는다. 실패가 있을 때만 맥 알림을 띄우고 로그에 남긴다.
(브라우저를 5분쯤 쓰므로 새벽에 돌린다)
"""
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

APP = Path.home() / "agent" / "app"
LOGS = Path.home() / "agent" / "logs"
PY = APP / ".venv" / "bin" / "python"


def notify(title, body):
    try:
        subprocess.run(["osascript", "-e",
                        f'display notification {json.dumps(body)[:300]} with title {json.dumps(title)}'],
                       capture_output=True, timeout=10)
    except Exception:
        pass


def main():
    LOGS.mkdir(parents=True, exist_ok=True)
    out = LOGS / "weekly-regress.log"
    try:
        r = subprocess.run([str(PY), "-u", "regress.py"], cwd=str(APP),
                           capture_output=True, text=True, timeout=1800)
        tail = (r.stdout or "")[-4000:]
    except Exception as e:
        tail = f"실행 실패: {type(e).__name__}: {e}"
        r = None
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    line = "성공" if (r and "결과: 8/8" in (r.stdout or "")) else "실패"
    with out.open("a") as f:
        f.write(f"\n===== {stamp} {line} =====\n{tail}\n")
    if line == "실패":
        # 실패한 항목만 짧게 뽑아 알린다
        bad = [ln for ln in tail.splitlines() if ln.startswith("=== ")][-3:]
        notify("맥미니 주간 점검: 실패", " / ".join(bad) or "회귀 테스트에서 실패가 있었어요.")
        print("실패 — 알림 보냄", flush=True)
    else:
        print("성공", flush=True)


if __name__ == "__main__":
    main()
