#!/usr/bin/env python3
"""맥클 게스트 체험 서버.

외부 사람이 잠깐 시험해 볼 수 있게, **메인 인스턴스와 완전히 분리된** 서버.

- 데이터: MACCLE_HOME (기본 ~/agent-guest) — 메인의 chat/memory/login 에 손대지 않는다
- 크롬: 별도 프로필 + 별도 CDP(9334) — 사용자 로그인 세션이 담긴 프로필을 쓰지 않는다
- 도구: agent.run(restricted=True) — 웹페이지만. 로그인·기억·예약·맥 앱 조작 불가
- 링크: /g/<랜덤토큰>, 토큰마다 만료 시각이 있다 (기본 5분)

토큰 저장소는 메인 state 에 둔다(게스트가 지울 수 없게 하려고, 관리용).
"""
import json
import os
import secrets
import threading
import time
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse

import agent
import config as _cfg

GUEST_HOME = Path(os.environ.get("MACCLE_HOME") or (Path.home() / "agent-guest")).expanduser()
CHAT = GUEST_HOME / "chat"
CHAT_FILE = CHAT / "messages.jsonl"

# 토큰 저장소: 메인 state (게스트 홈 밖)
TOKEN_FILE = Path(os.environ.get("GUEST_TOKENS")
                  or (Path.home() / "agent" / "state" / "guests.json")).expanduser()
DEFAULT_MINUTES = int(os.environ.get("GUEST_MINUTES", "5"))
# 하루에 게스트가 돌릴 수 있는 작업 수. 게스트는 사용자와 같은 Gemini 키를 쓰므로
# 외부에 열어 두면 남의 사용량이 사용자 계정에 잡힌다. 기본 30건.
DAILY_TASK_LIMIT = int(os.environ.get("GUEST_DAILY_LIMIT", "30"))
USAGE_FILE = GUEST_HOME / "usage.json"

HERE = Path(__file__).resolve().parent
PAGE = (HERE / "guest_ui.html")

app = FastAPI()

# 게스트는 한 번에 하나만 돌린다(브라우저 연결 하나를 나눠 쓰므로)
_run_lock = threading.Lock()
# 사람 확인 대기 상태(토큰별). 게스트 화면에 보여 준다.
_pending = {}


# ---------- 토큰 ----------

def _load_tokens():
    if not TOKEN_FILE.exists():
        return {}
    try:
        return json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_tokens(d):
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")


def _purge(d, now=None):
    """만료된 토큰을 조용히 정리한다(지연 정리)."""
    now = now or time.time()
    dead = [t for t, v in d.items() if v.get("expires", 0) <= now]
    for t in dead:
        d.pop(t, None)
    return dead


def _usage_load():
    if not USAGE_FILE.exists():
        return {}
    try:
        return json.loads(USAGE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def usage_today():
    """오늘 게스트 작업이 몇 건 돌았는지. (날짜가 바뀌면 0부터)"""
    d = _usage_load()
    return int(d.get(time.strftime("%Y-%m-%d"), 0))


def usage_bump():
    d = _usage_load()
    day = time.strftime("%Y-%m-%d")
    d = {day: int(d.get(day, 0)) + 1}   # 지난 날짜는 버린다
    try:
        USAGE_FILE.parent.mkdir(parents=True, exist_ok=True)
        USAGE_FILE.write_text(json.dumps(d), encoding="utf-8")
    except Exception:
        pass
    return d[day]


def make_token(minutes=None, label=""):
    d = _load_tokens()
    _purge(d)
    tok = secrets.token_urlsafe(16)
    now = time.time()
    mins = DEFAULT_MINUTES if minutes is None else int(minutes)
    d[tok] = {"created": now, "expires": now + mins * 60,
              "label": label or "", "minutes": mins}
    _save_tokens(d)
    return tok, d[tok]


def request_base(req=None):
    """요청이 들어온 주소를 그대로 쓴다(퍼널로 들어오면 퍼널 주소).
    프록시가 Host 를 안 넘기면 환경변수, 그것도 없으면 로컬 주소."""
    if req is not None:
        try:
            b = str(req.base_url).rstrip("/")
            host = req.headers.get("host") or ""
            if host and "127.0.0.1" not in host and "localhost" not in host:
                scheme = req.headers.get("x-forwarded-proto") or req.url.scheme
                return f"{scheme}://{host}"
            if b and "127.0.0.1" not in b and "localhost" not in b:
                return b
        except Exception:
            pass
    env = os.environ.get("GUEST_BASE_URL")
    if env:
        return env.rstrip("/")
    return f"http://127.0.0.1:{os.environ.get('MACCLE_PORT', '8766')}"


def get_valid(token):
    d = _load_tokens()
    dead = _purge(d)
    if dead:
        _save_tokens(d)
    v = d.get(token)
    if not v:
        return None
    if v.get("expires", 0) <= time.time():
        return None
    return v


def revoke(token):
    d = _load_tokens()
    ok = token in d
    d.pop(token, None)
    _save_tokens(d)
    return ok


# ---------- 게스트 대화 저장 (게스트 홈에만) ----------

def _append(role, text, thread, **extra):
    CHAT.mkdir(parents=True, exist_ok=True)
    rec = {"ts": time.time(), "role": role, "text": text, "thread": thread}
    rec.update(extra)
    with open(CHAT_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _history(thread, limit=200):
    if not CHAT_FILE.exists():
        return []
    out = []
    for line in CHAT_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            m = json.loads(line)
        except Exception:
            continue
        if m.get("thread") == thread:
            out.append({"role": m.get("role"), "text": m.get("text"),
                        "ts": m.get("ts"), "done": m.get("done", True)})
    return out[-limit:]


# ---------- 작업 실행 ----------

def _run_guest(token, goal):
    """게스트 작업 하나를 그 토큰 스레드로 돌린다. 결과는 게스트 홈에만 남는다."""
    _append("user", goal, token)
    answer = ""
    try:
        with _run_lock:
            answer = agent.run(goal, model=_cfg.model_lite(), max_steps=18,
                               restricted=True,
                               job_id="guest-" + time.strftime("%m%d%H%M%S"))
    except agent.Paused as p:
        # 로그인 정보·사람 확인이 필요하다. 게스트 화면에 안내 카드를 띄운다.
        payload = p.payload or {}
        if p.kind == "cred":
            msg = ("로그인이 필요해요. 지금 게스트 체험에서는 보안 입력창을 띄울 수 없어요. "
                   "주인(맥클 사용자)에게 말씀해 주세요.")
        else:
            msg = ("사람 확인이 필요해서 여기서 멈췄어요: "
                   + (payload.get("reason") or "확인이 필요합니다"))
        answer = msg
        _pending[token] = {"kind": p.kind, "payload": payload}
    except Exception as e:
        answer = f"작업 중 문제가 생겼어요. ({type(e).__name__})"
        print(f"[게스트 오류] {type(e).__name__}: {e}", flush=True)
    if not answer:
        answer = "확인하지 못했어요. 다시 시도해 주세요."
    _append("assistant", answer, token, done=True)
    return answer


# ---------- 라우트 ----------

def _page_html():
    if PAGE.exists():
        return PAGE.read_text(encoding="utf-8")
    return "<h1>guest_ui.html 이 없습니다</h1>"


@app.get("/g/{token}", response_class=HTMLResponse)
def guest_page(token: str):
    v = get_valid(token)
    if not v:
        return HTMLResponse(_expired_html(), status_code=403)
    html = _page_html().replace("__EXPIRES__", str(int(v["expires"]))) \
                       .replace("__TOKEN__", token)
    return HTMLResponse(html)


@app.post("/g/{token}/task")
async def guest_task(token: str, request: Request):
    v = get_valid(token)
    if not v:
        return JSONResponse({"error": "expired"}, status_code=403)
    try:
        body = await request.json()
    except Exception:
        body = {}
    goal = (body.get("goal") or "").strip()
    if not goal:
        return JSONResponse({"error": "empty"}, status_code=400)
    if len(goal) > 1000:
        goal = goal[:1000]
    # 만료 시각이 지나면 실행하지 않는다(작업이 길어질 수 있으니 미리 본다)
    if v["expires"] <= time.time():
        return JSONResponse({"error": "expired"}, status_code=403)
    # 하루 사용량 제한 — 사용자 Gemini 사용량을 게스트가 다 쓰지 않게
    if DAILY_TASK_LIMIT > 0 and usage_today() >= DAILY_TASK_LIMIT:
        return JSONResponse(
            {"error": "limit", "message": "오늘 게스트 체험 사용량이 다 찼어요. 내일 다시 열게요."},
            status_code=429)
    usage_bump()
    t = threading.Thread(target=_run_guest, args=(token, goal), daemon=True)
    t.start()
    return {"ok": True}


@app.post("/g/{token}/ask")
async def guest_ask(token: str, request: Request):
    """AI 에이전트가 쓰는 동기 API.

    {"goal": "..."} 를 주면 작업이 끝날 때까지 기다렸다가
    {"ok": true, "answer": "..."} 를 돌려준다. 채팅 UI 가 필요 없다.
    """
    v = get_valid(token)
    if not v:
        return JSONResponse({"ok": False, "error": "expired",
                             "message": "링크가 만료됐어요."}, status_code=403)
    try:
        body = await request.json()
    except Exception:
        body = {}
    goal = (body.get("goal") or body.get("q") or body.get("message") or "").strip()
    if not goal:
        return JSONResponse({"ok": False, "error": "empty",
                             "message": "goal 이 비어 있어요."}, status_code=400)
    if len(goal) > 2000:
        goal = goal[:2000]
    if v["expires"] <= time.time():
        return JSONResponse({"ok": False, "error": "expired"}, status_code=403)
    if DAILY_TASK_LIMIT > 0 and usage_today() >= DAILY_TASK_LIMIT:
        return JSONResponse({"ok": False, "error": "limit",
                             "message": "오늘 체험 사용량이 다 찼어요."}, status_code=429)
    usage_bump()
    # 스레드로 돌리되 결과를 기다린다. FastAPI 의 async 를 막지 않도록
    # 스레드 + threading.Event 로 기다린다.
    box = {}
    done = threading.Event()

    def work():
        try:
            box["answer"] = _run_guest(token, goal)
        except Exception as e:
            box["error"] = f"{type(e).__name__}"
        finally:
            done.set()

    threading.Thread(target=work, daemon=True).start()
    # 최대 150초 기다린다(게스트 한 작업 상한과 맞춤)
    ok = await run_in_threadpool(done.wait, 150)
    if not ok:
        return JSONResponse({"ok": False, "error": "timeout",
                             "message": "작업이 아직 돌고 있어요. history 로 확인하세요.",
                             "token": token}, status_code=202)
    if box.get("error"):
        return JSONResponse({"ok": False, "error": box["error"]}, status_code=500)
    return {"ok": True, "answer": box.get("answer", "")}


@app.get("/g/{token}/api")
def guest_api_doc(token: str, request: Request):
    """이 링크를 AI 에이전트에 붙일 때 읽는 사용 설명(JSON)."""
    v = get_valid(token)
    if not v:
        return JSONResponse({"ok": False, "error": "expired"}, status_code=403)
    base = request_base(request)
    return {
        "ok": True,
        "name": "맥클 게스트 에이전트",
        "how_to_use": "POST 로 goal 을 보내면 작업을 끝내고 answer 를 돌려준다.",
        "endpoint": f"{base}/g/{token}/ask",
        "method": "POST",
        "content_type": "application/json",
        "body": {"goal": "해 달라는 일 한 줄 (한국어, 최대 2000자)"},
        "response": {"ok": True, "answer": "결과 글"},
        "history": f"{base}/g/{token}/history",
        "expires_at": int(v["expires"]),
        "remaining_seconds": max(0, int(v["expires"] - time.time())),
        "limits": {
            "daily_tasks": DAILY_TASK_LIMIT,
            "used_today": usage_today(),
            "one_task_at_a_time": True,
            "max_wait_seconds": 150,
        },
        "abilities": [
            "웹페이지 열기·읽기·누르기·입력·스크롤",
            "저장된 로그인 사용(게스트 전용 키체인)",
            "기억 저장·예약·목표 만들기(게스트 전용 공간)",
            "맥 앱 조작",
        ],
        "cannot": [
            "주인(원래 사용자)의 대화·기억·로그인에 접근",
            "결제·구매 확정",
            "보안 입력창 띄우기(로그인 화면은 멈추고 안내만 함)",
        ],
    }


@app.get("/g/{token}/history")
def guest_history(token: str):
    v = get_valid(token)
    if not v:
        return JSONResponse({"error": "expired"}, status_code=403)
    return {"items": _history(token),
            "expires": int(v["expires"]),
            "remaining": max(0, int(v["expires"] - time.time()))}


@app.get("/health")
def health():
    return {"ok": True, "home": str(GUEST_HOME),
            "cdp": agent.CDP, "restricted": True,
            "usageToday": usage_today(), "dailyLimit": DAILY_TASK_LIMIT}


def _expired_html():
    return """<!doctype html><html lang="ko"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>체험 시간이 끝났어요</title>
<style>body{margin:0;min-height:100vh;display:flex;align-items:center;
justify-content:center;background:#0f1115;color:#e7e9ee;
font-family:-apple-system,BlinkMacSystemFont,'Apple SD Gothic Neo',sans-serif;padding:24px}
.box{max-width:360px;text-align:center}.ic{font-size:44px;margin-bottom:14px}
h1{font-size:19px;margin:0 0 10px}p{color:#9aa1ad;font-size:14.5px;line-height:1.6;margin:0}</style>
<div class="box"><div class="ic">⌛</div><h1>체험 시간이 끝났어요</h1>
<p>이 링크는 만료되었습니다. 새 링크를 받으시면 다시 체험해 보실 수 있어요.</p></div>
</html>"""


if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("MACCLE_PORT", "8766"))
    uvicorn.run(app, host="127.0.0.1", port=port)
