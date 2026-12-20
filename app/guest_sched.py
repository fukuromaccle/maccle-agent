#!/usr/bin/env python3
"""게스트 전용 예약 실행기.

게스트가 add_schedule 로 건 예약을 게스트 자리(AGENT_HOME)에서 돌린다.
주인 예약과 섞이지 않도록 프로세스를 따로 띄운다.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import scheduler  # noqa: E402

if __name__ == "__main__":
    import os as _o, sys as _s
    if _o.environ.get("MACCLE_CANARY_MODE") == "1":
        _s.stderr.write("canary mode: 백그라운드 워커는 실행하지 않습니다\n")
        _s.exit(0)
    scheduler.main()
