"""paths.py — 데이터 루트를 한 곳에서만 결정한다.

MACCLE_SHARED_DIR > MACCLE_HOME > AGENT_HOME > ~/agent 순서.
심볼릭 링크(current/app)를 풀지 않으므로 blue/green 이 같은 데이터를 본다.
"""
import os
from pathlib import Path


def _root() -> Path:
    for key in ("MACCLE_SHARED_DIR", "MACCLE_HOME", "AGENT_HOME"):
        v = os.environ.get(key)
        if v:
            return Path(v).expanduser()
    return Path.home() / "agent"


HOME = _root()
