"""policy.py — 도구 호출 정책 게이트 (OpenBot 의 Cedar fail-closed 정책에서 차용,).

규칙
  · forbid 가 permit 보다 세다. forbid 에 걸리면 거부한다.
  · 조건(when)을 평가할 수 없으면(형식 오류·이상값) 그 규칙에 걸린 것으로 본다(fail-closed).
  · 정책 파일이 없거나 깨져도 내장 기본 정책(DEFAULT_FORBIDS)으로 돈다.
    정책 파일: ~/agent/policy.json
      {"forbids": [{"id": "이름", "tool": "도구명 또는 *", "when": {...}, "reason": "..."}]}
    when 의 키는 도구 인자 이름이거나 맥락 값(caller, job_id)이다.
"""
import json
from pathlib import Path

import paths as _paths

AGENT = _paths.HOME
POLICY = AGENT / "policy.json"
SCHED = AGENT / "schedules"
MAX_SCHEDULES = 20   # OpenBot 의 routine 상한(20개)과 같은 값

DEFAULT_FORBIDS = [
]


def _load():
    """(forbids 목록) 을 돌려준다. 파일이 깨져도 예외를 내지 않는다."""
    extra = []
    try:
        if POLICY.exists():
            d = json.loads(POLICY.read_text())
            if isinstance(d, dict) and isinstance(d.get("forbids"), list):
                extra = [r for r in d["forbids"] if isinstance(r, dict)]
    except Exception:
        extra = []
    return list(DEFAULT_FORBIDS) + extra


def _tool_match(rule, tool):
    t = rule.get("tool")
    if t is None:
        return False
    if isinstance(t, str):
        return t == "*" or t == tool
    if isinstance(t, list):
        return tool in t
    return None   # 알 수 없는 모양 → 호출부에서 fail-closed


def _when_match(when, args, ctx):
    """True=일치, False=불일치, None=평가 불가(호출부가 fail-closed 로 처리).

    when 의 값은 정확 일치가 기본이고, '*' 를 쓰면 부분 일치(wildcard)다.
    예: {"lang": "shell", "cmd": "*delete*"}
    """
    import fnmatch
    if when is None:
        return True
    if not isinstance(when, dict):
        return None
    for k, want in when.items():
        if k in args:
            got = args.get(k)
        elif k in ctx:
            got = ctx.get(k)
        else:
            return False
        if got is None:
            return False
        g = str(got).strip().lower()
        w = str(want).strip().lower()
        if "*" in w or "?" in w:
            if not fnmatch.fnmatch(g, w):
                return False
        elif g != w:
            return False
    return True


def _enabled_schedules():
    n = 0
    for f in SCHED.glob("*.json"):
        try:
            j = json.loads(f.read_text())
            if j.get("enabled", True) is not False:
                n += 1
        except Exception:
            continue
    return n


def check(tool, args=None, caller="chat", job_id=""):
    """(allowed, rule, reason) 을 돌려준다. 절대 예외를 내지 않는다."""
    args = args if isinstance(args, dict) else {}
    ctx = {"caller": caller or "chat", "job_id": job_id or ""}
    try:
        # 1) 동적 규칙: 예약 상한(OpenBot routine 20개 상한에서)
        if tool == "add_schedule":
            try:
                n = _enabled_schedules()
                if n >= MAX_SCHEDULES:
                    return (False, "policy:max-schedules",
                            f"켜진 예약이 이미 {n}개다(상한 {MAX_SCHEDULES}). 새로 걸지 말고 "
                            "기존 예약을 정리해 달라고 사용자에게 말하라.")
            except Exception:
                return (False, "policy:max-schedules-unclear",
                        "예약 개수를 셀 수 없어 새 예약을 막았다.")

        # 2) 정적 forbids
        for r in _load():
            try:
                m = _tool_match(r, tool)
                if m is None:
                    return (False, r.get("id") or "forbid-unclear",
                            r.get("reason") or "규칙의 도구 이름을 알아볼 수 없다")
                if not m:
                    continue
                w = _when_match(r.get("when"), args, ctx)
                if w is None:
                    return (False, r.get("id") or "forbid-unclear",
                            r.get("reason") or "규칙 조건을 평가할 수 없다")
                if w:
                    return (False, r.get("id") or "forbid",
                            r.get("reason") or "정책에서 막은 도구다")
            except Exception:
                return (False, "policy:error", "정책 평가 중 오류 — 안전하게 막았다")
        return (True, "", "")
    except Exception:
        # 게이트 자체가 고장나도 대화 기능 전체를 멈추지는 않는다.
        # 다만 그 사실은 호출부가 감사 로그에 남긴다.
        return (True, "policy:error-allow", "정책 평가기 오류")
