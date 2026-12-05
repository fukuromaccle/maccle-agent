#!/usr/bin/env python3
"""사람 개입 루프 감시자.

에이전트가 ask_human을 부르면 ~/agent/handoff/req-*.json 이 생긴다.
이 감시자가 그 파일을 읽어 사용자(채팅)에게 알릴 형태로 정리한다.
사용자가 맥미니 화면에서 직접 로그인을 마치면 ~/agent/handoff/done 을 만들면 된다.
"""
import json
import sys
import time
import os as _os
from pathlib import Path

import paths as _paths
AGENT = _paths.HOME
HANDOFF = AGENT / "handoff"


def main():
    HANDOFF.mkdir(parents=True, exist_ok=True)
    print("handoff watcher 시작", flush=True)
    seen = set()
    while True:
        for f in sorted(HANDOFF.glob("req-*.json")):
            if f.name in seen:
                continue
            seen.add(f.name)
            try:
                d = json.loads(f.read_text())
            except Exception:
                continue
            print("=" * 50, flush=True)
            print("사람 필요:", d.get("reason"), flush=True)
            print("URL:", d.get("url"), flush=True)
            print("스크린샷:", d.get("shot"), flush=True)
            print("끝내면: touch ~/agent/handoff/done", flush=True)
        time.sleep(2)


if __name__ == "__main__":
    import os as _o, sys as _s
    if _o.environ.get("MACCLE_CANARY_MODE") == "1":
        _s.stderr.write("canary mode: 백그라운드 워커는 실행하지 않습니다\n")
        _s.exit(0)
    main()
