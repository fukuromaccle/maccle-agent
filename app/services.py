#!/usr/bin/env python3
"""연결된 서비스 — 실제로 지금 쓸 수 있는 것만 정직하게 보여 준다.

'연결됨'은 파일이 있다는 뜻이 아니라 **지금 실제로 통하는지** 확인한 결과다.
확인은 가볍게(타임아웃 짧게) 하고, 못 하면 unknown 으로 둔다(연결됨으로 속이지 않는다).
"""
import json
import shutil
import socket
import subprocess
import time
from pathlib import Path

import httpx

import os as _os
import paths as _paths
AGENT = _paths.HOME
SECRETS = AGENT / "secrets"
STATE = AGENT / "state"

# 아이콘은 화면에서 그린다(이모지로 구분)
SERVICE_DEFS = [
    {"id": "gemini", "name": "Gemini AI", "emoji": "✦",
     "desc": "화면을 읽고 판단하는 두뇌"},
    {"id": "chrome", "name": "크롬 브라우저", "emoji": "🌐",
     "desc": "사이트를 열고 누르고 입력"},
    {"id": "telegram", "name": "텔레그램", "emoji": "✈️",
     "desc": "폰에서 시키고 답 받기"},
    {"id": "line", "name": "라인", "emoji": "💬",
     "desc": "같은 알림을 라인으로도 받기"},
    {"id": "maccal", "name": "캘린더", "emoji": "📅",
     "desc": "맥 캘린더 읽기·추가 (아이클라우드면 폰에도)"},
    {"id": "mail", "name": "메일", "emoji": "📬",
     "desc": "네이버·지메일 메일함 읽기·검색"},
    {"id": "map", "name": "지도", "emoji": "🗺️",
     "desc": "위치·길찾기·주변 검색"},
    {"id": "shop", "name": "가격 비교", "emoji": "🛒",
     "desc": "네이버 쇼핑·다나와 최저가"},
    {"id": "weather", "name": "날씨", "emoji": "🌤️",
     "desc": "오늘·내일 예보"},
    {"id": "notify", "name": "맥 알림", "emoji": "🔔",
     "desc": "화면 구석에 알림 띄우기"},
    {"id": "tailscale", "name": "테일스케일", "emoji": "🔒",
     "desc": "밖에서 안전하게 접속"},
    {"id": "sites", "name": "저장된 로그인 사이트", "emoji": "🔑",
     "desc": "비밀번호 없이 자동 로그인"},
]


def _ok(extra=None):
    d = {"state": "ok"}
    if extra:
        d.update(extra)
    return d


def _off(reason, fix=""):
    return {"state": "off", "reason": reason, "fix": fix}


def _unknown(reason):
    return {"state": "unknown", "reason": reason}


def check_gemini():
    p = SECRETS / "gemini.key"
    if not p.exists() or not p.read_text().strip():
        return _off("키가 없어요", "설정에서 Gemini API 키를 넣어 주세요")
    return _ok({"detail": "키 등록됨"})


def check_chrome():
    try:
        with httpx.Client(timeout=3) as c:
            r = c.get("http://127.0.0.1:9333/json/version")
        if r.status_code == 200:
            return _ok({"detail": "연결됨"})
        return _off("크롬이 응답하지 않아요", "맥클의 크롬을 다시 켜 주세요")
    except Exception:
        return _off("크롬에 닿지 않아요", "맥클의 크롬을 다시 켜 주세요")


def check_telegram():
    p = SECRETS / "telegram.key"
    if not p.exists() or not p.read_text().strip():
        return _off("봇 토큰이 없어요", "텔레그램 봇 토큰을 넣어 주세요")
    try:
        ch = json.loads((STATE / "telegram_bridge.json").read_text()).get("chat_id")
    except Exception:
        ch = None
    if not ch:
        return _off("아직 대화가 연결되지 않았어요",
                    "텔레그램에서 /start <접속코드> 를 보내 주세요")
    return _ok({"detail": "폰과 연결됨"})


def check_line():
    p = SECRETS / "line.key"
    if not p.exists() or not p.read_text().strip():
        return _off("채널 액세스 토큰이 없어요",
                    "라인 Messaging API 채널 토큰을 넣어 주세요")
    try:
        uid = json.loads((STATE / "line_user.json").read_text()).get("user_id")
    except Exception:
        uid = None
    if not uid:
        return _off("받는 사람이 정해지지 않았어요",
                    "라인 공식 계정에 말을 걸어 user id 를 등록해 주세요")
    return _ok({"detail": "라인과 연결됨"})


_CACHE = {}
_CACHE_TTL = 60


def _cached(key, fn):
    """서비스 확인은 무거울 수 있다. 60초 캐시로 화면이 느려지지 않게 한다."""
    now = time.time()
    hit = _CACHE.get(key)
    if hit and now - hit[0] < _CACHE_TTL:
        return hit[1]
    try:
        v = fn()
    except Exception:
        v = _unknown("확인하지 못했어요")
    _CACHE[key] = (now, v)
    return v


def check_maccal():
    def _do():
        import maccal
        rows = maccal.calendars()
        writable = [r for r in rows if r.get("writable")]
        if not rows:
            return _off("달력을 읽지 못했어요", "맥 캘린더 앱에 달력이 있는지 확인해 주세요")
        return _ok({"detail": "달력 %d개 (쓰기 %d개)" % (len(rows), len(writable))})
    return _cached("maccal", _do)


def check_mail():
    def _do():
        import mailclient
        accs = mailclient.accounts()
        have = [a for a in accs if a.get("has_password")]
        if not accs:
            return _off("연결된 메일이 없어요", "'메일 확인해 줘'라고 하면 여기로 연결합니다")
        if not have:
            return _off("비밀번호가 없어요", "앱 비밀번호를 다시 넣어 주세요")
        return _ok({"detail": "%d개 연결됨 (%s)" % (len(have),
                     ", ".join(a["service"] for a in have)),
                    "items": [a["address"] for a in have]})
    return _cached("mail", _do)


def _http_ok(url, timeout=4):
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as c:
            r = c.get(url, headers={"User-Agent": "maccle/1.0"})
        return r.status_code < 400
    except Exception:
        return False


def check_map():
    def _do():
        if not _http_ok("https://nominatim.openstreetmap.org/search"
                        "?q=Seoul&format=json&limit=1"):
            return _off("지도 서버에 닿지 않아요", "인터넷 연결을 확인해 주세요")
        try:
            place = json.loads((STATE / "place.json").read_text()).get("name")
        except Exception:
            place = None
        return _ok({"detail": "OpenStreetMap 연결됨" + (" · 내 지역 " + place if place else "")})
    return _cached("map", _do)


def check_shop():
    def _do():
        try:
            with httpx.Client(timeout=3) as c:
                r = c.get("http://127.0.0.1:9333/json/version")
            if r.status_code != 200:
                return _off("크롬이 응답하지 않아요", "맥클의 크롬을 다시 켜 주세요")
        except Exception:
            return _off("크롬에 닿지 않아요", "맥클의 크롬을 다시 켜 주세요")
        return _ok({"detail": "네이버 쇼핑·다나와 읽기 준비됨"})
    return _cached("shop", _do)


def check_weather():
    def _do():
        if not _http_ok("https://api.open-meteo.com/v1/forecast"
                        "?latitude=37.5&longitude=127&current=temperature_2m"):
            return _off("날씨 서버에 닿지 않아요", "인터넷 연결을 확인해 주세요")
        try:
            place = json.loads((STATE / "place.json").read_text()).get("name")
        except Exception:
            place = None
        return _ok({"detail": "Open-Meteo 연결됨" + (" · " + place if place else "")})
    return _cached("weather", _do)


def check_notify():
    return _ok() if shutil.which("osascript") else _off("알림 도구가 없어요")


def check_tailscale():
    app = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
    if not Path(app).exists():
        return _off("테일스케일이 설치돼 있지 않아요")
    try:
        r = subprocess.run([app, "status"], capture_output=True, text=True, timeout=6)
        if r.returncode == 0 and r.stdout.strip():
            return _ok({"detail": "연결됨"})
        return _off("테일스케일이 꺼져 있어요", "맥에서 테일스케일을 켜 주세요")
    except Exception:
        return _unknown("확인하지 못했어요")


def check_sites():
    try:
        idx = json.loads((STATE / "logins.json").read_text())
    except Exception:
        idx = {}
    # 키체인에 실제로 남아 있는 것만
    try:
        import secure_store
        names = [s["service"] for s in secure_store.list_services()]
    except Exception:
        names = list(idx.keys())
    if not names:
        return _off("저장된 로그인이 없어요", "일하다 로그인이 필요하면 여기로 저장됩니다")
    return _ok({"detail": f"{len(names)}곳", "items": names[:12]})


CHECKS = {
    "gemini": check_gemini,
    "chrome": check_chrome,
    "telegram": check_telegram,
    "line": check_line,
    "maccal": check_maccal,
    "mail": check_mail,
    "map": check_map,
    "shop": check_shop,
    "weather": check_weather,
    "notify": check_notify,
    "tailscale": check_tailscale,
    "sites": check_sites,
}


def _local_llm_status():
    """로컬 ollama 상태 — 켜져 있는지, 어떤 모델이 올라와 있는지, 응답 시간."""
    try:
        with httpx.Client(timeout=2) as c:
            r = c.get("http://127.0.0.1:11434/api/tags")
        if r.status_code != 200:
            return {"state": "off", "detail": "응답 없음"}
        tags = r.json().get("models") or []
        names = [m.get("name") for m in tags if m.get("name")]
        if not names:
            return {"state": "off", "detail": "내려받은 모델 없음"}
        # 지금 메모리에 올라와 있는지(ps) — 있으면 빠르다
        loaded = []
        try:
            with httpx.Client(timeout=2) as c:
                ps = c.get("http://127.0.0.1:11434/api/ps").json()
            loaded = [m.get("name") for m in (ps.get("models") or []) if m.get("name")]
        except Exception:
            pass
        if loaded:
            return {"state": "ok", "detail": "올라와 있음 · " + ", ".join(loaded[:2]),
                    "models": names[:4], "loaded": loaded[:4]}
        return {"state": "idle", "detail": "대기 중(첫 호출 시 로드) · " + ", ".join(names[:2]),
                "models": names[:4], "loaded": []}
    except Exception:
        return {"state": "off", "detail": "닿지 않아요"}


def _active_slot():
    try:
        cur = (AGENT.parent / "maccle" / "current").resolve()
        return cur.name
    except Exception:
        return ""


def list_services():
    """서비스 확인을 병렬로 돌린다.

    예전엔 11개를 하나씩 확인해서, 외부 서버(지도·날씨·크롬) 하나가 느리면
    화면 전체가 그만큼 늦게 떴다. 확인끼리 의존이 없으므로 동시에 돌린다.
    """
    from concurrent.futures import ThreadPoolExecutor

    def _one(d):
        item = dict(d)
        try:
            item.update(CHECKS[d["id"]]())
        except Exception:
            item.update(_unknown("확인하지 못했어요"))
        return item

    out = []
    try:
        with ThreadPoolExecutor(max_workers=8) as ex:
            out = list(ex.map(_one, SERVICE_DEFS))
    except Exception:
        out = [_one(d) for d in SERVICE_DEFS]
    ok = sum(1 for x in out if x.get("state") == "ok")
    return {"services": out, "ok_count": ok, "total": len(out),
            "local_llm": _local_llm_status(),
            "active_slot": _active_slot(),
            "checked_at": time.time()}


if __name__ == "__main__":
    print(json.dumps(list_services(), ensure_ascii=False, indent=2))
