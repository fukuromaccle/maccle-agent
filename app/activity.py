"""작업 활동 기록(activity) — 언제, 누가(대화·예약), 무엇을, 어떻게 끝났는지 한 줄씩.

OpenBot 의 activity 화면에서 가져온 것. 감사 로그(audit)가 '도구를 썼나'라면
이쪽은 '작업이 어떻게 끝났나'다. ~/agent/activity/YYYY-MM-DD.jsonl 에 쌓고 30일만 남긴다.
읽기 전용 조회는 /api/activity.
"""
import json
import time
from pathlib import Path

import paths as _paths

ACT = _paths.HOME / "activity"


def _path(day=None):
    d = time.strftime("%Y-%m-%d") if day is None else day
    return ACT / f"activity-{d}.jsonl"


def note(job, status, title="", goal="", caller="", model="", thread="",
         elapsed=None, steps=None, note=""):
    """한 작업이 끝날 때 한 줄. 실패해도 본 작업을 멈추지 않는다."""
    try:
        row = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "job": (job or "")[:80],
            "status": status or "",
            "caller": caller or "",
            "model": model or "",
            "thread": thread or "",
            "title": (title or "")[:120],
            "goal": (goal or "")[:200],
        }
        if elapsed is not None:
            row["elapsed"] = round(float(elapsed), 1)
        if steps is not None:
            row["steps"] = int(steps)
        if note:
            row["note"] = str(note)[:200]
        ACT.mkdir(parents=True, exist_ok=True)
        with _path().open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        return True
    except Exception:
        return False


def tail(n=50, day=None):
    p = _path(day)
    if not p.exists():
        return []
    out = []
    for ln in p.read_text(errors="ignore").splitlines()[-n:]:
        try:
            out.append(json.loads(ln))
        except Exception:
            continue
    return out


def counts(day=None):
    c = {}
    for r in tail(5000, day):
        s = r.get("status") or "?"
        c[s] = c.get(s, 0) + 1
    return c


def prune(keep_days=30):
    try:
        files = sorted(ACT.glob("activity-*.jsonl"))
        for f in files[:-keep_days]:
            f.unlink(missing_ok=True)
    except Exception:
        pass
