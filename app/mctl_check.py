"""mctl check — 예약 대상의 '변동 없음'을 LLM 없이 먼저 확인한다.

precheck_bebememo 와 같은 사상이다. 대상 페이지의 핵심 텍스트 해시를
~/agent/state/precheck_<target>.json 에 남겨 두고, 다음 회차에 같으면
SKIP 을 돌려 스케줄러가 LLM 을 깨우지 않게 한다.

반환은 두 가지 형태다.
  · check(target, precheck=False)  → 지금 상태 텍스트(사람·에이전트가 읽는다)
  · check(target, precheck=True)   → "SKIP …" 또는 "CHANGED …" + 바뀐 부분

지금은 httpx 로 안정적으로 읽히는 대상만 등록한다. 크롬이 있어야 하는
대상(애니시아·SF Port 등)은 BROWSER_ONLY 에 적어 두고, 부르면 그 사실을
정직하게 돌려준다. 억지로 구현하지 않는다.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path

import mctl_web

STATE = Path.home() / "agent" / "state"

# target -> {"url":..., "pick": 정규식(없으면 본문 전체), "label": 설명}
TARGETS = {
    "vesselfinder_sf": {
        "url": "https://www.vesselfinder.com/ports/USSFO001",
        "pick": None,
        "label": "SF 항구 예상 선박(VesselFinder)",
    },
}

# 크롬 유지가 필요한 대상. 이유를 함께 적는다.
BROWSER_ONLY = {
    "anissia_apply": "Cloudflare 차단 — httpx 로 못 읽는다",
    "anissia_inquiry": "Cloudflare 차단 — httpx 로 못 읽는다",
    "sfport_maritime": "JS 렌더(PDF 목록) — 크롬 필요",
    "tesla_vin": "로그인 세션 + JS 렌더 — 크롬 필요(vin_check 도구가 담당)",
    "kidsnote": "로그인 벽 — 크롬 필요",
}

MAX_DIFF = 1200


def _state_file(target: str) -> Path:
    safe = re.sub(r"[^a-zA-Z0-9_.-]", "_", target)
    return STATE / ("precheck_%s.json" % safe)


def _norm(text: str) -> str:
    """비교용 정규화 — 공백·날짜시각·숫자 흔들림을 줄인다."""
    t = text or ""
    t = re.sub(r"\s+", " ", t)
    return t.strip()


def _digest(text: str) -> str:
    return hashlib.sha256(_norm(text).encode("utf-8")).hexdigest()[:32]


def check(target: str, precheck: bool = False) -> str:
    target = (target or "").strip()
    if not target:
        return "확인할 대상을 줘라. 쓸 수 있는 것: %s / 브라우저 유지: %s" % (
            ", ".join(sorted(TARGETS)), ", ".join(sorted(BROWSER_ONLY)))
    if target in BROWSER_ONLY:
        return ("BROWSER_ONLY: %s — %s\n이 대상은 mctl check 로 0토큰 확인을 할 수 없다. "
                "크롬(또는 전용 도구)으로 확인해야 한다." % (target, BROWSER_ONLY[target]))
    spec = TARGETS.get(target)
    if not spec:
        return ("모르는 대상: %s\n쓸 수 있는 것: %s / 브라우저 유지: %s"
                % (target, ", ".join(sorted(TARGETS)), ", ".join(sorted(BROWSER_ONLY))))

    d = mctl_web.fetch(spec["url"])
    if d.get("need_browser"):
        return ("BROWSER_NEEDED: %s — %s\n이번에는 0토큰 확인을 못 했다. 크롬으로 확인해라."
                % (target, d.get("reason", "")))
    if not d.get("ok"):
        return "확인 실패: %s — %s" % (target, d.get("reason", ""))

    text = d.get("text") or ""
    pick = spec.get("pick")
    if pick:
        m = re.search(pick, text, re.S)
        if m:
            text = m.group(0)

    h = _digest(text)
    f = _state_file(target)
    prev = {}
    try:
        if f.exists():
            prev = json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        prev = {}

    if not precheck:
        return ("%s\n주소: %s\n해시: %s\n\n%s"
                % (spec.get("label", target), spec["url"], h, text[:2000]))

    if prev.get("hash") == h:
        return ("SKIP: %s 변동 없음 (해시 %s, 지난 확인 %s)"
                % (target, h, prev.get("at", "?")))

    old_text = prev.get("text") or ""
    diff = ""
    if old_text:
        # 줄 단위로 새로 생긴 것만 추린다
        old_lines = set(_norm(old_text).split(" "))
        new_lines = [ln for ln in text.splitlines() if ln.strip()]
        fresh = [ln for ln in new_lines
                 if not all(w in old_lines for w in _norm(ln).split(" ")[:6])]
        diff = "\n".join(fresh[:40])[:MAX_DIFF]
    else:
        diff = text[:MAX_DIFF]

    try:
        STATE.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"hash": h, "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                 "text": text[:4000]}, ensure_ascii=False),
                     encoding="utf-8")
    except Exception:
        pass

    if prev.get("hash") is None:
        return "CHANGED(첫 기록): %s\n\n%s" % (target, diff)
    return "CHANGED: %s\n\n[바뀐 부분]\n%s" % (target, diff or text[:MAX_DIFF])
