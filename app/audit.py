"""audit.py — 도구 호출 감사 로그 (OpenBot 의 gateway 감사 행에서 차용,).

모든 도구 호출(허용·거부·오류)을 한 줄씩 JSONL 로 남긴다.
  ~/agent/audit/tools-YYYY-MM-DD.jsonl

한 줄 모양:
  {"ts": "T23:30:01", "job": "…", "caller": "chat|scheduled|guest",
   "tool": "click", "decision": "allow|deny|error", "rule": "", "args": {...}}

- args 는 비밀값을 지운다(card·password·token·key·cvv·pin …).
- 게이트/노트 어느 쪽이 실패해도 본 작업을 멈추지 않는다(예외를 삼킨다).
"""
import json
import re
import time
from pathlib import Path

import paths as _paths

AUDIT = _paths.HOME / "audit"
SECRET_KEY_RE = re.compile(r"(pass|pw|secret|token|card|cvv|pin|code|key|주민|계좌)", re.I)
STR_LIMIT = 160


def _scrub(v, depth=0):
    """민감 키를 지우고 긴 문자열을 자른다."""
    if depth > 3:
        return "…"
    if isinstance(v, dict):
        out = {}
        for k, x in v.items():
            if SECRET_KEY_RE.search(str(k)):
                out[k] = "***"
            else:
                out[k] = _scrub(x, depth + 1)
        return out
    if isinstance(v, (list, tuple)):
        return [_scrub(x, depth + 1) for x in v[:20]]
    if isinstance(v, str):
        return v if len(v) <= STR_LIMIT else v[:STR_LIMIT] + "…"
    if isinstance(v, (int, float, bool)) or v is None:
        return v
    return str(v)[:STR_LIMIT]

# ── 도구 읽기/쓰기 분류 (OpenBot 의 read-only/write 권한 분리에서 차용,) ──
# 감사 로그에 kind 를 남겨 '무엇을 읽었나'와 '무엇을 바꿨나'를 가른다.
# 모르는 도구는 write 로 본다(안전한 쪽으로).
READ_TOOLS = {
    "read", "see_screen", "observe_screen", "weather", "map", "skill",
    "mac_shot", "show_image", "scroll", "back", "ask_human",
    "need_login", "need_api_key", "need_mail_account", "login_with_saved",
    "finish", "goto",
}
READ_ACTIONS = {
    "mail": {"read", "search", "list", "count", "thread", "folders"},
    "calendar": {"list", "events", "today", "search"},
    "shop": {"search", "find", "compare", "info"},
    "mac_app": {"read", "info", "list"},
}


def kind(tool, args=None):
    """'read' 또는 'write'. 모르면 write."""
    t = (tool or "").strip()
    if t in READ_TOOLS:
        return "read"
    a = (args or {}).get("action") if isinstance(args, dict) else None
    if t in READ_ACTIONS and isinstance(a, str) and a.strip().lower() in READ_ACTIONS[t]:
        return "read"
    return "write"

def _path(day=None):
    d = time.strftime("%Y-%m-%d") if day is None else day
    return AUDIT / f"tools-{d}.jsonl"


def write(job, caller, tool, decision, rule="", args=None, note=""):
    """한 줄 남긴다. 실패해도 예외를 내지 않는다."""
    try:
        row = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "job": (job or "")[:80],
            "caller": caller or "",
            "tool": tool or "",
            "kind": kind(tool, args),
            "decision": decision or "",
            "rule": (rule or "")[:80],
        }
        if args is not None:
            row["args"] = _scrub(args)
        if note:
            row["note"] = str(note)[:200]
        AUDIT.mkdir(parents=True, exist_ok=True)
        with _path().open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        return True
    except Exception:
        return False


def tail(n=50, day=None):
    """최근 n 줄을 읽는다(점검·시험용)."""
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
    """결정별 개수 {'allow': n, 'deny': n, 'error': n}."""
    c = {}
    for r in tail(5000, day):
        d = r.get("decision") or "?"
        c[d] = c.get(d, 0) + 1
    return c


def kind_counts(day=None):
    """읽기/쓰기별 개수 {'read': n, 'write': n}."""
    c = {"read": 0, "write": 0}
    for r in tail(5000, day):
        k = r.get("kind") or "write"
        c[k] = c.get(k, 0) + 1
    return c


def prune(keep_days=30):
    """오래된 감사 파일을 지운다. 하루 1회 호출된다."""
    try:
        files = sorted(AUDIT.glob("tools-*.jsonl"))
        for f in files[:-keep_days]:
            f.unlink(missing_ok=True)
    except Exception:
        pass
