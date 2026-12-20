#!/usr/bin/env python3
"""맥미니 에이전트 — 채팅 UI (서버 저장, 새로고침해도 유지)."""
import asyncio
import json
import subprocess
import threading
import os
import time
from pathlib import Path

import hashlib
from fastapi import FastAPI, File, Form, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import (FileResponse, HTMLResponse, JSONResponse,
                                 RedirectResponse, StreamingResponse)

import config
import ideas
import inbox
import miniapps
import secure_store
import services
import store

# 인스턴스마다 데이터 자리가 다르다(게스트·데모는 AGENT_HOME 을 따로 받는다).
import paths as _paths
AGENT = _paths.HOME
# 맥클 코드 루트(~/maccle). 업데이트 스크립트가 여기 있다.
ROOT = Path(os.environ.get("MACCLE_ROOT") or (Path.home() / "maccle"))
QUEUE = AGENT / "queue"
OUT = AGENT / "out"
HANDOFF = AGENT / "handoff"
SECRETS = AGENT / "secrets"
SCHED = AGENT / "schedules"
WAITING = AGENT / "waiting"
STATE = AGENT / "state"
RUNNING = STATE / "running.json"
CANCEL = STATE / "cancel.json"
SKILLS = AGENT / "skills"
DEFAULT_MODEL = os.environ.get("AGENT_MODEL", "gemini-3.8-flash")
OLLAMA = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
ENGINE = STATE / "engine.json"

for d in (QUEUE, OUT, HANDOFF, SECRETS, SCHED, SKILLS, WAITING):
    d.mkdir(parents=True, exist_ok=True)

app = FastAPI()


def _allowed_ip(ip: str) -> bool:
    """테일넷(100.64/10), 사설망, 로컬만 허용한다."""
    if not ip:
        return False
    if ip in ("127.0.0.1", "::1"):
        return True
    try:
        parts = [int(x) for x in ip.split(".")]
    except Exception:
        return ip.startswith("::ffff:127.") or ip.startswith("fe80") or ip.startswith("fd")
    if len(parts) != 4:
        return False
    a, b = parts[0], parts[1]
    if a == 100 and 64 <= b <= 127:
        return True
    if a == 10:
        return True
    if a == 192 and b == 168:
        return True
    if a == 172 and 16 <= b <= 31:
        return True
    return False


CODE_FILE = AGENT / "access_code.txt"
OPEN_LAN = AGENT / "allow_lan_open"


def _is_private_net(ip: str) -> bool:
    """같은 집·사무실 와이파이(사설망)인지. 테일넷은 따로 본다."""
    try:
        parts = [int(x) for x in ip.split(".")]
    except Exception:
        return False
    if len(parts) != 4:
        return False
    a, b = parts[0], parts[1]
    return a == 10 or (a == 192 and b == 168) or (a == 172 and 16 <= b <= 31)


def _is_tailnet(ip: str) -> bool:
    try:
        parts = [int(x) for x in ip.split(".")]
    except Exception:
        return False
    return len(parts) == 4 and parts[0] == 100 and 64 <= parts[1] <= 127


def _lan_ip() -> str:
    """같은 와이파이에서 이 맥을 부를 때 쓸 주소(있으면)."""
    import socket
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return ""


def _access_code() -> str:
    """같은 와이파이에서 들어올 때 한 번 넣는 코드. 처음 한 번만 만들고 계속 쓴다."""
    try:
        c = CODE_FILE.read_text().strip()
        if c:
            return c
    except Exception:
        pass
    import secrets as _s
    c = "".join(_s.choice("23456789abcdefghjkmnpqrstuvwxyz") for _ in range(8))
    CODE_FILE.write_text(c + "\n")
    try:
        CODE_FILE.chmod(0o600)
    except Exception:
        pass
    return c


CODE_PAGE = """<!doctype html><meta charset="utf-8">
<meta name=viewport content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name=theme-color content="#f4f2ee">
<title>맥클</title>
<style>
 *{box-sizing:border-box}
 body{margin:0;min-height:100dvh;display:flex;align-items:center;justify-content:center;
  background:#f4f2ee;color:#16150f;
  font-family:-apple-system,BlinkMacSystemFont,'Apple SD Gothic Neo','Pretendard',system-ui,sans-serif;
  -webkit-font-smoothing:antialiased;padding:24px}
 .box{width:100%;max-width:360px}
 .mark{width:44px;height:44px;border-radius:15px;background:#16150f;display:grid;place-items:center;
  margin-bottom:20px}
 .mark svg{width:26px;height:26px}
 h1{font-size:21px;margin:0 0 8px;letter-spacing:-.02em}
 p{font-size:14px;color:#77736a;margin:0 0 22px;line-height:1.6}
 input{width:100%;padding:16px 18px;font-size:19px;letter-spacing:.18em;text-align:center;
  border:1px solid #e4e0d8;border-radius:16px;background:#fff;outline:none;
  font-family:ui-monospace,SFMono-Regular,monospace;transition:border-color .15s,box-shadow .15s}
 input:focus{border-color:#16150f;box-shadow:0 0 0 4px rgba(22,21,15,.06)}
 input::placeholder{letter-spacing:normal;font-family:inherit;font-size:15.5px;color:#a9a49a}
 button{margin-top:12px;width:100%;padding:16px;border:0;border-radius:16px;background:#16150f;
  color:#fff;font-size:16px;font-weight:600;cursor:pointer}
 button:active{transform:scale(.985)}
 .err{color:#b3392b;font-size:13.5px;margin-top:12px;min-height:20px;text-align:center}
 .hint{margin-top:26px;font-size:12.8px;color:#9a958b;line-height:1.7;text-align:center}
 .hint b{color:#77736a;font-weight:600}
</style>
<div class=box>
  <div class=mark>
    <svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="3.4" fill="#f4f2ee"/>
      <circle cx="12" cy="12" r="7.2" fill="none" stroke="#f4f2ee" stroke-width="1.6" opacity=".55"/></svg>
  </div>
  <h1>맥클</h1>
  <p>같은 와이파이로 들어왔어요.<br>한 번만 코드를 넣으면 이 기기에서는 다시 묻지 않습니다.</p>
  <form method=post action="/unlock">
    <input name=code autocomplete=off autocapitalize=off autocorrect=off spellcheck=false
      inputmode=latin placeholder="코드 8자리" autofocus>
    <button type=submit>들어가기</button>
  </form>
  <div class=err>__ERR__</div>
  <div class=hint>
    코드는 맥클 앱 <b>설정 → 접속 보안</b>에 있어요.<br>
    방금 맥에 알림이 떴다면 그 코드를 넣어도 됩니다.
  </div>
</div>"""


async def _iter_bytes(b):
    """모아 둔 본문 바이트를 스트리밍 응답으로 되돌려 준다."""
    yield b


@app.middleware("http")
async def guard(request, call_next):
    ip = request.client.host if request.client else ""
    if not _allowed_ip(ip):
        return JSONResponse({"error": "허용되지 않은 접속"}, status_code=403)
    # 같은 와이파이(사설망)에서 온 접속은 코드를 한 번 확인한다.
    # 테일넷·로컬은 그대로 통과(폰에서 늘 쓰는 길).
    if (_is_private_net(ip) and not _is_tailnet(ip)
            and not OPEN_LAN.exists()):
        cookie = request.cookies.get("mk")
        path = request.url.path
        if path.startswith("/unlock"):
            pass
        elif cookie and cookie == _access_code():
            pass
        elif path.startswith(("/icon-", "/manifest.webmanifest")):
            pass
        else:
            _ping_owner_once()
            return HTMLResponse(CODE_PAGE.replace("__ERR__", ""), status_code=401)
    resp = await call_next(request)
    # ★BaseHTTPMiddleware 가 돌려주는 응답에는 .body 가 없다(_StreamingResponse).
    #   예전 코드가 resp.body 를 읽어 gzip·ETag 를 걸려 했는데 늘 None 이라
    # 아무것도 안 걸렸다(실측: 295KB 그대로).
    #   스트리밍(SSE)이 아닐 때만 본문을 모아 압축·ETag 를 건다.
    _ct = (resp.headers.get("content-type") or "").lower()
    _stream = "event-stream" in _ct
    _body = b""
    if not _stream and getattr(resp, "status_code", 200) == 200:
        try:
            _body = b"".join([c async for c in resp.body_iterator])
        except Exception:
            _body = b""

    if _body:
        # 앱 껍데기(/)는 ETag 로 '안 바뀌었으면 304'만 받게 한다.
        # 화면 내용은 /api/history 로 따로 받으므로 껍데기 캐시는 안전하다.
        if request.url.path == "/" and request.method == "GET":
            etag = '"' + hashlib.sha1(_body).hexdigest()[:16] + '"'
            if request.headers.get("if-none-match") == etag:
                return Response(status_code=304, headers={"ETag": etag,
                                                          "Cache-Control": "no-cache"})
            resp.headers["ETag"] = etag
            resp.headers["Cache-Control"] = "no-cache"
        else:
            resp.headers["Cache-Control"] = "no-store"
        # 폰에서 295KB 껍데기를 그대로 받으면 느리다. gzip 이면 60KB 안팎.
        _ae = (request.headers.get("accept-encoding") or "").lower()
        if ("gzip" in _ae and len(_body) >= 1024
                and not resp.headers.get("content-encoding")):
            try:
                import gzip as _gzip
                _body = _gzip.compress(_body, 6)
                resp.headers["content-encoding"] = "gzip"
                resp.headers["vary"] = "Accept-Encoding"
            except Exception:
                pass
        resp.headers["content-length"] = str(len(_body))
        resp.body_iterator = _iter_bytes(_body)
    elif _stream:
        resp.headers["Cache-Control"] = "no-store"
    else:
        resp.headers["Cache-Control"] = "no-store"

    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


PING_FILE = AGENT / "state" / "code_ping.txt"


def _ping_owner_once():
    """같은 와이파이에서 코드를 몰라 막혔을 때, 맥 앞에 있는 사람이 알 수 있게 알린다.
    5분에 한 번만. 막다른 길이 되지 않게 하는 장치다."""
    try:
        now = time.time()
        if PING_FILE.exists() and now - float(PING_FILE.read_text().strip() or 0) < 300:
            return
        PING_FILE.parent.mkdir(parents=True, exist_ok=True)
        PING_FILE.write_text(str(now))
        import subprocess
        code = _access_code()
        subprocess.run(
            ["osascript", "-e",
             f'display notification "코드 {code} — 폰에 넣으면 이 기기에서는 다시 묻지 않아요" '
             f'with title "맥클: 같은 와이파이에서 접속 시도"'],
            capture_output=True, timeout=8)
    except Exception:
        pass


@app.post("/unlock")
async def unlock(request: Request):
    form = await request.form()
    code = (form.get("code") or "").strip().lower()
    if code != _access_code():
        return HTMLResponse(CODE_PAGE.replace("__ERR__", "코드가 맞지 않아요."),
                            status_code=401)
    resp = RedirectResponse("/", status_code=303)
    resp.set_cookie("mk", code, max_age=60 * 60 * 24 * 365, httponly=True,
                    samesite="lax")
    return resp


@app.get("/api/security")
def api_security(request: Request):
    ip = request.client.host if request.client else ""
    trusted = ip in ("127.0.0.1", "::1") or _is_tailnet(ip)
    return {"code": _access_code() if trusted else None,
            "trusted": trusted,
            "openLan": OPEN_LAN.exists(),
            "lanIp": _lan_ip()}


@app.post("/api/security/openlan")
def api_security_openlan(request: Request, on: str = Form(default="0")):
    ip = request.client.host if request.client else ""
    if ip not in ("127.0.0.1", "::1") and not _is_tailnet(ip):
        return JSONResponse({"ok": False, "reason": "테일넷·로컬에서만 바꿀 수 있어요"},
                            status_code=403)
    if on == "1":
        OPEN_LAN.write_text("1\n")
    else:
        try:
            OPEN_LAN.unlink()
        except Exception:
            pass
    return {"ok": True, "openLan": OPEN_LAN.exists()}


@app.get("/access-code")
def access_code_show(request: Request):
    """이 맥 앞에서(로컬) 볼 때만 코드를 보여 준다. 폰에 옮겨 넣기 쉽게."""
    ip = request.client.host if request.client else ""
    if ip not in ("127.0.0.1", "::1") and not _is_tailnet(ip):
        return JSONResponse({"error": "로컬에서만 볼 수 있어요"}, status_code=403)
    return {"code": _access_code()}


def resume_waiting(kinds=("cred", "handoff"), service=None):
    """대기 중인 작업을 큐로 되돌려 이어서 실행하게 한다."""
    moved = []
    for f in sorted(WAITING.glob("*.json")):
        try:
            d = json.loads(f.read_text())
        except Exception:
            continue
        if d.get("kind") not in kinds:
            continue
        if service and d.get("kind") == "cred" and d.get("service") != service:
            continue
        d["resume"] = True
        (QUEUE / f"{d['id']}.json").write_text(json.dumps(d, ensure_ascii=False))
        f.unlink()
        moved.append(d["id"])
    return moved


def has_key():
    p = SECRETS / "gemini.key"
    return p.exists() and p.read_text().strip() != ""


def pending_handoff():
    """사람 차례 요청을 읽는다. 값은 화면이 그대로 그리므로 여기서 한 번 다듬는다.

    - 보기는 문자열만, 빈 값 제거, 최대 4개
    - recommend 는 1~len(options) 안의 정수만 (아니면 0)
    - 2분 넘게 답이 없는 요청은 버린다(대기 작업이 사라진 뒤 굳은 카드)
    """
    reqs = sorted(HANDOFF.glob("req-*.json"))
    if not reqs:
        return None
    now = time.time()
    # 기다리는 작업이 살아 있으면 오래된 카드도 그대로 둔다.
    # 사용자가 인증번호를 5분 뒤에 넣을 수도 있다.
    alive = (waiting_job() or {}).get("kind") == "handoff"
    if not alive:
        # 대기 중인 handoff 작업이 없으면 지난 요청은 이미 끝난 일이다.
        # (취소하거나 답을 넣은 뒤에도 이 카드가 120초 넘게 남아 있었다 —)
        for f in reqs:
            try:
                f.unlink()
            except Exception:
                pass
        return None
    fresh = []
    for f in reqs:
        try:
            if not alive and now - f.stat().st_mtime > 120:
                f.unlink()
                continue
        except Exception:
            continue
        fresh.append(f)
    if not fresh:
        return None
    try:
        d = json.loads(fresh[-1].read_text())
    except Exception:
        return None
    opts = []
    for o in (d.get("options") or []):
        if not isinstance(o, str):
            continue
        t = o.strip()
        if t:
            opts.append(t)
    opts = opts[:4]
    rec = d.get("recommend")
    try:
        rec = int(rec)
    except Exception:
        rec = 0
    if opts:
        d["options"] = opts
        d["recommend"] = rec if 1 <= rec <= len(opts) else 0
    else:
        d.pop("options", None)
        d.pop("recommend", None)
    d["kind"] = d.get("kind") if d.get("kind") in (
        "login", "identify", "captcha", "payment", "select", "form", "other") else "other"
    return d


def running_info():
    """실행 중 표시를 읽고, 프로세스가 실제로 살아 있는지 확인한다."""
    try:
        if not RUNNING.exists():
            return None
        d = json.loads(RUNNING.read_text())
        pid = d.get("pid")
        alive = False
        if pid:
            try:
                os.kill(pid, 0)
                alive = True
            except OSError:
                alive = False
        d["alive"] = alive
        return d
    except Exception:
        return None


def drop_stale_handoff():
    """새 지시가 들어오면 멈춰 있던 '사람 차례' 요청을 버린다.

    사용자가 다른 말을 새로 했으면 그 카드는 이미 지나간 일이다.
    (: 대화가 끝났는데 '제출 버튼을 눌러주세요' 카드가 남아 있었다)
    """
    dropped = []
    for f in sorted(WAITING.glob("*.json")):
        try:
            d = json.loads(f.read_text())
        except Exception:
            d = {}
        if (d.get("kind") or "") != "handoff":
            continue
        try:
            f.unlink()
            dropped.append(f.stem)
        except Exception:
            pass
    if dropped:
        for f in HANDOFF.glob("req-*.json"):
            try:
                f.unlink()
            except Exception:
                pass
        for name in ("done", "choice.txt"):
            try:
                (HANDOFF / name).unlink()
            except Exception:
                pass
    return dropped


def active_job():
    r = running_info()
    if r and r.get("alive") and r.get("job"):
        return r["job"]
    q = sorted(QUEUE.glob("*.json"))
    if q:
        return q[0].stem
    w = sorted(WAITING.glob("*.json"))
    return w[0].stem if w else None


def waiting_job():
    w = sorted(WAITING.glob("*.json"))
    if not w:
        return None
    try:
        return json.loads(w[0].read_text())
    except Exception:
        return None


def job_events(job_id):
    f = OUT / f"events-{job_id}.jsonl"
    if not f.exists():
        return []
    out = []
    for ln in f.read_text().splitlines():
        try:
            out.append(json.loads(ln))
        except Exception:
            pass
    return out


CSS = ""  # 스타일은 PAGE 안에 포함

PAGE = r"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#f5f3ef">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="default">
<meta name="apple-mobile-web-app-title" content="맥클">
<meta name="mobile-web-app-capable" content="yes">
<link rel="manifest" href="/manifest.webmanifest">
<link rel="apple-touch-icon" sizes="180x180" href="/icon-180.png?v=2">
<title>맥클</title>
<style>
:root{
  --rail:56px;
  --bg:#f5f3ef; --surface:#fff; --surface-2:#faf8f5;
  --line:#e6e2db; --line-soft:#efebe5;
  --ink:#171614; --ink-2:#5b5650; --ink-3:#665f57;
  --accent:#171614; --accent-ink:#fff;
  /* 강조 — 채도를 낮춘다. 답변에 색이 많으면 어디가 중요한지 안 보인다
 (지적). 굵은 글씨에만 옅게 입힌다. */
  --hi:#3f5b78; --hi-bg:rgba(63,91,120,.075);
  --link:#41648c;
  --ok:#2c7a58; --ok-bg:#e8f4ee;
  --warn:#a9641b; --warn-bg:#fdf2e2;
  --danger:#bf3b2e; --danger-bg:#fdeceb;
  --r-lg:20px; --r-md:16px; --r-sm:12px;
  --shadow:0 1px 2px rgba(23,22,20,.05),0 10px 28px -14px rgba(23,22,20,.16);
  --shadow-sm:0 1px 2px rgba(23,22,20,.05);
  --shadow-md:0 2px 6px rgba(23,22,20,.06),0 8px 24px -12px rgba(23,22,20,.18);
  --panel:#fff;
  --tab-h:60px;
}
@media (prefers-color-scheme:dark){
  :root:not([data-theme="light"]){
    --bg:#121110; --surface:#1c1b19; --surface-2:#232120;
    --line:#302d2a; --line-soft:#282523;
    --ink:#f2efea; --ink-2:#b3ada4; --ink-3:#948c82;
    --accent:#f2efea; --accent-ink:#171614;
    --ok:#6ec59b; --ok-bg:#1b2a23;
    --warn:#e0a45e; --warn-bg:#2a2318;
    --danger:#e8877a; --danger-bg:#2a1c1a;
    --shadow:0 1px 2px rgba(0,0,0,.3),0 10px 28px -14px rgba(0,0,0,.6);
    --shadow-sm:0 1px 2px rgba(0,0,0,.3);
    --shadow-md:0 2px 6px rgba(0,0,0,.35),0 10px 26px -12px rgba(0,0,0,.7);
    --panel:#232120;
  }
}
html[data-theme="dark"]{
  --bg:#121110; --surface:#1c1b19; --surface-2:#232120;
  --line:#302d2a; --line-soft:#282523;
  --ink:#f2efea; --ink-2:#b3ada4; --ink-3:#948c82;
  --accent:#f2efea; --accent-ink:#171614;
  --ok:#6ec59b; --ok-bg:#1b2a23;
  --warn:#e0a45e; --warn-bg:#2a2318;
  --danger:#e8877a; --danger-bg:#2a1c1a;
  --shadow:0 1px 2px rgba(0,0,0,.3),0 10px 28px -14px rgba(0,0,0,.6);
  --shadow-sm:0 1px 2px rgba(0,0,0,.3);
  --shadow-md:0 2px 6px rgba(0,0,0,.35),0 10px 26px -12px rgba(0,0,0,.7);
  --panel:#232120;
  color-scheme:dark;
}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
/* iOS 는 입력창에 포커스가 가면 '문서(html)'를 스크롤해서 입력창을 보여 준다.
 body 만 overflow:hidden 이면 html 이 남아 있어 화면 전체가 위로 밀리고
 입력창이 창 밖으로 나간다(신고). html 도 잠근다. */
html,body{margin:0;height:100%;overflow:hidden;overscroll-behavior:none}
body{
  font-family:-apple-system,BlinkMacSystemFont,'Apple SD Gothic Neo','Pretendard',system-ui,sans-serif;
  background:var(--bg); color:var(--ink);
  display:flex; flex-direction:column; height:100dvh; height:var(--vh,100dvh); overflow:hidden;
  font-size:16px; line-height:1.5;
  -webkit-font-smoothing:antialiased;
  font-feature-settings:"kern" 1;
}
button,input,textarea{font-family:inherit;font-size:inherit;color:inherit}

/* ---------- header ---------- */
header{
  flex:0 0 auto; display:flex; align-items:center; gap:8px;
  /* 화면을 꽉 쓴다. 위는 상태 표시줄 바로 아래까지만 띄운다. */
  padding:calc(2px + var(--sat-top, 0px)) 14px 6px;
  /* 불투명 배경: 위쪽 안전영역까지 같은 색으로 덮어 '빈 띠'처럼 보이지 않게 한다 */
  background:var(--bg);
  border-bottom:1px solid var(--line-soft);
  z-index:20;
}
.brand{display:flex;align-items:center;gap:8px;font-weight:700;font-size:16.5px;letter-spacing:-.01em;flex:0 0 auto;white-space:nowrap}
.brand .mark{
  width:22px;height:22px;border-radius:8px;background:var(--ink);
  display:grid;place-items:center;flex:0 0 auto;
}
.brand .mark svg{width:15px;height:15px;display:block}
.hstat{
  margin-left:auto;
  font-size:12.5px;font-weight:600;color:var(--ink-3);
  padding:5px 10px;border-radius:99px;background:var(--surface-2);border:1px solid var(--line-soft);
  display:flex;align-items:center;gap:6px;white-space:nowrap;
  flex:0 1 auto;min-width:0;overflow:hidden;
}
/* 상태 글자가 먼저 줄고(말줄임), 모델명은 끝까지 보인다 */
.hstat #hstat-t{flex:0 1 auto;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
/* 좁은 화면에서는 상태 글자를 줄이고 점만 남긴다(오른쪽 위를 비운다) */
@media (max-width:430px){
  .hstat{padding:5px 8px}
  .hstat #hstat-t{max-width:64px}
}
.hstat .p{width:6px;height:6px;border-radius:50%;background:var(--ink-3)}
.hstat.run{color:var(--ok);background:var(--ok-bg);border-color:transparent}
.hstat.run .p{background:var(--ok);animation:blink 1.1s infinite}
.hstat.wait{color:var(--warn);background:var(--warn-bg);border-color:transparent}
.hstat.wait .p{background:var(--warn)}
@keyframes blink{0%,100%{opacity:.25}50%{opacity:1}}

/* ---------- chat ---------- */
#chatview{flex:1 1 auto;display:flex;flex-direction:column;overflow:hidden;min-height:0}
#log{
  flex:1 1 auto;overflow-y:auto;padding:18px 16px 8px;
  /* 메시지가 적으면 바닥(최신)에 붙는다. 넘치면 정상 스크롤된다.
 justify-content:flex-end 를 쓰면 넘친 위쪽이 잘려 스크롤로도 닿지 않는다
 (실측: 행 높이 합 8000px, scrollHeight 582px).
 첫 자식의 margin-top:auto 가 여유가 있을 때만 바닥으로 민다. */
  display:flex;flex-direction:column;
  overscroll-behavior:contain;scroll-behavior:smooth;
  -webkit-overflow-scrolling:touch;scrollbar-width:thin;
  scrollbar-color:rgba(0,0,0,.16) transparent;
}
#log > :first-child{margin-top:auto}
#log::-webkit-scrollbar{width:6px}
#log::-webkit-scrollbar-thumb{background:rgba(0,0,0,.16);border-radius:99px}
#log::-webkit-scrollbar-track{background:transparent}
.page{scrollbar-width:thin;scrollbar-color:rgba(0,0,0,.16) transparent}
.page::-webkit-scrollbar{width:6px}
.page::-webkit-scrollbar-thumb{background:rgba(0,0,0,.16);border-radius:99px}
.row{display:flex;margin-bottom:12px;animation:in .26s ease-out}
@keyframes in{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}
.row.me{justify-content:flex-end}
.bub{
  /* 말풍선 폭을 넓히고 글자를 키웠다.
     좁은 말풍선은 긴 글에서 줄바꿈이 잦아 읽기 피로가 크다. */
  max-width:min(92%,760px);min-width:0;padding:13px 17px;border-radius:18px;
  font-size:16.5px;line-height:1.72;letter-spacing:-.012em;
  white-space:pre-wrap;overflow-wrap:break-word;word-break:normal;
  box-shadow:var(--shadow-sm);
}
.me .bub{background:var(--accent);color:var(--accent-ink);border-bottom-right-radius:6px}
.ai .bub{background:var(--surface);border:1px solid var(--line-soft);border-bottom-left-radius:6px}
/* 굵은 글씨 = 사용자가 '중요하다'고 표시한 것. 색을 진하게 쓰지 않고
   저채도 잉크색 + 아주 옅은 바탕으로만 집어 준다. */
.ai .bub b{
  font-weight:700;color:var(--hi);
  background:var(--hi-bg);border-radius:5px;
  padding:0 3px;margin:0 -1px;
  box-decoration-break:clone;-webkit-box-decoration-break:clone;
}
.bub .mdl{margin:9px 0;padding-left:20px}
/* 문단 사이를 띄운다. 빽빽하면 눈이 어디를 읽는지 놓친다. */
.bub p{margin:0 0 10px}
.bub p:last-child{margin-bottom:0}
.bub blockquote{
  margin:9px 0;padding:8px 12px;border-left:3px solid var(--line);
  background:var(--surface-2);border-radius:0 8px 8px 0;
  color:var(--ink-2);font-size:14px;
}
.bub .mdl li{margin:6px 0;padding-left:2px}
.bub .mdl li::marker{color:var(--ink-3)}
.sys .bub{
  background:transparent;color:var(--ink-3);font-size:13px;
  box-shadow:none;padding:2px 6px;text-align:center;max-width:100%;
}
.bub.err{border-color:color-mix(in srgb,var(--danger) 32%,transparent);background:var(--danger-bg)}
.bub.next{
  background:var(--surface-2);border:1px solid var(--line);
  border-left:3px solid var(--ink);border-radius:var(--r-sm);
}
.bub.next .nx-t{
  font-size:11.5px;font-weight:700;letter-spacing:.03em;
  color:var(--ink-3);margin-bottom:6px;text-transform:uppercase;
}
.bub.next .nx-go{
  display:block;margin-top:10px;padding:8px 13px;border-radius:10px;
  border:1px solid var(--line);background:var(--surface);color:var(--ink);
  font-size:13px;font-weight:600;cursor:pointer;
}
.bub.next .nx-go:active{transform:scale(.97)}

/* steps */
.steps{
  max-width:90%;background:var(--surface);border:1px solid var(--line-soft);
  border-radius:var(--r-md);padding:12px 14px;font-size:13.5px;color:var(--ink-2);
  box-shadow:var(--shadow-sm);
}
/* 단계가 20개씩 쌓여도 카드가 화면을 다 먹지 않게 한다 */
.steps details > div{
  max-height:190px;overflow-y:auto;overscroll-behavior:contain;
  scrollbar-width:thin;scrollbar-color:rgba(0,0,0,.16) transparent;
  -webkit-mask-image:linear-gradient(#000 calc(100% - 14px),transparent);
  mask-image:linear-gradient(#000 calc(100% - 14px),transparent);
}
.steps details > div::-webkit-scrollbar{width:5px}
.steps details > div::-webkit-scrollbar-thumb{background:rgba(0,0,0,.16);border-radius:99px}
.steps img.shot{max-height:150px;object-fit:cover;object-position:top;margin-top:10px}
/* ---------- 맨 아래로 ----------
   위로 올려 읽는 중에만 보인다. 누르면 맨 아래(최신)로 간다. */
#jumpbottom{
  position:fixed;right:84px;bottom:96px;pointer-events:auto;
  width:38px;height:38px;border-radius:99px;display:flex;
  align-items:center;justify-content:center;z-index:40;
  background:var(--surface);color:var(--ink-2);
  border:1px solid var(--line);box-shadow:var(--shadow-md);
  transition:opacity .15s,transform .15s;
}
#jumpbottom svg{width:18px;height:18px}
#jumpbottom:active{transform:scale(.92)}
#jumpbottom[hidden]{display:none}
/* ---------- 작업 중 화면 미리보기(고정) ---------- */
/* 작업 중 상단에 떠 있는 진행 알약 — 대화를 다른 데로 넘겨도 계속 보인다 */
#fp{position:fixed;left:0;right:0;z-index:60;display:flex;justify-content:center;
  pointer-events:none;padding:0 12px}
#fp[hidden]{display:none}
#fp .fp-card{pointer-events:auto;width:100%;max-width:420px;background:var(--surface);
  border:1px solid var(--line);border-radius:16px;box-shadow:0 6px 22px rgba(0,0,0,.13);
  overflow:hidden}
#fp .fp-top{display:flex;align-items:center;gap:9px;padding:11px 14px;cursor:pointer}
#fp .fp-spin{width:14px;height:14px;flex:0 0 auto;border-radius:50%;
  border:2px solid rgba(0,0,0,.13);border-top-color:var(--ok,#1a9c5b);animation:fpspin .9s linear infinite}
@keyframes fpspin{to{transform:rotate(360deg)}}
#fp .fp-t{min-width:0;flex:1 1 auto}
#fp .fp-title{font-size:13.5px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#fp .fp-sub{font-size:11.5px;color:var(--ink-3);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:1px}
#fp .fp-chev{flex:0 0 auto;color:var(--ink-3);transition:transform .18s}
#fp.open .fp-chev{transform:rotate(180deg)}
#fp .fp-body{display:none;padding:0 14px 12px}
#fp.open .fp-body{display:block}
#fp .fp-steps{max-height:38vh;overflow:auto;margin-bottom:8px}
#fp .fp-st{font-size:12.5px;color:var(--ink-2);padding:4px 0 4px 14px;position:relative;line-height:1.45}
#fp .fp-st:before{content:'';position:absolute;left:3px;top:11px;width:5px;height:5px;
  border-radius:50%;background:#CFCFCF}
#fp .fp-st.run{color:var(--ink,#1A1A1A);font-weight:500}
#fp .fp-st.run:before{background:var(--ok,#1a9c5b)}
#fp .fp-hint{font-size:11.5px;color:var(--ink-3);padding:6px 0 9px;border-top:1px solid rgba(0,0,0,.06);
  display:flex;align-items:center;gap:6px}
#fp .fp-hint:before{content:'';width:5px;height:5px;border-radius:50%;background:var(--ink-3);flex:0 0 auto}
#fp .fp-acts{display:flex;gap:8px}
#fp .fp-acts .btn{flex:1 1 0}
#fp .fp-acts .btn.danger{color:#C0392B;border-color:rgba(192,57,43,.35)}
#fp .fp-acts .btn.danger.arm{background:#C0392B;color:#fff;border-color:#C0392B;font-weight:600}
.btn.stop.arm{background:#C0392B;color:#fff;border-color:#C0392B;font-weight:600}
#fp .fp-acts .btn{flex:1 1 auto;justify-content:center;font-size:13px;padding:9px 0}
#fp.done .fp-spin{border-color:var(--ok,#1a9c5b);border-top-color:transparent;animation:none}
#fp.done .fp-spin:after{content:'✓';display:block;font-size:11px;line-height:10px;
  color:var(--ok,#1a9c5b);text-align:center;font-weight:700}
#livepeek{flex:0 0 auto;padding:0 14px 6px;background:var(--bg)}
#livepeek-toggle{
  display:block;width:100%;padding:0;border:1px solid var(--line-soft);
  border-radius:var(--r-md);overflow:hidden;background:var(--surface-2);
  position:relative;cursor:zoom-in;
}
#livepeek-img{display:block;width:100%;max-height:120px;object-fit:cover;object-position:top}
#livepeek-label{
  position:absolute;left:8px;bottom:8px;font-size:11px;font-weight:600;
  color:#fff;background:rgba(0,0,0,.55);padding:3px 8px;border-radius:99px;
}
#livepeek.big #livepeek-img{max-height:60vh;object-fit:contain;cursor:zoom-out}
#livepeek.take #livepeek-toggle{border-color:var(--accent,#2B6CB0)}
#livepeek.take.big #livepeek-img{cursor:crosshair}
#peekbar{display:flex;gap:6px;margin-top:6px}
#peekbar .btn{flex:1 1 auto;justify-content:center;font-size:12px;padding:7px 0}
.steps summary{
  cursor:pointer;font-weight:600;color:var(--ink);outline:none;
  list-style:none;display:flex;align-items:center;gap:8px;
}
.steps summary::-webkit-details-marker{display:none}
.spin{
  width:13px;height:13px;border-radius:50%;flex:0 0 auto;
  border:2px solid var(--line);border-top-color:var(--ink);
  animation:spin .8s linear infinite;
}
@keyframes spin{to{transform:rotate(360deg)}}
.steps.done .spin{display:none}
.steps.done summary:before{
  content:'';width:13px;height:13px;border-radius:50%;background:var(--ok);
  background-image:url("data:image/svg+xml;charset=utf8,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='white' stroke-width='3.5' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpolyline points='20 6 9 17 4 12'/%3E%3C/svg%3E");
  background-size:9px;background-repeat:no-repeat;background-position:center;
}
.st{position:relative;padding-left:15px;margin-top:7px;line-height:1.5;font-size:13px}
.st:before{
  content:'';position:absolute;left:3px;top:8px;width:4px;height:4px;
  border-radius:50%;background:var(--line);
}
.st.run:before{background:var(--ink);animation:blink 1s infinite}
.st.done:before{background:var(--ok)}
.stepslog{margin:0 0 8px;font-size:13px}
/* 기억 탭 — 마크다운 원문 대신 읽기 좋은 목록으로 */
.memcard{padding:16px 16px 6px}
.memsec{margin-top:16px}
.memsec:first-child{margin-top:2px}
.memsec-h{display:flex;align-items:center;gap:7px;margin:0 0 4px}
.memsec-h:before{content:'';width:3px;height:11px;border-radius:2px;background:var(--ink);flex:0 0 auto;opacity:.75}
.memsec-h b{font-size:12.5px;font-weight:700;color:var(--ink-2);letter-spacing:.01em;flex:1}
.memsec-h{cursor:pointer;-webkit-tap-highlight-color:transparent}
.memchev{font-style:normal;font-size:11px;color:var(--ink-3);transition:transform .15s;flex:0 0 auto}
.memchev.closed{transform:rotate(-90deg)}
.memsec.folded{margin-bottom:2px}
.memsearch{margin:2px 0 10px}
.memsearch input{width:100%;box-sizing:border-box;padding:9px 12px;border:1px solid var(--line);border-radius:10px;
  background:var(--field,var(--bg));color:var(--ink);font-size:13.5px}
.memsearch input:focus{outline:none;border-color:var(--ink-3)}
.memsec-h span{font-size:11px;color:var(--ink-3);font-variant-numeric:tabular-nums}
.memrow{display:flex;gap:8px;align-items:flex-start;padding:9px 0 9px 10px;border-bottom:1px solid var(--line-soft)}
.memsec .memrow:last-child{border-bottom:0}
.memrow .mt{flex:1;min-width:0;font-size:14px;line-height:1.72;color:var(--ink);word-break:break-word;letter-spacing:-.003em}
.memrow .mt em{font-style:normal;font-weight:650;color:var(--ink)}
/* 긴 항목은 세 줄까지만 보이고 '더 보기'로 펼친다 */
.memrow .mtext.clamp{display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}
.memrow .more{display:block;margin-top:6px;background:none;border:0;padding:0;font:inherit;font-size:12.5px;font-weight:700;color:var(--ink-2);cursor:pointer}
.memrow .more:hover{text-decoration:underline}
.memrow .mx{flex:0 0 auto;display:flex;gap:1px;opacity:.35;transition:opacity .15s}
.memrow:hover .mx,.memrow.open .mx{opacity:1}
@media (hover:none){
  /* 터치 기기에는 hover 가 없으니 '고치기/지우기'가 늘 반쯤 투명했다.
 읽고 누르기 쉽게 진하게 둔다. */
  .memrow .mx{opacity:1}
  .memrow .mx button{font-size:12.5px;padding:5px 9px;color:var(--ink-2);
    background:var(--surface-2)}
}
.memrow .mx button{background:none;border:0;padding:2px 5px;font-size:11.5px;color:var(--ink-3);cursor:pointer;border-radius:5px;line-height:1.5}
.memrow .mx button:hover{background:var(--surface-2);color:var(--ink)}
.memrow .mx button.del:hover{color:var(--danger)}
.memrow input.mi{flex:1;font:inherit;font-size:14px;padding:8px 11px;border:1px solid var(--line);border-radius:9px;background:var(--surface)}
.memadd{display:flex;gap:8px;padding:14px 0 12px;border-top:1px solid var(--line-soft);margin-top:4px}
.memadd input{flex:1;font:inherit;font-size:14px;padding:11px 13px;border:1px solid var(--line);border-radius:11px;background:var(--surface)}
.memadd button{flex:0 0 auto;padding:0 16px;border:0;border-radius:11px;background:var(--ink);color:var(--bg);font:inherit;font-size:14px;font-weight:600;cursor:pointer}
.memempty{font-size:13.5px;color:var(--ink-3);padding:14px 0;line-height:1.7}
/* 성격과 말투 카드 */
.per-txt{font-size:14px;line-height:1.8;color:var(--ink);letter-spacing:-.003em}
.per-txt p{margin:0 0 10px}
.per-txt p:last-child{margin-bottom:0}
.per-txt em{font-style:normal;font-weight:650}
.per-h{font-size:12.5px;font-weight:700;color:var(--ink-2);margin:16px 0 6px;display:flex;align-items:center;gap:7px}
.per-h:first-child{margin-top:0}
.per-h:before{content:'';width:3px;height:11px;border-radius:2px;background:var(--ink);opacity:.75;flex:0 0 auto}
.per-ul{margin:0 0 10px;padding-left:2px;list-style:none}
.per-ul li{position:relative;padding-left:12px;margin-bottom:5px;line-height:1.75}
.per-ul li:before{content:'';position:absolute;left:1px;top:10px;width:4px;height:4px;border-radius:50%;background:var(--line)}
.per-edit{display:flex;margin-top:4px}
.per-hint{font-size:12.5px;color:var(--ink-3);margin-top:6px;line-height:1.6}
.stepslog summary{cursor:pointer;color:var(--ink-3);list-style:none}
.stepslog summary::-webkit-details-marker{display:none}
.stepslog .st{font-size:12.5px;color:var(--ink-3);padding:3px 0 3px 12px}
.steps summary{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.steps summary .stime{margin-left:auto;font-size:11px;color:var(--ink-3);font-weight:400}
.steps .jobtitle{font-size:12.5px;font-weight:700;color:var(--ink-2);
  padding:0 0 4px 2px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.row.hassteps .msgcol{display:flex;flex-direction:column;max-width:min(92%,760px);min-width:0}
.st.done:before{background:var(--ok)}
.shot{
  width:100%;border-radius:var(--r-md);border:1px solid var(--line-soft);
  display:block;box-shadow:var(--shadow-sm);background:var(--surface-2);
  max-height:260px;object-fit:cover;object-position:top;
}

/* ---------- composer ---------- */
#chatview{position:relative}
/* 키보드가 열려 iOS 가 시야(visualViewport)를 위로 스크롤하면,
   레이아웃 기준으로 앉은 body 는 그대로라 입력창이 화면 밖으로 밀린다.
   offsetTop 만큼 body 를 내려 시야에 다시 앉힌다. */
body.kbopen{transform:translate3d(0,var(--vvt,0px),0)}
#composer{
  position:relative;
  flex:0 0 auto;padding:8px 14px calc(10px + env(safe-area-inset-bottom));
  background:var(--bg);display:flex;flex-direction:column;gap:6px;
}
#composer .cbox{width:100%}
.cbox{
  flex:1;display:flex;align-items:flex-end;gap:8px;
  background:var(--surface);border:1px solid var(--line);
  border-radius:24px;padding:6px 6px 6px 16px;
  box-shadow:var(--shadow-sm);transition:border-color .15s;
}
.cbox:focus-within{border-color:var(--ink-3)}
textarea{
  flex:1;resize:none;border:0;background:transparent;
  padding:9px 0;font-size:16px;line-height:1.4;max-height:132px;
  outline:none;min-height:24px;
}
textarea::placeholder{color:var(--ink-3)}
#send{
  flex:0 0 auto;width:38px;height:38px;border-radius:50%;
  background:var(--accent);color:var(--accent-ink);border:0;
  display:grid;place-items:center;transition:opacity .15s,transform .12s;
}
#send:active{transform:scale(.94)}
#send:disabled{opacity:.28}
#attach{
  flex:0 0 auto;width:34px;height:38px;border:0;background:none;color:var(--ink-3);
  display:grid;place-items:center;padding:0;
}
#attach svg{width:20px;height:20px}
#attach:active{transform:scale(.94)}
#attachlist{
  display:flex;gap:6px;flex-wrap:wrap;padding:0 14px 8px;
  max-width:680px;margin:0 auto;width:100%;
}
.afile{
  display:flex;align-items:center;gap:6px;background:var(--surface);
  border:1px solid var(--line);border-radius:10px;padding:5px 8px;
  font-size:12px;color:var(--ink-2);max-width:100%;
}
.afile img{width:26px;height:26px;object-fit:cover;border-radius:6px}
.afile .nm{max-width:150px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.afile button{border:0;background:none;color:var(--ink-3);padding:0 2px;font-size:14px;line-height:1}

/* ---------- 오늘 맡겨 볼 일 ---------- */
.ideacats{
  display:flex;gap:7px;overflow-x:auto;padding:0 0 14px;margin:0 -16px 4px;
  padding-left:16px;padding-right:16px;scrollbar-width:none;
}
.ideacats::-webkit-scrollbar{display:none}
.ideacats button{
  flex:0 0 auto;border:1px solid var(--line);background:var(--surface);
  color:var(--ink-2);border-radius:999px;padding:7px 14px;font-size:13.5px;
  font-weight:600;letter-spacing:-.01em;transition:background .15s,color .15s;
}
.ideacats button.on{background:var(--ink);border-color:var(--ink);color:var(--bg)}
.idea{
  background:var(--surface);border:1px solid var(--line-soft);border-radius:var(--r-lg);
  padding:16px 16px 14px;margin-bottom:12px;box-shadow:var(--shadow-sm);
}
.idea-tag{
  display:inline-block;width:fit-content;max-width:100%;background:var(--surface-2);color:var(--ink-3);
  border-radius:999px;padding:3px 9px;font-size:11px;font-weight:700;
  letter-spacing:-.01em;margin:7px 0 0;white-space:nowrap;overflow:hidden;
  text-overflow:ellipsis;
}
.idea-t{font-size:16px;font-weight:700;letter-spacing:-.02em;line-height:1.35}
.idea-b{margin-top:7px;font-size:13.5px;line-height:1.62;color:var(--ink-2)}
.idea-row{display:flex;gap:8px;margin-top:13px;align-items:center}
/* 카드형: 위에 제목·갈래, 아래에 '시작' + 아이콘 두 개.
 예전엔 세로로 쌓여 "시작 / 압정 / 삭제"가 횡하게 늘어섰다(지적). */
.idea.li{display:block;padding:15px 15px 13px}
.idea.li .idea-head{display:flex;align-items:flex-start;gap:8px;flex-wrap:wrap}
.idea.li .idea-t{flex:1 1 auto;min-width:0;font-size:15.5px;line-height:1.4}
.idea.li .idea-b{margin-top:6px;font-size:13px;line-height:1.55}
.idea.li .idea-row{display:flex;gap:8px;margin-top:12px;align-items:center}
.idea.li .idea-row .idea-go{flex:1;margin-top:0;padding:10px 14px;font-size:14px}
.idea-icons{display:flex;gap:6px;flex:0 0 auto}
.idea-ic{
  width:38px;height:38px;border:1px solid var(--line);background:var(--surface);
  color:var(--ink-3);border-radius:var(--r-md);display:grid;place-items:center;
  padding:0;cursor:pointer;transition:color .15s,border-color .15s,background .15s;
}
.idea-ic svg{width:17px;height:17px}
.idea-ic.on{color:var(--accent,#c8892f);border-color:currentColor;background:var(--surface-2,#faf6ef)}
.idea-ic.danger:active{color:#d4544c;border-color:#d4544c}
.idea-ic:active{transform:scale(.96)}
.idea-flag{color:var(--accent,#c8892f);display:inline-flex;align-items:center}
.idea-flag svg{width:13px;height:13px}
.idea.li.pinned{border-color:color-mix(in srgb,var(--accent,#c8892f) 40%,var(--line-soft))}
.idea-del{
  flex:0 0 auto;width:42px;border:1px solid var(--line);background:var(--surface);
  color:var(--ink-3);border-radius:var(--r-md);display:grid;place-items:center;
}
.idea-del svg{width:17px;height:17px}
.idea-pin{
  flex:0 0 auto;width:42px;border:1px solid var(--line);background:var(--surface);
  color:var(--ink-3);border-radius:var(--r-md);display:grid;place-items:center;
}
.idea-pin svg{width:17px;height:17px}
.idea-pin.on{color:var(--accent,#c8892f);border-color:currentColor;background:var(--surface-2,#faf6ef)}
.idea-pin:active{transform:scale(.96)}
.idea-del:active{transform:scale(.96)}
.idea-refresh.busy svg{animation:spin 1s linear infinite}
.idea-refresh[disabled]{opacity:.7;cursor:default}
@keyframes spin{to{transform:rotate(360deg)}}
.idea-refresh{
  display:flex;align-items:center;gap:6px;border:0;background:none;color:var(--ink-3);
  font-size:13px;font-weight:600;padding:6px 0 14px;
}
.idea-refresh svg{width:15px;height:15px}
.loadmore{display:flex;justify-content:center;padding:10px 0 6px}
.lm-btn{border:1px solid var(--line);background:var(--surface);color:var(--ink-2);
  border-radius:999px;padding:7px 16px;font-size:13px;font-family:inherit;cursor:pointer}
.idea-more{display:block;width:100%;margin:2px 0 10px;border:1px solid var(--line);
  background:var(--surface);color:var(--ink-2);border-radius:12px;padding:10px;
  font-size:13px;font-family:inherit;cursor:pointer}
.idea-more:active{background:var(--surface-2,#f2f2f2)}
.idea-refresh.busy{opacity:.75;pointer-events:none}
.idea-refresh.busy svg{animation:spin 1.1s linear infinite}
@keyframes spin{to{transform:rotate(360deg)}}

/* ---------- 연결된 서비스 ---------- */
.svc-head{display:flex;align-items:baseline;gap:8px}
.svc-count{margin-left:auto;font-size:13px;color:var(--ink-3);font-weight:600}
.svc-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(84px,1fr));gap:10px;margin-top:14px}
.svc{
  display:flex;flex-direction:column;align-items:center;gap:6px;
  padding:10px 4px 8px;border-radius:14px;position:relative;
  border:0;background:none;font:inherit;color:inherit;cursor:pointer;
  transition:background .15s;
}
.svc:active{background:var(--surface-2)}
.svc-ico{
  width:46px;height:46px;border-radius:50%;display:grid;place-items:center;
  font-size:20px;background:var(--surface-2);border:1px solid var(--line-soft);
  position:relative;
}
.svc.ok .svc-ico{background:color-mix(in srgb,var(--ok) 14%,var(--surface-2));border-color:color-mix(in srgb,var(--ok) 30%,transparent)}
.svc.off .svc-ico{opacity:.45}
.svc.unknown .svc-ico{border-style:dashed}
.svc.unknown .svc-dot{background:transparent;border-color:var(--surface);box-shadow:inset 0 0 0 2px var(--ink-3)}
.svc-dot{
  position:absolute;right:-1px;bottom:-1px;width:14px;height:14px;border-radius:50%;
  border:2.5px solid var(--surface);background:var(--ink-3);
}
.svc.ok .svc-dot{background:var(--ok)}
.svc.off .svc-dot{background:var(--danger)}
.svc-name{font-size:11.5px;font-weight:600;text-align:center;line-height:1.25;
  letter-spacing:-.01em;color:var(--ink-2)}
.svc-state{font-size:11px;color:var(--ink-3);text-align:center}
.svc-fix{
  margin-top:10px;padding:10px 12px;border-radius:10px;background:var(--surface-2);
  font-size:12.5px;line-height:1.55;color:var(--ink-2);
}
.svc-fix b{color:var(--ink)}

#tabbar{
  flex:0 0 auto;display:flex;background:color-mix(in srgb,var(--bg) 92%,transparent);
  backdrop-filter:saturate(180%) blur(14px);
  border-top:1px solid var(--line-soft);
  padding-bottom:env(safe-area-inset-bottom);
  z-index:20;
}
#tabbar button{
  flex:1;min-width:0;border:0;background:none;padding:8px 0 7px;
  display:flex;flex-direction:column;align-items:center;gap:3px;
  color:var(--ink-3);font-size:11px;font-weight:600;letter-spacing:-.02em;
  transition:color .15s;position:relative;
}
.ico-wrap{position:relative;display:flex}
.badge{
  position:absolute;top:-5px;right:-9px;min-width:17px;height:17px;padding:0 5px;
  border-radius:99px;background:var(--danger);color:var(--danger-bg);font-size:10.5px;font-weight:700;
  display:flex;align-items:center;justify-content:center;line-height:1;
  border:2px solid var(--bg);box-sizing:content-box;
}
[hidden]{display:none!important}
#tabbar button svg{width:21px;height:21px;stroke:currentColor;fill:none;stroke-width:1.8;
  stroke-linecap:round;stroke-linejoin:round}
#tabbar button.on{color:var(--ink)}
#tabbar button.on:before{
  content:'';position:absolute;top:0;width:26px;height:2.5px;border-radius:0 0 3px 3px;
  background:var(--ink);
}

/* 예약 카드: 긴 지시문은 접어 두고 요약만 보인다 */
.sched-meta{font-size:13px;color:var(--ink-2);margin-top:5px}
.sched-meta2{font-size:11.5px;color:var(--ink-3);margin-top:2px}
.sched-more{margin:6px 0 2px}
.sched-more>summary{cursor:pointer;font-size:12.5px;font-weight:600;color:var(--ink-3);
  list-style:none;padding:6px 0}
.sched-more>summary::-webkit-details-marker{display:none}
.sched-more>summary:before{content:'▸ ';}
.sched-more[open]>summary:before{content:'▾ ';}
.sched-full{margin-top:6px;padding:10px 12px;background:var(--surface-2);border-radius:10px;
  font-size:12.5px;line-height:1.6;color:var(--ink-2);white-space:pre-wrap;
  word-break:break-word;max-height:260px;overflow-y:auto}
/* ---------- 공통 레이아웃 ----------
   예전엔 테마마다 헤더·레일·입력창 모양이 달라 메뉴 위치와 크기까지 바뀌었다.
   이제 하나의 뼈대를 쓰고 색만 테마 토큰으로 갈린다. */
html header{
  margin:calc(8px + var(--sat-top,0px)) 10px 4px;
  padding:9px 14px;border:1px solid var(--line-soft);border-bottom:1px solid var(--line-soft);
  border-radius:16px;
  background:color-mix(in srgb,var(--surface) 78%,transparent);
  backdrop-filter:saturate(180%) blur(18px);
  -webkit-backdrop-filter:saturate(180%) blur(18px);
  box-shadow:0 4px 18px -10px rgba(15,23,42,.28);
}
html .brand{font-weight:800;letter-spacing:-.03em}
html #composer{
  padding:8px 12px calc(12px + env(safe-area-inset-bottom));
  background:transparent;
}
html #cbox,
html .cbox{
  border-radius:20px;
  border:1px solid var(--line-soft);
  background:color-mix(in srgb,var(--surface) 82%,transparent);
  backdrop-filter:saturate(180%) blur(16px);
  -webkit-backdrop-filter:saturate(180%) blur(16px);
  box-shadow:0 6px 22px -12px rgba(15,23,42,.32);
}

/* PC: 슬림 레일(76px) — 아이콘만, 이름표는 작게 */
@media (min-width:900px){
  /*:root 로 써야 한다. html 선택자는:root(0,1,0)보다 우선순위가 낮아
 뒤에 오는:root{--rail:232px} 에 밀린다 → 레일만 232px로 부풀고
 그 안의 56px 버튼이 가운데 떠 '왼쪽 메뉴 폭이 크다'가 된다(신고). */
  :root{--rail:76px}
  html body{grid-template-columns:var(--rail) 1fr}
  html #tabbar{
    padding:16px 10px;gap:6px;align-items:center;
    background:color-mix(in srgb,var(--surface) 72%,transparent);
    backdrop-filter:saturate(180%) blur(16px);
    border-right:1px solid var(--line-soft);
  }
  html #tabbar button{
    width:56px;height:52px;padding:0;border-radius:16px;
    flex-direction:column;justify-content:center;gap:3px;font-size:11.5px;
  }
  html #tabbar:before{
    content:"맥클";font-size:11px;font-weight:800;letter-spacing:-.02em;
    padding:0 0 12px;color:var(--ink-3);
  }
  html #tabbar button.on{
    background:color-mix(in srgb,var(--accent) 34%,transparent);
    box-shadow:none;color:var(--ink);
  }
  html header{grid-column:2}
  html #log{max-width:min(1180px,100%);padding:20px 40px 10px}
  html #composer{max-width:min(1180px,100%);padding:8px 40px 22px}
  html .page{max-width:min(1180px,100%)}
  html .msgcol{max-width:86%}
  html #searchbar{left:var(--rail)}
  html #appview{left:var(--rail)}
}

/* 모바일: 하단 플로팅 캡슐 탭바 (본문 폭을 먹지 않는다)
   접힌 넓은 휴대폰 화면은 우측 레일을 그대로 쓴다. */
@media (max-width:500px), (max-width:600px) and (max-height:700px){
}
@media (max-width:500px), (max-width:600px) and (max-height:700px),
       (max-width:760px) and (max-height:780px){
  html #tabbar{
    position:static;left:auto;right:auto;width:100%;
    border:0;border-top:1px solid var(--line-soft);
    border-radius:0;
    padding:5px 4px calc(5px + env(safe-area-inset-bottom,0px));
    box-shadow:none;
    background:color-mix(in srgb,var(--surface) 92%,transparent);
    backdrop-filter:saturate(180%) blur(18px);
  }
  html #tabbar button{border-radius:12px}
  html #tabbar button.on{background:color-mix(in srgb,var(--accent) 34%,transparent)}
  html #tabbar button.on:before{background:var(--accent);top:0;left:50%;width:22px;height:2.5px;transform:translateX(-50%);border-radius:0 0 3px 3px}
  html header{margin:calc(4px + var(--sat-top,0px)) 8px 0}
  /* 탭바가 흐름 안에 있으므로 입력창은 바닥에 붙인다(빈 띠 없음) */
  html #composer{padding-bottom:calc(6px + env(safe-area-inset-bottom,0px))}
  html #jumpbottom{bottom:calc(84px + env(safe-area-inset-bottom))}
  html #toast{bottom:calc(84px + env(safe-area-inset-bottom))}
  html #log{padding-bottom:12px}
  html .page{padding-bottom:calc(16px + env(safe-area-inset-bottom))}
}

/* 다크에서 글래스가 너무 밝아지지 않게 */
@media (prefers-color-scheme:dark){
  html:not([data-theme="light"]) header,
  html:not([data-theme="light"]) #tabbar,
  html:not([data-theme="light"]) .cbox{
    box-shadow:0 8px 24px -12px rgba(0,0,0,.7);
  }
}
html[data-theme="dark"] header,
html[data-theme="dark"] #tabbar,
html[data-theme="dark"] .cbox{
  box-shadow:0 8px 24px -12px rgba(0,0,0,.7);
}


/* 보관함 세그먼트 */
.libseg{display:flex;gap:6px;margin:0 0 14px;padding:4px;border-radius:14px;
  background:var(--surface-2);width:fit-content}
.libseg button{border:0;background:none;padding:8px 16px;border-radius:11px;
  font-size:13.5px;font-weight:700;color:var(--ink-3);cursor:pointer;font-family:inherit}
.libseg button.on{background:var(--surface);color:var(--ink);box-shadow:var(--shadow-sm)}
.libitem{position:relative}
.li-del{position:absolute;top:6px;right:6px;width:32px;height:32px;border-radius:8px;
  border:1px solid var(--line);background:color-mix(in srgb,var(--surface) 86%,transparent);
  color:var(--ink-3);font-size:12px;line-height:1;display:grid;place-items:center;
  cursor:pointer;backdrop-filter:blur(6px);opacity:0;transition:opacity .15s}
.libitem:hover .li-del,.li-del:focus{opacity:1}
@media (hover:none){ .li-del{opacity:.9} }
.li-del:hover{color:var(--danger);border-color:var(--danger)}
.libday{font-size:12px;font-weight:700;color:var(--ink-3);margin:16px 0 8px;letter-spacing:-.01em}

/* ---------- pages ---------- */
.page{flex:1 1 auto;overflow-y:auto;padding:20px 16px 28px;display:none;min-height:0}
.page.on{display:block}
.page-h{margin:0 0 4px;font-size:22px;font-weight:700;letter-spacing:-.02em}
.page-sub{margin:0 0 18px;font-size:13.5px;color:var(--ink-3);line-height:1.55}
.card{
  background:var(--surface);border:1px solid var(--line-soft);
  border-radius:var(--r-lg);padding:16px;margin-bottom:12px;
  box-shadow:var(--shadow-sm);
}
.card-h{display:flex;align-items:center;gap:8px;margin-bottom:4px}
.card-t{font-size:15.5px;font-weight:700;letter-spacing:-.01em;flex:1}
.card-m{font-size:13px;color:var(--ink-3);line-height:1.6;margin-top:3px}
.field{margin-top:12px}
.field label{display:block;font-size:12.5px;font-weight:600;color:var(--ink-2);margin-bottom:6px}
.field input,.field textarea,.field select{
  width:100%;border:1px solid var(--line);border-radius:var(--r-sm);
  padding:11px 13px;background:var(--surface-2);outline:none;
  transition:border-color .15s,background .15s;
}
.field input:focus,.field textarea:focus{border-color:var(--ink-3);background:var(--surface)}
.btn{
  display:inline-flex;align-items:center;justify-content:center;gap:6px;
  border:0;border-radius:var(--r-sm);padding:11px 16px;
  font-size:14.5px;font-weight:600;cursor:pointer;
  transition:opacity .15s,transform .12s;
}
.btn:active{transform:scale(.985)}
.btn.primary{background:var(--accent);color:var(--accent-ink);width:100%;margin-top:14px}
.btn.primary:disabled{opacity:.5}
.btn.ghost{background:var(--surface-2);color:var(--ink-2);border:1px solid var(--line);padding:8px 13px;font-size:13px}
.btn.danger{background:transparent;color:var(--danger);border:1px solid color-mix(in srgb,var(--danger) 30%,transparent);padding:8px 13px;font-size:13px}
.btn-row{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px}
/* 카드 동작 줄: 한 줄에 모으고, 되돌릴 수 없는 '지우기'만 오른쪽 끝으로 뺀다 */
.btn-row.cardacts{flex-wrap:nowrap;align-items:center;gap:6px;margin-top:14px}
.btn-row.cardacts .btn{padding:8px 11px;font-size:12.5px;white-space:nowrap;flex:0 0 auto}
.btn-row.cardacts .btn.danger{
  margin-left:auto;border:0;background:none;padding:8px 6px;font-size:12.5px;
  color:var(--ink-3);
}
.btn-row.cardacts .btn.danger:hover{color:var(--danger)}
@media (max-width:380px){ .btn-row.cardacts .btn{padding:8px 9px;font-size:12px} }
.addbtn{width:100%;padding:13px;border-style:dashed;margin-bottom:12px}
.tag{
  display:inline-flex;align-items:center;gap:5px;
  font-size:11.5px;font-weight:700;padding:4px 9px;border-radius:99px;
  background:var(--surface-2);color:var(--ink-3);border:1px solid var(--line-soft);
}
.tag.on{background:var(--ok-bg);color:var(--ok);border-color:transparent}
.tag.off{background:var(--warn-bg);color:var(--warn);border-color:transparent}
.sec-h{
  font-size:12.5px;font-weight:700;color:var(--ink-3);
  letter-spacing:.05em;text-transform:uppercase;
  margin:26px 2px 10px;display:flex;align-items:center;gap:8px;
}
.sec-h:after{content:'';flex:1;height:1px;background:var(--line-soft)}
.empty{
  text-align:center;padding:34px 20px;color:var(--ink-3);font-size:13.5px;line-height:1.7;
}
.empty .ico{
  width:46px;height:46px;border-radius:15px;background:var(--surface-2);
  border:1px solid var(--line-soft);display:grid;place-items:center;margin:0 auto 12px;
}
.empty .ico svg{width:22px;height:22px;stroke:var(--ink-3);fill:none;stroke-width:1.7;
  stroke-linecap:round;stroke-linejoin:round}
.empty-t{font-size:17px;font-weight:700;color:var(--ink);margin-bottom:6px}
.qgrid{display:grid;grid-template-columns:1fr 1fr;gap:9px;margin-top:20px;width:100%}
.qcard{
  display:flex;flex-direction:column;align-items:flex-start;gap:3px;
  text-align:left;background:var(--surface);border:1px solid var(--line);
  border-radius:var(--r-md);padding:13px 14px;cursor:pointer;
  box-shadow:var(--shadow-sm);transition:transform .12s,border-color .15s;
  color:var(--ink);font-family:inherit;
}
.qcard:active{transform:scale(.975);border-color:var(--ink-3)}
.qcard .qi{font-size:17px;line-height:1.2}
.qcard .qt{font-size:13px;font-weight:600;line-height:1.42;color:var(--ink)}
.qcard .qs{font-size:11.5px;color:var(--ink-3);font-weight:600}
.empty{display:flex;flex-direction:column;align-items:center;justify-content:center;
  min-height:100%;box-sizing:border-box;padding-bottom:24px}
/* 페이지 안의 빈 상태는 화면을 다 먹지 않는다. 그러면 그 아래 「+ 새 …」 버튼이
   스크롤 밖으로 밀려 안 보인다(목표·예약 탭에서 실제로 그랬다). */
.page .empty{min-height:0;padding:30px 16px 22px}
.chips{display:flex;flex-wrap:wrap;gap:8px;justify-content:center;margin-top:18px;padding:0 6px}
.chip{
  background:var(--surface);border:1px solid var(--line);border-radius:99px;
  padding:9px 15px;font-size:13.5px;color:var(--ink-2);cursor:pointer;
  box-shadow:var(--shadow-sm);transition:transform .12s,border-color .15s;
}
.chip:active{transform:scale(.97);border-color:var(--ink-3)}
.kv{display:flex;justify-content:space-between;gap:12px;padding:7px 0;font-size:13.5px}
.kv+.kv{border-top:1px solid var(--line-soft)}
.kv .k{color:var(--ink-3);flex:0 0 auto;white-space:nowrap}
.kv .v{color:var(--ink);font-weight:600;text-align:right;min-width:0;overflow-wrap:anywhere;word-break:break-word}
.kv.block{display:block}
.kv.block .k{display:block;font-size:12.5px;margin-bottom:4px}
.kv.block .v{display:block;text-align:left;line-height:1.6;white-space:pre-wrap}

/* handoff / cred card */
.ho-live{position:relative;margin:10px 0 8px;border:1px solid var(--line);border-radius:12px;
  overflow:hidden;background:#0b0d11}
.ho-live{max-height:52vh;overflow-y:auto}
.ho-live img{display:block;width:100%;height:auto}
.ho-cur{position:absolute;left:0;right:0;bottom:0;padding:4px 8px;font-size:11px;
  color:#cfd6e4;background:rgba(0,0,0,.55);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.ho-bar{display:flex;gap:6px;margin-bottom:10px;flex-wrap:wrap}
.ho-bar input{flex:1 1 140px;min-width:0;padding:8px 10px;border:1px solid var(--line);
  border-radius:9px;font:inherit;font-size:13px;background:var(--surface)}
.ho-bar .btn{padding:8px 11px;font-size:12.5px}
.ho{
  max-width:92%;background:var(--surface);border:1px solid var(--line);
  border-radius:var(--r-lg);padding:16px;box-shadow:var(--shadow);
}
.ho .ho-t{font-size:15px;font-weight:700;display:flex;align-items:center;gap:7px;margin-bottom:6px}
.ho .ho-t svg{width:17px;height:17px;stroke:var(--warn);fill:none;stroke-width:2;stroke-linecap:round}
.ho .m{font-size:13px;color:var(--ink-2);line-height:1.6;margin-top:4px;word-break:break-all}
.ho .m.dim{color:var(--ink-3);font-size:12.5px}
/* 사람에게 고를 것이 있을 때: 번호 버튼 카드 */
.ho-opt{display:flex;align-items:center;gap:10px;width:100%;text-align:left;
  padding:13px 14px;margin:6px 0;border:1px solid var(--line);border-radius:14px;
  background:var(--surface);color:var(--ink);font:inherit;font-size:13.5px;line-height:1.45;
  cursor:pointer;-webkit-tap-highlight-color:transparent}
.ho-opt:active{background:var(--surface-2)}
.ho-opt .n{flex:0 0 26px;height:26px;border-radius:8px;background:var(--surface-2);
  color:var(--ink-3);font-size:12.5px;font-weight:700;display:flex;align-items:center;justify-content:center}
.ho-opt .tx{flex:1 1 auto;min-width:0}
.ho-opt .rc{flex:0 0 auto;font-size:15px}
.ho-opt.pick{border-color:var(--ok);background:var(--ok-bg)}
.ho-opt.pick .n{background:var(--ok);color:var(--ok-bg)}
.ho-opt.pick .ck{color:var(--ok);font-weight:700}
/* 보기만 고르는 카드에는 화면 미리보기가 필요 없다(스크롤만 길어진다) */
.ho.has-opts .ho-live{display:none}
.ho.has-opts .ho-bar{display:none}
.ho input{
  width:100%;margin-top:10px;padding:12px 13px;border:1px solid var(--line);
  border-radius:var(--r-sm);background:var(--surface-2);outline:none;font-size:16px;
}
.ho input:focus{border-color:var(--ink-3);background:var(--surface)}

/* 날짜 구분선 */
.daysep{
  display:flex;align-items:center;gap:10px;margin:18px 4px 14px;
  font-size:11.5px;font-weight:600;color:var(--ink-3);letter-spacing:.02em;
}
.daysep:before,.daysep:after{content:'';flex:1;height:1px;background:var(--line-soft)}

/* 말풍선 아래 동작 */
.msgcol{display:flex;flex-direction:column;align-items:flex-start;max-width:88%;min-width:0}
.row.me .msgcol{align-items:flex-end}
.msgcol .bub{max-width:100%}
/* 시각과 단추가 같은 줄에서 어긋나 보이던 문제(지적).
 시각은 여백 없는 글자, 단추는 안쪽 여백을 가진 상자라 기준선이 달랐다.
 높이·줄간격을 맞추고 세로 가운데로 모은다. */
.mtime{
  font-size:11.5px;color:var(--ink-3);letter-spacing:-.01em;
  display:inline-flex;align-items:center;height:24px;padding:0 3px 0 0;
  line-height:1;white-space:nowrap;
}
.acts{
  display:flex;gap:2px;margin:3px 0 0;opacity:0;
  transition:opacity .18s;pointer-events:none;flex-wrap:nowrap;
  align-items:center;
}
.acts button{white-space:nowrap}
.row.ai.show-acts .acts,.row.ai:hover .acts{opacity:1;pointer-events:auto}
/* 터치 기기에는 '마우스 올리기'가 없다. 마지막 답과 내 말풍선은 늘 보이게 둔다. */
@media (hover:none){
  .row.ai .acts{opacity:1;pointer-events:auto}
}
/* 내 말풍선의 시각·복사는 늘 보이고 늘 눌린다 */
.row.me .acts{opacity:1;pointer-events:auto}
.row.me .acts .mtime{opacity:1}
.acts button{
  border:0;background:transparent;color:var(--ink-3);
  font-size:11.5px;font-weight:600;padding:0 8px;border-radius:8px;
  cursor:pointer;display:inline-flex;align-items:center;gap:4px;
  height:24px;line-height:1;
}
.acts button:hover{background:var(--surface-2);color:var(--ink)}
.acts button:active{transform:scale(.96)}

/* 마크다운 확장 */
/* 지금 쓰는 모델 — 상태 배지 안에 작게 붙는다 */
.hmodel{
  font-size:11px;font-weight:600;color:var(--ink-3);
  /* 모델명은 줄이지 않는다. 잘리면 무슨 모델로 답했는지 알 수 없다. */
  flex:0 0 auto;max-width:132px;
  overflow:visible;white-space:nowrap;
  letter-spacing:-.01em;padding-left:7px;margin-left:1px;
  border-left:1px solid var(--line);
}
.hmodel.local{color:var(--ok)}
@media (max-width:520px){
  .hmodel{max-width:124px;font-size:11px;padding-left:6px}
  /* 상태 점 색만으로 상태를 알 수 있으니, 모델 이름이 있으면 상태 글자는 접는다.
 좁은 화면에서 모델명이 'gem…' 처럼 잘리던 문제(,). */
  .hstat.has-model #hstat-t{display:none}
  .hstat.has-model .hmodel{border-left:0;padding-left:0;margin-left:0}
  .hstat.has-model{padding:5px 9px}
}
/* 답한 모델 이름 — 작고 흐리게, 본문 읽기를 방해하지 않게 */
.bubmodel{
  margin-top:5px;padding-left:2px;font-size:12px;font-weight:500;
  color:var(--ink-3);letter-spacing:-.01em;user-select:none;
}
.bubmodel .took{opacity:.85}
.bub .mdh{font-weight:700;font-size:16.5px;margin:16px 0 7px;letter-spacing:-.02em}
.bub .mdh:first-child{margin-top:0}
.bub pre{
  margin:8px 0;padding:11px 13px;border-radius:10px;overflow-x:auto;
  background:var(--surface-2);border:1px solid var(--line-soft);
  font-size:12.8px;line-height:1.55;
}
.bub pre code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;white-space:pre}
.bub code{
  font-family:ui-monospace,SFMono-Regular,Menlo,monospace;
  font-size:.92em;background:var(--surface-2);padding:1.5px 5px;border-radius:5px;
  color:var(--ink-2);
}
.bub a{color:var(--link);text-decoration:underline;text-decoration-thickness:1px;text-underline-offset:2.5px;font-weight:600}
/* 다크에서는 #1a6ee0 이 어두운 바탕에 묻힌다 → 밝은 하늘색으로 */
html[data-theme="dark"] .bub a{color:var(--link)}
@media (prefers-color-scheme:dark){
  html:not([data-theme="light"]) .bub a{color:var(--link)}
}
.bub .mdl{margin:6px 0;padding-left:18px}
.bub ol.mdl{padding-left:20px}

/* 접히는 카드 */
details.kcard{padding:0}
.ksum{display:flex;align-items:center;gap:8px;padding:16px;cursor:pointer;list-style:none}
.ksum::-webkit-details-marker{display:none}
.ksum .card-t{flex:1}
/* 마커를 숨긴 대신 오른쪽에 셰브론을 그린다. 이게 없으면 눌러도 되는 줄인지 모른다. */
.ksum:after{
  content:'';flex:0 0 auto;width:7px;height:7px;margin-left:2px;
  border-right:1.8px solid var(--ink-3);border-bottom:1.8px solid var(--ink-3);
  transform:rotate(45deg) translate(-2px,-2px);transition:transform .18s;opacity:.75;
}
details.kcard[open] .ksum:after{transform:rotate(225deg) translate(-2px,-2px)}
/* 접힌 카드는 한 줄로 붙어 있어야 '목록'처럼 읽힌다 */
details.kcard{margin-bottom:8px}
details.kcard[open] .ksum{padding-bottom:6px}
details.kcard>*:not(summary){margin-left:16px;margin-right:16px}
details.kcard .card-m{margin-top:0}

/* 절차(스킬) */
.skill{border:1px solid var(--line-soft);border-radius:var(--r-sm);margin-top:8px;
  background:var(--surface-2);overflow:hidden}
.skill summary{padding:11px 13px;font-size:13.5px;font-weight:600;cursor:pointer;list-style:none;
  display:flex;align-items:center;gap:8px}
.skill summary>span:first-child{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.sk-x{flex:0 0 auto;width:30px;height:30px;border-radius:8px;display:grid;place-items:center;position:relative;
  color:var(--ink-3);font-size:16px;font-weight:400;line-height:1}
.sk-x:hover{background:var(--danger-bg);color:var(--danger)}
.skill summary::-webkit-details-marker{display:none}
.skillbody{margin:0;padding:0 13px 12px;font-size:12.2px;line-height:1.6;
  white-space:pre-wrap;word-break:break-word;color:var(--ink-2);
  font-family:inherit;max-height:240px;overflow:auto}
.card-m.dim{color:var(--ink-3)}

/* 목표 진행 기록 */
.notes{margin-top:10px;padding:10px 12px;background:var(--surface-2);
  border:1px solid var(--line-soft);border-radius:var(--r-sm)}
.note{font-size:12.5px;color:var(--ink-2);line-height:1.55;padding:2px 0}
.note+.note{border-top:1px dashed var(--line-soft);margin-top:4px;padding-top:5px}

/* 요일 칩 */
.dayrow{display:flex;gap:6px;flex-wrap:wrap}
.daychip{
  flex:1;min-width:38px;border:1px solid var(--line);background:var(--surface-2);
  color:var(--ink-2);border-radius:10px;padding:9px 0;font-size:13px;font-weight:600;
  cursor:pointer;transition:background .15s,color .15s,border-color .15s;
}
.daychip.on{background:var(--accent);color:var(--accent-ink);border-color:transparent}

/* 연결 상태 배너 */
#offline{
  position:fixed;left:50%;top:calc(8px + env(safe-area-inset-top));
  transform:translate(-50%,-140%);opacity:0;z-index:120;
  background:var(--warn);color:var(--warn-bg);font-size:12.5px;font-weight:600;
  padding:7px 15px;border-radius:99px;box-shadow:var(--shadow);
  transition:transform .25s,opacity .25s;pointer-events:none;white-space:nowrap;
}
#offline.on{transform:translate(-50%,0);opacity:1}

/* toast */
#toast{
  position:fixed;left:50%;bottom:calc(84px + env(safe-area-inset-bottom));
  transform:translate(-50%,14px);opacity:0;pointer-events:none;
  background:var(--ink);color:var(--bg);font-size:13.5px;font-weight:600;
  padding:10px 18px;border-radius:99px;box-shadow:var(--shadow);
  transition:opacity .22s,transform .22s;z-index:99;max-width:86vw;text-align:center;
}
#toast.on{opacity:1;transform:translate(-50%,0)}
#search-btn,#reload-btn,#hardreload-btn{
  width:32px;height:32px;border-radius:10px;border:0;
  background:transparent;color:var(--ink-3);display:grid;place-items:center;cursor:pointer;
  transition:background .15s,color .15s,transform .12s;
}
#reload-btn{margin-left:auto}
#hardreload-btn{margin-left:2px}
#search-btn svg,#reload-btn svg,#hardreload-btn svg{width:18px;height:18px}
#search-btn:hover,#reload-btn:hover,#hardreload-btn:hover{background:var(--surface-2);color:var(--ink)}
#reload-btn:active{transform:rotate(-90deg) scale(.92)}
#reload-btn.spin svg,#hardreload-btn.spin svg{animation:reload-spin .7s linear}
@keyframes reload-spin{from{transform:rotate(0)}to{transform:rotate(360deg)}}
#search-btn+ .hstat{margin-left:6px}
#searchbar{
  flex:0 0 auto;display:flex;align-items:center;gap:8px;
  padding:8px 16px;border-bottom:1px solid var(--line-soft);background:var(--bg);
}
#searchbar[hidden]{display:none}
#searchbar input{
  flex:1;border:1px solid var(--line);background:var(--surface);border-radius:12px;
  padding:8px 12px;font-size:14.5px;color:var(--ink);outline:none;
}
#searchbar input:focus{border-color:var(--ink-3)}
#qcount{font-size:12px;color:var(--ink-3);white-space:nowrap}
#qclose{
  border:0;background:transparent;color:var(--ink-3);font-size:13px;font-weight:600;
  padding:6px 8px;border-radius:8px;cursor:pointer;
}
#qclose:hover{background:var(--surface-2);color:var(--ink)}
.row.hide{display:none}
/* ---------- 넓은 화면(PC): 왼쪽 세로 메뉴 + 넓은 대화창 ---------- */
@media (min-width:900px){

  /* 본문은 레일 오른쪽 전체를 쓴다 */
  body{display:grid;grid-template-columns:var(--rail) 1fr;grid-template-rows:auto 1fr;
       height:100dvh;overflow:hidden;padding:0}
  #tabbar{
    grid-column:1;grid-row:1 / span 2;
    position:static;width:var(--rail);height:auto;max-height:none;
    flex-direction:column;justify-content:flex-start;gap:4px;
    padding:18px 12px 16px;border-top:0;border-right:1px solid var(--line-soft);
    border-radius:0;overflow-y:auto;backdrop-filter:none;background:var(--surface-2);
  }
  #tabbar button{
    flex:0 0 auto;flex-direction:row;justify-content:flex-start;gap:11px;
    width:100%;padding:11px 12px;border-radius:12px;
    font-size:14.5px;font-weight:600;letter-spacing:-.01em;
  }
  #tabbar button svg{width:21px;height:21px;flex:0 0 auto}
  #tabbar button.on{background:var(--surface);box-shadow:var(--shadow-sm)}
  #tabbar button.on:before{display:none}
  /* 레일 맨 위에 이름표를 붙인다 */
  #tabbar:before{
    content:"맥클";display:block;font-size:19px;font-weight:800;letter-spacing:-.03em;
    padding:2px 12px 16px;color:var(--ink);
  }

  header{grid-column:2;grid-row:1;padding:10px 26px 10px 26px;background:var(--bg)}
  header .brand{display:none}
  /* PC 에서는 브랜드·메뉴가 숨어 헤더가 비어 보인다. 지금 탭 이름을 앉힌다. */
  header:before{
    content:var(--ptitle,"대화");font-size:17px;font-weight:800;letter-spacing:-.02em;
    color:var(--ink);flex:0 0 auto;
  }
  .hstat{margin-left:auto}
  #menu-btn{display:none}

  #chatview{grid-column:2;grid-row:2}
  .page{grid-column:2;grid-row:2}
  #searchbar{grid-column:2;grid-row:2;position:absolute;top:0;left:var(--rail);right:0;z-index:15}

  /* 대화창을 넓게: 화면 폭에 맞춰 늘어나되 너무 넓지 않게 */
  #log{max-width:min(1180px,100%);width:100%;margin:0 auto;padding:26px 40px 12px}
  #composer{max-width:min(1180px,100%);width:100%;margin:0 auto;padding:10px 40px 22px}
  .page{max-width:min(1180px,100%);width:100%;margin:0 auto;padding:26px 40px 40px}
  .msgcol{max-width:86%}
  .bub{max-width:min(100%,820px)}
  #goal{font-size:16.5px}
  #toast{bottom:32px;max-width:460px}
  .hstat{font-size:13px}

  /* 서랍·미니앱 화면도 레일만큼 비켜 준다 */
  #drawer-panel{width:380px}
  #appview{left:var(--rail)}
}

/* ---------- 미니앱 ---------- */
.apphero{
  background:var(--surface);border:1px solid var(--line-soft);border-radius:var(--r-lg);
  padding:16px;margin-bottom:14px;box-shadow:var(--shadow-sm);
}
.apphero textarea{
  width:100%;min-height:108px;border:1px solid var(--line);border-radius:var(--r-sm);
  background:var(--surface-2);padding:11px 13px;outline:none;line-height:1.55;
  transition:border-color .15s,background .15s;
}
.apphero textarea:focus{border-color:var(--ink-3);background:var(--surface)}
.apphero .btn.primary{margin-top:10px}
.apphint{font-size:12.5px;color:var(--ink-3);line-height:1.6;margin-top:8px}
.appgrid{display:grid;grid-template-columns:1fr;gap:10px}
.appcard{
  display:flex;align-items:center;gap:12px;background:var(--surface);
  border:1px solid var(--line-soft);border-radius:var(--r-md);padding:13px 14px;
  text-decoration:none;color:inherit;box-shadow:var(--shadow-sm);
}
.appcard:active{background:var(--surface-2)}
.appico{
  flex:0 0 auto;width:44px;height:44px;border-radius:13px;display:grid;place-items:center;
  font-size:21px;background:var(--surface-2);border:1px solid var(--line-soft);
}
.appmeta{flex:1;min-width:0}
.appname{font-size:15px;font-weight:700;letter-spacing:-.01em;
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.appdesc{font-size:12.5px;color:var(--ink-3);line-height:1.5;margin-top:2px;
  display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.appdel{
  flex:0 0 auto;width:34px;height:34px;border:1px solid var(--line);background:var(--surface);
  color:var(--ink-3);border-radius:10px;display:grid;place-items:center;
}
.appdel svg{width:16px;height:16px}
.appframe{
  width:100%;height:100%;border:0;display:block;background:var(--bg);
}
#appview{position:fixed;inset:0;z-index:60;background:var(--bg);display:none;flex-direction:column}
#appbar{max-width:none}
#appview.on{display:flex}
#appbar{
  flex:0 0 auto;display:flex;align-items:center;gap:10px;
  padding:calc(6px + var(--sat-top,0px)) 14px 8px;border-bottom:1px solid var(--line-soft);
  background:var(--bg);
}
#appbar .t{font-size:15.5px;font-weight:700;flex:1;min-width:0;
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#appbar button{
  width:32px;height:32px;border-radius:10px;border:0;background:none;color:var(--ink-3);
  display:grid;place-items:center;
}
#appbar button svg{width:18px;height:18px}
#appbar .close{font-size:14px;font-weight:600;width:auto;padding:0 8px;color:var(--ink-2)}
#appframe-wrap{flex:1 1 auto;min-height:0}

/* ---------- 좁은 화면(아이폰) 머리글 ----------
   오른쪽 위는 상태 표시줄·플로팅 버튼이 덮는다. 오른쪽에 붙는 것을 두지 않고
   왼쪽에 [로고][상태점][새로고침][검색] 순서로 모은다. */
/* 아이폰: 우상단 구석에 카메라 홀이 있는 기기가 있다.
   오른쪽 위에 아무것도 두지 않는다 — 머리글 항목을 전부 왼쪽으로 모으고
   오른쪽은 빈칸으로 남긴다(화면은 그대로 끝까지 쓴다). */
@media (max-width:600px){
  header{
    gap:7px;
    padding-left:calc(14px + env(safe-area-inset-left, 0px));
    padding-right:14px;
  }
  .brand{font-size:15.5px;min-width:0;margin-right:2px;order:1}
  .brand .mark{width:20px;height:20px}
  .hstat{margin-left:0;order:2;padding:4px 9px;font-size:11.5px}
  .hstat #hstat-t{max-width:48px}
  #reload-btn{margin-left:auto;order:3;flex:0 0 auto;width:38px;height:38px}
  #hardreload-btn{order:3;flex:0 0 auto;width:38px;height:38px}
  #search-btn{order:4;flex:0 0 auto;width:38px;height:38px}
}
/* 화면이 아주 낮은 기기(가로 모드)에서는 위 여백을 더 줄인다 */
@media (max-height:420px){
  header{padding-top:calc(0px + var(--sat-top, 0px));padding-bottom:4px}
}

/* ---------- 좁은 화면: 하단 탭바를 오른쪽 세로 레일로 ----------
   아이폰은 우측 상단에 시계·와이파이·배터리가 있고 그 아래는 비어 있다.
   그 자리를 쓴다. 위(상태 표시줄)와 아래(홈 인디케이터)는 비켜 둔다. */
/* 좁은 화면: 하단 탭바. 세로 레일은 본문 폭을 56px 먹고 탭 8개가
 화면 절반을 차지해 읽기 공간을 해쳤다(점검).
 단, 접힌 넓은 휴대폰 화면(540×720급)처럼 '넓고 낮은' 기기는
 하단 탭바가 우측 영역을 못 쓰게 하므로 우측 레일을 유지한다. */
@media (max-width:500px), (max-width:600px) and (max-height:700px),
       (max-width:760px) and (max-height:780px){
  #tabbar{
    position:static; right:auto; bottom:auto;
    width:100%; height:auto; max-height:none;
    flex-direction:row; justify-content:space-around; gap:0;
    padding:6px 4px calc(6px + env(safe-area-inset-bottom));
    background:color-mix(in srgb,var(--surface) 90%,transparent);
    backdrop-filter:saturate(180%) blur(18px);
    border-top:1px solid var(--line-soft); border-left:0;
    border-radius:0; overflow:visible;
  }
  #tabbar button{
    flex:1 1 0; width:auto; padding:6px 0 5px;
    font-size:11px; gap:3px; letter-spacing:-.02em;
  }
  #tabbar button svg{width:21px;height:21px}
  #tabbar button.on:before{
    top:0; left:50%; width:22px; height:2.5px;
    transform:translateX(-50%); border-radius:0 0 3px 3px;
  }
  /* 하단 탭바에 가리지 않게 페이지·대화 끝에 여백을 준다 */
  .page{padding-bottom:calc(78px + env(safe-area-inset-bottom))}
  #composer{padding-bottom:calc(10px + env(safe-area-inset-bottom))}
  #jumpbottom{right:16px;bottom:calc(84px + env(safe-area-inset-bottom))}
  #toast{bottom:calc(88px + env(safe-area-inset-bottom))}
}

/* 좁은 화면 공통: 좌우 여백을 줄이고 말풍선을 화면 폭에 가깝게 */
@media (max-width:760px){
  #log{padding-left:10px;padding-right:10px}
  .msgcol{max-width:94%}
  .row.hassteps .msgcol{max-width:94%}
  html[data-tabpos="right"] .msgcol{max-width:94%}
}
/* 501~600px(넓고 낮은 기기: 접힌 넓은 휴대폰 화면 등):
   하단 탭바 대신 오른쪽 세로 레일. 본문은 그만큼 비켜 준다. */
@media (min-width:501px) and (max-width:600px){
  :root{--rail:64px}
  #tabbar{
    position:fixed; right:0; top:auto;
    /* --vh 로 본문을 줄였으면 레일도 그만큼 올려 실제 화면 안에 앉힌다 */
    bottom:calc(16px + env(safe-area-inset-bottom,0px) + (100dvh - var(--vh,100dvh)));
    transform:none;
    width:var(--rail); height:auto;
    /* 위쪽 시스템 아이콘 자리를 비운다(레일이 화면 아래 절반 남짓) */
    max-height:min(calc(100% - 130px), 56%);
    flex-direction:column; justify-content:flex-end; gap:2px;
    padding:6px 0;
    background:color-mix(in srgb,var(--surface) 88%,transparent);
    backdrop-filter:saturate(180%) blur(18px);
    border:1px solid var(--line-soft); border-radius:18px 0 0 18px;
    overflow-y:auto; overscroll-behavior:contain;
  }
  #tabbar button{
    flex:1 1 auto; min-height:32px; max-height:56px; width:100%; padding:7px 0 6px;
    font-size:10.5px; gap:2px; letter-spacing:-.02em; overflow:hidden;
  }
  #tabbar button svg{width:20px;height:20px}
  #tabbar button.on:before{
    top:50%; left:0; width:2.5px; height:18px;
    transform:translateY(-50%); border-radius:0 3px 3px 0;
  }
  body{padding-right:var(--rail)}
  .page{padding-bottom:24px}
  /* body 가 이미 레일만큼 비켜 있으므로 여기서 또 비키면 이중 여백이 된다.
     입력창이 왼쪽으로 밀리고 말풍선까지 좁아 보이던 원인. */
  #composer{padding:10px 16px calc(4px + env(safe-area-inset-bottom,0px))}
  #log{padding:18px 16px 8px}
  #jumpbottom{right:calc(var(--rail) + 14px);bottom:calc(96px + (100dvh - var(--vh,100dvh)))}
  #toast{bottom:calc(88px + (100dvh - var(--vh,100dvh)))}
  #appview{padding-right:var(--rail)}
  /* 가장자리까지 흐르는 가로 스크롤 줄은 레일 밑으로 40px 들어간다.
     레일이 있으면 오른쪽 음수 여백을 없애 안쪽에서 끝나게 한다. */
  .ideacats{margin-right:0;padding-right:16px}
  /* 좁고 낮은 화면은 세로 공간이 귀하므로 줄간격을 살짝 줄이고,
     좌우 여백을 줄여 말풍선이 실제로 넓어지게 한다(폭 상한만 올리면 여백에 막힌다). */
  #log{padding:14px 10px 8px}
  .msgcol{max-width:96%}
  .row.hassteps .msgcol{max-width:96%}
  .bub{font-size:16px;line-height:1.66;padding:12px 15px}
  .row{margin-bottom:10px}
}

/* 사용자가 '오른쪽'을 고르면 화면 폭과 무관하게 우측 세로 레일 */
html[data-tabpos="right"] body{padding-right:64px}
html[data-tabpos="right"] #tabbar{
  position:fixed !important; right:0 !important; left:auto !important;
  top:auto !important;
  bottom:calc(16px + env(safe-area-inset-bottom,0px) + (100dvh - var(--vh,100dvh))) !important;
  transform:none !important;
  width:64px !important; height:auto !important;
  /* 넓은 휴대폰을 접으면 시스템 아이콘(알약·배터리·와이파이)이 오른쪽 끝에
 세로로 길게 늘어선다. 레일이 그 위까지 올라가면 메뉴가 가려진다
 (사진 신고). 화면 아래 절반 남짓만 쓰게 묶어 둔다. */
  max-height:min(calc(100% - 130px), 56%) !important;
  flex-direction:column !important; justify-content:flex-end !important; gap:2px !important;
  padding:6px 0 !important;
  background:color-mix(in srgb,var(--surface) 90%,transparent) !important;
  backdrop-filter:saturate(180%) blur(18px);
  border:1px solid var(--line-soft) !important; border-radius:18px 0 0 18px !important;
  overflow-y:auto; overscroll-behavior:contain; display:flex !important;
}
html[data-tabpos="right"] #tabbar button{
  /* 높이가 모자라면 스크롤 대신 각 항목이 조금씩 줄어든다(스크롤은 마지막 수단) */
  flex:1 1 auto !important; min-height:32px !important; max-height:56px !important;
  width:100% !important; padding:6px 0 5px !important;
  font-size:10.5px !important; gap:2px !important; overflow:hidden;
}
html[data-tabpos="right"] #tabbar button svg{width:20px;height:20px}
html[data-tabpos="right"] #tabbar button.on:before{
  top:50% !important; left:0 !important; width:2.5px !important; height:18px !important;
  transform:translateY(-50%) !important; border-radius:0 3px 3px 0 !important;
}
/* 낮은 화면(접힌 넓은 휴대폰 등)에서는 항목 높이를 줄여 8개가 한 화면에 들어오게 */
@media (max-height:620px){
  html[data-tabpos="right"] #tabbar button{padding:4px 0 3px !important; font-size:9.5px !important; gap:1px !important}
  html[data-tabpos="right"] #tabbar button svg{width:18px;height:18px}
  html[data-tabpos="right"] #tabbar{gap:0 !important; padding:4px 0 !important}
}
html[data-tabpos="right"] #composer{padding-right:calc(14px + 64px)}
html[data-tabpos="right"] #jumpbottom{right:78px}
html[data-tabpos="right"] #appview{padding-right:64px}
html[data-tabpos="right"] .ideacats{margin-right:0;padding-right:16px}
/* 넓은 화면에서도 탭을 오른쪽에 두면 왼쪽 그리드 칸을 쓰지 않는다.
   안 그러면 왼쪽에 232px 빈칸이 남아 본문이 오른쪽으로 밀린다. */
@media (min-width:900px){
  /* 본문을 flex 세로로 둔다. 예전엔 display:block 이라.page 가 내용 높이만큼
 자라(4575px) body(overflow:hidden) 밖으로 밀렸고, 스크롤할 상자가 사라져
 설정·보관함·기억 탭이 통째로 안 움직였다(신고).
 header 는 제 높이만,.page 는 남은 높이를 차지하고 그 안에서 스크롤한다. */
  html[data-tabpos="right"] body{
    display:flex !important; flex-direction:column;
    grid-template-columns:none !important;
    padding:0 64px 0 0 !important; height:var(--vh,100dvh); overflow:hidden;
  }
  html[data-tabpos="right"] header{
    display:flex; padding:10px 26px; flex:0 0 auto;
  }
  html[data-tabpos="right"] header .brand{display:flex}
  html[data-tabpos="right"] header:before{display:none}
  html[data-tabpos="right"] #chatview,
  html[data-tabpos="right"] .page{
    flex:1 1 auto; min-height:0; height:auto;
  }
  html[data-tabpos="right"] .page{overflow-y:auto}
  html[data-tabpos="right"] #log{max-width:min(1180px,100%);margin:0 auto;width:100%;padding:26px 40px 12px}
  html[data-tabpos="right"] #composer{max-width:min(1180px,100%);margin:0 auto;width:100%;padding:10px 40px 22px}
  html[data-tabpos="right"] .msgcol{max-width:86%}
  html[data-tabpos="right"] #searchbar{left:0;right:64px}
  html[data-tabpos="right"] #appview{left:0;right:64px;padding-right:0}
  html[data-tabpos="right"] #jumpbottom{right:calc(64px + 16px);bottom:calc(16px + (100dvh - var(--vh,100dvh)))}
  html[data-tabpos="right"] #tabbar{max-height:calc(100% - 90px) !important}
}

/* 사용자가 '하단'을 고르면 넓은 폰에서도 하단 탭바 */
html[data-tabpos="bottom"] #tabbar{
  position:static !important; right:auto !important; top:auto !important;
  transform:none !important; width:100% !important; height:auto !important;
  max-height:none !important; flex-direction:row !important;
  justify-content:space-around !important; border-radius:0 !important;
  border:0 !important; border-top:1px solid var(--line-soft) !important;
  padding:6px 4px calc(6px + env(safe-area-inset-bottom)) !important;
}
html[data-tabpos="bottom"] body{padding-right:0}

/* ---------- 서랍 ---------- */
#menu-btn{width:32px;height:32px;border:0;background:none;color:var(--ink-2);
  border-radius:10px;display:grid;place-items:center;flex:0 0 auto}
#menu-btn svg{width:19px;height:19px}
#drawer{position:fixed;inset:0;z-index:80;display:none}
#drawer.on{display:block}
#drawer-bg{position:absolute;inset:0;background:rgba(0,0,0,.28);opacity:0;
  transition:opacity .22s}
#drawer.on #drawer-bg{opacity:1}
#drawer-panel{
  position:absolute;left:0;top:0;bottom:0;width:min(78vw,320px);
  background:var(--bg);border-right:1px solid var(--line-soft);
  padding:calc(8px + var(--sat-top,0px)) 12px calc(10px + env(safe-area-inset-bottom,0px));
  display:flex;flex-direction:column;overflow-y:auto;
  transform:translateX(-102%);transition:transform .24s cubic-bezier(.3,.7,.3,1);
  box-shadow:0 0 40px rgba(0,0,0,.12);
}
#drawer.on #drawer-panel{transform:none}
.dw-head{display:flex;align-items:center;padding:6px 4px 12px}
.dw-title{flex:1;font-size:17px;font-weight:800;letter-spacing:-.02em}
#drawer-close{width:32px;height:32px;border:0;background:none;color:var(--ink-3);
  border-radius:10px;display:grid;place-items:center}
#drawer-close svg{width:18px;height:18px}
.dw-sec{font-size:11.5px;font-weight:700;color:var(--ink-3);letter-spacing:.02em;
  padding:14px 6px 6px}
.dw-item{display:flex;align-items:center;gap:10px;width:100%;border:0;background:none;
  text-align:left;padding:10px 8px;border-radius:12px;color:var(--ink)}
.dw-item:active{background:var(--surface-2)}
.dw-ico{width:26px;height:26px;border-radius:8px;background:var(--surface-2);
  display:grid;place-items:center;font-size:14px;flex:0 0 auto;
  border:1px solid var(--line-soft)}
.dw-plus{font-size:17px;font-weight:600;color:var(--ink-3)}
.dw-t{flex:1;min-width:0;font-size:14.5px;font-weight:600;
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.dw-t small{display:block;font-size:11.5px;font-weight:500;color:var(--ink-3);
  margin-top:1px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.dw-item.on{background:var(--surface-2)}
.dw-ren{opacity:.55}
.dw-x{flex:0 0 auto;width:26px;height:26px;border:0;background:none;color:var(--ink-3);
  border-radius:8px;display:grid;place-items:center}
.dw-x svg{width:14px;height:14px}
.dw-empty{font-size:13px;color:var(--ink-3);padding:8px 10px 4px;line-height:1.5}
.dw-foot{margin-top:auto;padding-top:16px}
.dw-new{width:100%;display:flex;align-items:center;justify-content:center;gap:7px;
  border:1px solid var(--line);background:var(--surface);border-radius:14px;
  padding:11px;font-size:14px;font-weight:700;color:var(--ink)}
.dw-new svg{width:17px;height:17px}

#chat-thread{
  flex:0 0 auto;display:flex;align-items:center;gap:7px;
  padding:7px 16px;font-size:12.5px;color:var(--ink-2);
  background:var(--surface-2);border-bottom:1px solid var(--line-soft);
}
#chat-thread .dot{width:6px;height:6px;border-radius:50%;background:var(--ink-3);flex:0 0 auto}
#chat-thread b{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;
  font-weight:700;color:var(--ink)}
#chat-thread button{border:1px solid var(--line);background:var(--surface);color:var(--ink-2);
  font-size:11.5px;font-weight:600;padding:4px 9px;border-radius:9px}

/* ---------- 말풍선 반응·메뉴 ---------- */
.row{position:relative;touch-action:pan-y}
.msgcol{position:relative}
.reactslot{
  position:absolute;bottom:-9px;right:-4px;font-size:13px;line-height:1;
  background:var(--bg);border:1px solid var(--line-soft);border-radius:99px;
  padding:2px 5px;display:none;
}
.reactslot.on{display:block}
.row.me .reactslot{right:auto;left:-4px}
.emojibar{
  position:absolute;z-index:30;top:-42px;left:6px;display:flex;gap:2px;
  background:var(--surface);border:1px solid var(--line);border-radius:14px;
  padding:5px 6px;box-shadow:0 6px 22px rgba(0,0,0,.16);animation:in .18s ease-out;
}
.row.me .emojibar{left:auto;right:6px}
.emojibar button{border:0;background:none;font-size:19px;padding:3px 5px;border-radius:9px;line-height:1}
.emojibar button:active{background:var(--surface-2)}
.emojibar .emo-x{font-size:11.5px;font-weight:600;color:var(--ink-3);padding:0 7px}
.msgsheet{position:fixed;inset:0;z-index:90;display:flex;align-items:flex-end}
.ms-bg{position:absolute;inset:0;background:rgba(0,0,0,.3)}
.ms-panel{
  position:relative;width:100%;background:var(--bg);
  border-radius:20px 20px 0 0;padding:10px 12px calc(12px + env(safe-area-inset-bottom));
  animation:up .2s cubic-bezier(.3,.7,.3,1);
}
@keyframes up{from{transform:translateY(30px);opacity:.6}to{transform:none;opacity:1}}
.ms-quote{
  font-size:12.5px;color:var(--ink-3);line-height:1.5;padding:8px 10px;margin:4px 2px 8px;
  background:var(--surface-2);border-radius:10px;
  display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;
}
.ms-item{
  display:block;width:100%;text-align:left;border:0;background:none;
  font-size:15px;font-weight:600;color:var(--ink);padding:13px 12px;border-radius:12px;
}
.ms-item:active{background:var(--surface-2)}
.ms-cancel{color:var(--ink-3);font-weight:500;text-align:center}
#replychip{flex:0 0 auto;padding:0}
.rc-bar{
  display:flex;align-items:center;gap:8px;background:var(--surface-2);
  border:1px solid var(--line-soft);border-radius:12px;padding:7px 10px;
}
.rc-t{flex:1;min-width:0;font-size:12.5px;color:var(--ink-3);line-height:1.45;
  display:-webkit-box;-webkit-line-clamp:1;-webkit-box-orient:vertical;overflow:hidden}
.rc-t b{color:var(--ink-2);margin-right:6px}
#rc-x{border:0;background:none;color:var(--ink-3);font-size:13px;padding:2px 4px}

@keyframes flashbox{0%{box-shadow:0 0 0 0 rgba(0,0,0,.14)}100%{box-shadow:0 0 0 8px rgba(0,0,0,0)}}
.cbox.flash{animation:flashbox .8s ease-out}

/* ---------- 복사 대체 창 ---------- */
.cs-title{font-size:13px;color:var(--ink-3);padding:6px 4px 8px;line-height:1.5}
.cs-text{
  width:100%;min-height:130px;max-height:38vh;border:1px solid var(--line);
  border-radius:12px;background:var(--surface-2);padding:11px 12px;
  font-size:14px;line-height:1.55;resize:vertical;outline:none;
  -webkit-user-select:text;user-select:text;
}
.cs-row{display:flex;gap:8px;margin-top:10px}
.cs-row .btn{flex:1}

/* ---------- PC 보정(맨 끝: 위 기본 규칙을 이긴다) ---------- */
@media (min-width:900px){
  #menu-btn{display:none!important}
  header .brand{display:none!important}
  header{justify-content:flex-end;gap:10px}
  header .hstat{margin-left:0}
  header #reload-btn{margin-left:auto}
  header #reload-btn,header #hardreload-btn{width:38px;height:38px}
  header #search-btn{width:38px;height:38px}
  header #search-btn svg,header #reload-btn svg,header #hardreload-btn svg{width:20px;height:20px}
  .hstat{padding:6px 13px;font-size:13px}
  #tabbar button svg{stroke-width:1.7}
  #tabbar:before{content:"맥클"}
}

/* PC 가독성: 제안 카드는 두 칸, 단추는 폭에 맞게 */
@media (min-width:900px){
  #idealist{display:grid;grid-template-columns:repeat(auto-fill,minmax(400px,1fr));gap:14px;align-items:stretch}
  #idealist .idea{margin-bottom:0;padding:20px 20px 18px;
    display:flex;flex-direction:column}
  #idealist .idea .idea-row{margin-top:auto}
  #idealist .idea-t{font-size:17px}
  #idealist .idea-b{font-size:14px;line-height:1.7}
  .idea-row{justify-content:flex-end;align-items:center;margin-top:16px}
  .idea-row .btn{flex:0 0 auto;padding:10px 22px;min-width:150px}
  /* .btn.primary 는 width:100% 라서 그대로 두면 카드 밖으로 넘친다 */
  .idea-row .btn.primary{width:auto;margin-top:0}
  #idealist .idea-row{margin-top:16px;padding-top:0}
  .ideacats button{font-size:13.5px;padding:8px 15px}
  .card{padding:20px}
  .card-t{font-size:17px}
  .card-m{font-size:13.5px;line-height:1.7}
  .page-h{font-size:26px}
  .page-sub{font-size:14px}
  .appgrid{grid-template-columns:repeat(auto-fill,minmax(320px,1fr))}
  .btn{font-size:14.5px;padding:11px 18px}
  .bub{font-size:16px}
  .mtime,.acts button{font-size:12px}
  .field label{font-size:13px}
  .field input,.field textarea,.field select{font-size:15px;padding:11px 13px}
  .dw-item{padding:12px 10px}
  .dw-t{font-size:15px}
}

/* 대화 속 파일 카드 */
.ho-focus{display:block;width:100%;max-width:280px;margin:8px 0;border:1px solid var(--line);
  border-radius:10px;background:var(--surface-2);image-rendering:pixelated}
.ho-answer input{flex:1 1 auto}
.svc-meta{margin-top:10px;font-size:12.5px;line-height:1.6;color:var(--ink-3)}
.svc-meta b{color:var(--ink-2);font-weight:700}
.tok-head,.tok-row{display:grid;grid-template-columns:minmax(72px,1fr) 60px 68px;gap:4px;align-items:baseline;padding:6px 0}
.tok-row .tok-v,.tok-head .tok-v{padding-right:2px}
.tok-head{border-bottom:1px solid var(--line);margin-bottom:2px}
.tok-row{border-bottom:1px solid var(--line-soft)}
.tok-row:last-child{border-bottom:none}
.tok-k{font-size:12.5px;color:var(--ink-3)}
.tok-v{font-size:13px;text-align:right;font-variant-numeric:tabular-nums;color:var(--ink);
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tok-v.tok-w{color:var(--ink-2)}
.tok-w{color:var(--ink-3);padding-right:0}
.tok-head .tok-v{font-size:11.5px;font-weight:700;color:var(--ink-3)}
.tok-cost .tok-v{font-weight:700}
/* 표는 말풍선 안에서 가로로 넘치지 않는다.
 예전엔 overflow-x:auto 만 있어서, 칸 안의 긴 글이 줄바꿈되지 않고
 표가 말풍선 밖으로 밀려 오른쪽 칸이 잘려 보였다(신고). */
/* 표는 말풍선 안에서 가로로 넘치지 않는다.
 폭이 모자라면 칸을 짜부라뜨리지 않고(단어가 중간에 끊긴다) 표만 옆으로 민다.
 칸마다 최소 폭을 주고, 표 전체는 내용만큼 넓어진 뒤 wrap 안에서 스크롤된다. 신고: '표 우측 칸이 넘쳐서 잘 안 보인다'. */
.mdtablewrap{overflow-x:auto;-webkit-overflow-scrolling:touch;overscroll-behavior-x:contain;
  margin:8px 0;max-width:100%;min-width:0}
.mdtable{border-collapse:collapse;font-size:13.5px;line-height:1.5;
  min-width:0;width:auto;max-width:none;table-layout:auto}
.mdtable th,.mdtable td{border:1px solid var(--line);padding:7px 10px;text-align:left;vertical-align:top;
  word-break:keep-all;overflow-wrap:break-word;min-width:6.5em}
.mdtable th:first-child,.mdtable td:first-child{min-width:5em}
@media (max-width:520px){
  /* 폰에서는 표 글자를 조금 줄여 한 화면에 더 들어오게 한다. */
  .mdtable{font-size:12.5px}
  .mdtable th,.mdtable td{padding:6px 8px;min-width:5.5em}
  .mdtable th:first-child,.mdtable td:first-child{min-width:4em}
  /* 3열 이상 표는 폰에서 세로 카드로 푼다. 옆으로 밀어야 보이는 칸을 없앤다.
 칸 이름은::before 로 작은 회색 라벨을 붙인다(data-l). 사용자 결정. */
  .mdtable.stack{display:block;width:100%}
  .mdtable.stack thead{display:none}
  .mdtable.stack tbody{display:block;width:100%}
  .mdtable.stack tr{display:block;border:1px solid var(--line);border-radius:10px;
    margin:8px 0;padding:2px 0;background:var(--surface);box-sizing:border-box}
  .mdtable.stack td{display:block;border:0 !important;min-width:0 !important;
    padding:5px 12px !important;font-size:13px;line-height:1.55;
    overflow-wrap:anywhere;word-break:keep-all}
  .mdtable.stack td::before{content:attr(data-l);display:block;color:var(--ink-3,#8a8a8a);
    font-weight:600;font-size:11.5px;margin-bottom:1px}
  .mdtable.stack td:empty{display:none}
  .mdtable.stack tbody tr:nth-child(even) td{background:transparent !important}
}
.mdtable th{background:var(--surface-2);font-weight:700;color:var(--ink)}
.mdtable td{color:var(--ink-2)}
.mdtable tbody tr:nth-child(even) td{background:var(--surface-2)}
.filecard{display:inline-flex;align-items:center;gap:10px;margin:6px 0;padding:10px 14px 10px 10px;
  border:1px solid var(--line);border-radius:12px;background:var(--surface);text-decoration:none;color:var(--ink);
  max-width:100%;flex-wrap:wrap;transition:border-color .15s, box-shadow .15s}
.filecard:hover{border-color:var(--ink-3);box-shadow:var(--shadow-sm)}
.filecard .fc-ico{font-size:24px;line-height:1;flex:0 0 auto}
.filecard .fc-txt{display:flex;flex-direction:column;gap:2px;min-width:0;flex:1 1 auto}
.filecard .fc-txt b{font-size:14px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:220px}
.filecard .fc-txt i{font-style:normal;font-size:11.5px;color:var(--ink-3)}
.filecard img{display:block;flex:1 0 100%;width:100%;max-width:260px;margin-top:8px;border-radius:8px}
.bub .filecard{display:flex;width:100%}
.bub .filecard img{max-width:100%}
/* 사진은 말풍선 폭을 다 쓰고, 이름은 작은 설명으로 */
.filecard.hasimg{display:block;width:100%;padding:6px;border-radius:14px;margin:8px 0}
.filecard.hasimg .fc-ico{display:none}
.filecard.hasimg .fc-txt{display:block;padding:7px 5px 2px}
.filecard.hasimg .fc-txt b{max-width:none;font-size:12.5px;font-weight:500;color:var(--ink-3)}
.filecard.hasimg .fc-txt i{display:none}
.filecard.hasimg img{width:100%;max-width:100%;margin:0;border-radius:10px}
/* 어두운 화면에서는 경고색 면을 어둡게 눌러 눈부심을 줄인다 */
html[data-theme="dark"] #offline{background:var(--warn-bg);color:var(--warn);border:1px solid var(--line)}
@media (prefers-color-scheme:dark){
  html:not([data-theme="light"]) #offline{background:var(--warn-bg);color:var(--warn);border:1px solid var(--line)}
}
/* 보관함 */
.libgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:12px;margin-top:4px}
.libitem{display:block;border:1px solid var(--line);border-radius:12px;overflow:hidden;background:var(--surface);
  text-decoration:none;color:var(--ink);transition:border-color .15s,box-shadow .15s}
.libitem:hover{border-color:var(--ink-3);box-shadow:0 2px 10px rgba(0,0,0,.12)}
.li-thumb{height:104px;display:flex;align-items:center;justify-content:center;background:var(--surface-2);overflow:hidden}
.li-thumb img{width:100%;height:100%;object-fit:cover}
.li-ico{font-size:34px}
.li-name{font-size:13px;font-weight:600;padding:9px 10px 2px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.li-meta{font-size:11px;color:var(--ink-3);padding:0 10px 10px}
@media(max-width:430px){ .libgrid{grid-template-columns:repeat(2,1fr);gap:10px} .li-thumb{height:92px} }
/* ===== 접근성·터치 보정 (덧붙임) ===== */
/* 누르는 것은 최소 38px, 아이콘만 있는 버튼은 40px 정사각 */
.btn{min-height:38px}
.libseg button{padding:9px 16px}
.li-del{width:30px;height:30px;font-size:13px}
#menu-btn{width:38px;height:38px}
#menu-btn svg{width:20px;height:20px}
.memsec-h{min-height:34px}
/* 글자 하한: 12px 미만은 읽기 어렵다(태그·메타만 예외로 11.5px) */
/* 설정 한 줄: 이름 + 고르는 단추. 카드 셋을 한 카드 세 줄로 접었다. */
.setrow{display:flex;align-items:center;gap:10px;padding:9px 0;flex-wrap:nowrap}
.setrow+.setrow{border-top:1px solid var(--line-soft)}
.setrow-l{flex:0 0 auto;width:58px;font-size:13px;font-weight:700;color:var(--ink-2)}
.seg{display:flex;gap:4px;flex:1;min-width:0;padding:3px;border-radius:11px;background:var(--surface-2)}
.seg button{
  flex:1;min-width:0;border:0;background:none;color:var(--ink-3);
  font-family:inherit;font-size:12.5px;font-weight:700;
  padding:7px 4px;border-radius:8px;cursor:pointer;white-space:nowrap;
}
.seg button.on{background:var(--surface);color:var(--ink);box-shadow:var(--shadow-sm)}
/* 모델별 내역 */
.tok-models{margin-top:14px;padding-top:12px;border-top:1px solid var(--line-soft)}
.tok-mtitle{font-size:12px;font-weight:800;color:var(--ink-2);margin-bottom:7px}
.tok-mhead,.tok-mrow{display:grid;grid-template-columns:1fr 44px 62px 62px;gap:4px;align-items:baseline}
.tok-mhead{font-size:11px;color:var(--ink-3);padding-bottom:4px}
.tok-mhead span:not(:first-child),.tok-mnum{text-align:right}
.tok-mrow{padding:7px 0;border-top:1px solid var(--line-soft)}
.tok-mname{display:flex;flex-direction:column;gap:1px;min-width:0}
.tok-mname b{font-size:12px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.tok-mprice{font-style:normal;font-size:10.5px;color:var(--ink-3)}
.tok-mnum{font-size:12px;color:var(--ink-2);font-variant-numeric:tabular-nums}
.tok-mnote{margin-top:8px;font-size:10.5px;line-height:1.5;color:var(--ink-3)}
.tierrow{padding:10px 0}
.tierrow+.tierrow{border-top:1px solid var(--line-soft)}
.tierhead{display:flex;align-items:baseline;gap:8px;flex-wrap:wrap}
.tierhead b{font-size:13.5px}
.tierhint{font-size:11.5px;color:var(--ink-3)}
.tiersel{
  width:100%;margin-top:7px;padding:9px 10px;border-radius:10px;
  border:1px solid var(--line);background:var(--surface);color:var(--ink);
  font-family:inherit;font-size:13px;
}
.tiernow{font-size:11.5px;color:var(--ink-3);margin-top:5px}
.tiernow b{color:var(--ink-2);font-weight:600}
.tierprice{
  display:inline-block;margin-left:5px;padding:1px 6px;border-radius:6px;
  background:var(--surface-2);color:var(--ink-3);font-size:10.5px;
  font-variant-numeric:tabular-nums;
}
.setsec{display:flex;align-items:baseline;gap:8px;margin:22px 2px 9px}
.setsec:first-of-type{margin-top:6px}
.setsec-t{font-size:12.5px;font-weight:800;color:var(--ink);letter-spacing:.02em}
.setsec-s{font-size:11.5px;color:var(--ink-3)}
.idea-tag,.svc-state,.li-meta,.mtime,.daysep,.bubmodel{font-size:12px}
.memsec-h button,.acts button{font-size:12px}
/* 탭바 글자·아이콘을 조금 키워 손가락 표적과 가독성 확보 */
#tabbar button{padding:9px 0 8px;font-size:11px}

@media (hover:none){
  /* 손가락 기기: hover 로만 보이는 요소는 항상 보이게 */
  .li-del{opacity:.9}
  .acts{opacity:1!important}
}

/* ===== 터치 표적 보정 (2차) ===== */
/* 시각(.mtime)과 같은 줄에 서므로 높이를 똑같이 맞춘다.
 예전엔 단추만 min-height:34px 이라 시각과 위아래로 어긋났다. */
.acts button{padding:0 10px;font-size:12px;min-height:34px;height:34px}
.acts .mtime{height:34px}
.idea-del{width:40px;height:38px}
.idea.li .idea-del{width:40px;height:38px}
.sk-x{width:36px;height:36px}
.memrow .more{padding:8px 0;min-height:36px;font-size:12px}
.memrow .mx button{min-width:38px;min-height:34px;font-size:12px}
.lm-btn{padding:10px 14px}
.libseg button{min-height:36px}
#attach{width:38px;height:38px}
/* 보관함 삭제 단추는 손가락으로도 누를 만하게 */
.li-del{width:32px;height:32px;font-size:14px}

/* 캐시 지우기 버튼은 일반 새로고침과 아이콘이 겹쳐 보이지 않도록 색을 살짝 달리한다 */
#hardreload-btn{color:var(--ink-3)}
#hardreload-btn:hover{background:var(--warn-bg);color:var(--warn)}

/* 아주 좁은 화면: 브랜드 글자를 줄여 헤더 버튼이 눌리지 않게 한다 */
@media (max-width:380px){
  header{gap:5px}
  .brand{font-size:14.5px}
  .brand .mark{width:18px;height:18px}
  .hstat{padding:3px 7px}
}

.upd-rows{display:flex;flex-direction:column;margin:8px 0 6px}
.upd-row{display:flex;align-items:baseline;gap:10px;padding:7px 0;font-size:13.5px;line-height:1.5}
.upd-row+.upd-row{border-top:1px solid var(--line-soft)}
.upd-k{flex:0 0 auto;min-width:84px;color:var(--ink-3);font-size:13px}
.upd-v{flex:1 1 auto;min-width:0;display:flex;align-items:baseline;gap:8px;flex-wrap:wrap}
.upd-v b{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12.5px;
  background:var(--surface-2);border:1px solid var(--line-soft);padding:2px 7px;border-radius:6px;font-weight:600}
.upd-d{color:var(--ink-3);font-size:12px;white-space:nowrap}
.upd-note{color:var(--ink-3);font-size:13px;line-height:1.6;margin-top:4px}
.upd-dep{color:var(--ink-3);font-size:11.5px;line-height:1.5;margin-top:4px;opacity:.8}
/* 접근성: 기기에서 '동작 줄이기'를 켠 사용자에게는 애니메이션·전환을 없앤다(emilkowalski/skills 접근성 항목,) */
@media (prefers-reduced-motion: reduce){
  *, *::before, *::after{
    animation-duration:.001ms !important;
    animation-iteration-count:1 !important;
    transition-duration:.001ms !important;
    scroll-behavior:auto !important;
  }
}
</style>
</head>
<body>
<div id="sat-probe" aria-hidden="true" style="position:fixed;top:0;left:0;width:1px;height:env(safe-area-inset-top,0px);pointer-events:none;opacity:0"></div>
<header>
  <button id="menu-btn" aria-label="메뉴" title="메뉴">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 7h16M4 12h16M4 17h16"/></svg>
  </button>
  <div class="brand">
    <span class="mark" aria-hidden="true"><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="3.4" fill="var(--bg)"/><circle cx="12" cy="12" r="7.2" fill="none" stroke="var(--bg)" stroke-width="1.6" opacity=".55"/></svg></span>
    맥클
  </div>
  <button id="reload-btn" aria-label="새로고침" title="새로고침">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20.5 11a8.5 8.5 0 1 0-2.6 6.4"/><path d="M20.5 4.5v6.5h-6.5"/></svg>
  </button>
  <button id="hardreload-btn" aria-label="캐시 지우고 새로고침" title="캐시 지우고 새로고침">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><ellipse cx="10.5" cy="6.6" rx="5.6" ry="2.4"/><path d="M4.9 6.6v5.2c0 1.33 2.5 2.4 5.6 2.4 1.05 0 2.04-.12 2.9-.34"/><path d="M4.9 11.8v4.6c0 1.33 2.5 2.4 5.6 2.4"/><path d="M18.2 13.4a4.3 4.3 0 1 0 1.3 3.2"/><path d="M19.6 12.6v3.6h-3.6"/></svg>
  </button>
  <button id="search-btn" aria-label="대화 검색" title="대화 검색">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="11" cy="11" r="6.4"/><path d="M16 16l4.5 4.5"/></svg>
  </button>
  <div class="hstat" id="hstat"><span class="p"></span><span id="hstat-t">준비됨</span><span class="hmodel" id="hmodel" title="지금 쓰는 모델"></span></div>
</header>
<div id="fp" hidden>
  <div class="fp-card">
    <div class="fp-top" id="fp-top">
      <span class="fp-spin"></span>
      <div class="fp-t">
        <div class="fp-title" id="fp-title">일하는 중</div>
        <div class="fp-sub" id="fp-sub">생각하는 중…</div>
      </div>
      <svg class="fp-chev" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9l6 6 6-6"/></svg>
    </div>
    <div class="fp-body">
      <div class="fp-steps" id="fp-steps"></div>
      <div class="fp-hint">그동안 다른 얘기 하셔도 돼요. 여기로 바로 전해져요.</div>
      <div class="fp-acts">
        <button class="btn ghost" id="fp-goto">대화로 가기</button>
        <button class="btn ghost danger" id="fp-stop">멈추기</button>
      </div>
    </div>
  </div>
</div>

<div id="searchbar" hidden>
  <input id="q" type="search" placeholder="대화에서 찾기" autocomplete="off">
  <span id="qcount"></span>
  <button id="qclose" aria-label="닫기">닫기</button>
</div>

<div id="chatview">
  <div id="chat-thread" hidden></div>
  <div id="log"></div>
  <div id="livepeek" hidden>
    <button id="livepeek-toggle" aria-label="화면 크게 보기">
      <img id="livepeek-img" alt="지금 브라우저 화면">
      <span id="livepeek-label">지금 화면</span>
    </button>
    <div id="peekbar">
      <button id="peek-take" class="btn ghost">직접 조작</button>
      <button id="peek-resume" class="btn primary" hidden>다시 맡기기</button>
    </div>
  </div>
  <div id="composer">
    <button id="jumpbottom" aria-label="맨 아래로" title="맨 아래로" hidden>
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"
           stroke-linecap="round" stroke-linejoin="round">
        <path d="M12 4v14"/><path d="M6 12.5l6 6 6-6"/>
      </svg>
    </button>
    <div id="replychip" hidden></div>
    <div class="cbox">
      <button id="attach" aria-label="사진·파일 첨부" title="사진·파일 첨부">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21.4 11.05l-8.6 8.6a5.5 5.5 0 0 1-7.8-7.8l8.6-8.6a3.7 3.7 0 0 1 5.2 5.2l-8.6 8.6a1.85 1.85 0 0 1-2.6-2.6l7.9-7.9"/></svg>
      </button>
      <input id="file" type="file" multiple accept="image/*,.pdf,.txt,.md,.csv,.json,.doc,.docx,.xls,.xlsx,.hwp,.hwpx" aria-label="사진이나 파일 첨부" hidden>
      <textarea id="goal" rows="1" placeholder="시키고 싶은 일을 적어 주세요"></textarea>
      <button id="send" aria-label="보내기">
        <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 19V5M5 12l7-7 7 7"/></svg>
      </button>
    </div>
    <div id="attachlist" hidden></div>
  </div>
</div>

<div id="pageview" class="page"></div>

<div id="drawer" aria-hidden="true">
  <div id="drawer-bg"></div>
  <aside id="drawer-panel">
    <div class="dw-head">
      <div class="dw-title">맥클</div>
      <button id="drawer-close" aria-label="닫기">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"/></svg>
      </button>
    </div>
    <button class="dw-item" id="dw-main">
      <span class="dw-ico">💬</span><span class="dw-t">기본 채팅</span>
    </button>
    <div class="dw-sec">미니앱</div>
    <button class="dw-item" id="dw-appmake">
      <span class="dw-ico dw-plus">+</span><span class="dw-t">미니앱 만들기</span>
    </button>
    <div id="dw-apps"></div>
    <div class="dw-sec">사이드 채팅</div>
    <div id="dw-threads"></div>
    <div class="dw-foot">
      <button class="dw-new" id="dw-newthread">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 5v14M5 12h14"/></svg>
        새 사이드 채팅
      </button>
    </div>
  </aside>
</div>

<div id="appview">
  <div id="appbar">
    <button id="appback" aria-label="목록으로">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 5l-7 7 7 7"/></svg>
    </button>
    <div class="t" id="apptitle">앱</div>
    <button id="appreload" aria-label="앱 새로고침">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M20.5 11a8.5 8.5 0 1 0-2.6 6.4"/><path d="M20.5 4.5v6.5h-6.5"/></svg>
    </button>
  </div>
  <div id="appframe-wrap"><iframe id="appframe" class="appframe" title="미니앱"></iframe></div>
</div>

<nav id="tabbar">
  <button data-tab="chat" class="on">
    <span class="ico-wrap">
      <svg viewBox="0 0 24 24"><path d="M21 11.5a8.4 8.4 0 0 1-9 8.4 9.3 9.3 0 0 1-3.8-.8L3 21l1.9-5a8.2 8.2 0 0 1-.9-3.7 8.4 8.4 0 0 1 8.5-8.4 8.4 8.4 0 0 1 8.5 8.6z"/></svg>
      <span class="badge" id="chat-badge" hidden></span>
    </span>
    대화
  </button>
  <button data-tab="lib">
    <svg viewBox="0 0 24 24"><path d="M4 5.5A1.5 1.5 0 0 1 5.5 4H9v16H5.5A1.5 1.5 0 0 1 4 18.5z"/><path d="M9 4h4.5A1.5 1.5 0 0 1 15 5.5v13a1.5 1.5 0 0 1-1.5 1.5H9z"/><path d="M15 6l3.4 12.6"/></svg>
    보관함
  </button>
  <button data-tab="idea">
    <svg viewBox="0 0 24 24"><path d="M9 18h6M10 21h4"/><path d="M12 3a6 6 0 0 0-3.5 10.9c.5.4.8 1 .8 1.6v.5h5.4v-.5c0-.6.3-1.2.8-1.6A6 6 0 0 0 12 3z"/></svg>
    제안
  </button>
  <button data-tab="app">
    <svg viewBox="0 0 24 24"><rect x="3.5" y="3.5" width="7" height="7" rx="2"/><rect x="13.5" y="3.5" width="7" height="7" rx="2"/><rect x="3.5" y="13.5" width="7" height="7" rx="2"/><rect x="13.5" y="13.5" width="7" height="7" rx="2"/></svg>
    앱
  </button>
  <button data-tab="mem">
    <svg viewBox="0 0 24 24"><path d="M6 3h9l5 5v13a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z"/><path d="M14 3v6h6"/></svg>
    기억
  </button>
  <button data-tab="goal">
    <svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4.5"/><circle cx="12" cy="12" r=".6"/></svg>
    목표
  </button>
  <button data-tab="sch">
    <svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 7.5V12l3.2 2"/></svg>
    예약
  </button>
  <button data-tab="set">
    <svg viewBox="0 0 24 24"><path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2.2"/><circle cx="9" cy="17" r="2.2"/></svg>
    설정
  </button>
</nav>

<div id="offline">맥클에 연결이 끊겼어요</div>
<div id="toast"></div>

<script>
const log=document.getElementById('log'), goalEl=document.getElementById('goal'),
  sendBtn=document.getElementById('send'), chatview=document.getElementById('chatview'),
  pageview=document.getElementById('pageview'), hstat=document.getElementById('hstat'),
  hstatT=document.getElementById('hstat-t'), toastEl=document.getElementById('toast');
/* 안전 영역 보정.
   iOS 홈화면 앱은 env() 값이 0 으로 오는 경우가 있어(실측) 직접 계산한다.
   다만 위를 통째로 비우면 답답하므로 **절반만** 띄우고, 오른쪽 위만 넉넉히 비킨다. */
(function(){
  const probe=document.getElementById('sat-probe');
  const root=document.documentElement;
  const standalone=matchMedia('(display-mode: standalone)').matches ||
    navigator.standalone===true;
  const ua=navigator.userAgent||'';
  const isiOS=/iPad|iPhone|iPod/.test(ua) ||
    (navigator.platform==='MacIntel' && navigator.maxTouchPoints>1);
  let h=0;
  try{ h=probe.getBoundingClientRect().height||0; }catch(e){ h=0; }
  if(!h && (standalone||isiOS)){
    const w=Math.min(window.innerWidth,window.innerHeight);
    h = w>=390 ? 59 : (w>=375 ? 50 : 44);
  }
  // 상태 표시줄 글자 바로 아래에 붙인다(여백 최소)
  const top = h>0 ? Math.max(12, Math.round(h*0.36)) : 0;
  if(top>0) root.style.setProperty('--sat-top', top+'px');
  // 오른쪽은 상태 표시줄·플로팅 버튼을 피한다(홈화면 앱에서만)
  if(standalone && isiOS){
    const w=window.innerWidth;
    root.style.setProperty('--sarr', (w<=430 ? 74 : 20)+'px');
  }
  // ★세로 높이 보정. iOS 홈화면 앱은 100dvh 가 주소창 없는 '최대' 높이라
  // 실제 보이는 영역보다 커서, 입력창이 화면 아래로 밀리거나(펼침) 위로 뜬다.
  // visualViewport/innerHeight 로 실제 높이를 잰다.
  // ★세로 높이는 '레이아웃 뷰포트'(clientHeight)를 기준으로 잡는다.
  // 예전엔 min(innerHeight, visualViewport.height) 를 썼는데, iOS 홈화면 앱은
  // 로드 직후 visualViewport 를 잠깐 작게(예: 400) 보고한다. 그 값이 한 번 박히면
  // 화면 아래가 통째로 비어 입력창이 화면 가운데에 뜨고 왼쪽 레일도 중간에서 끊긴다
  // (실기기 신고). visualViewport 는 '키보드가 열려 입력 중일 때'만 따른다.
  const fitH=()=>{
    const de=document.documentElement;
    // ★가능한 값 중 '가장 큰' 실제 높이를 쓴다. 한 번이라도 작게 잡히면
    // 화면 아래가 비므로, 작은 값은 절대 채택하지 않는다(max).
    let vh=Math.max(de.clientHeight||0, window.innerHeight||0);
    const vv=window.visualViewport;
    const ae=document.activeElement;
    const typing=!!ae && (ae.tagName==='INPUT'||ae.tagName==='TEXTAREA'||ae.isContentEditable);
    const kb = !!(typing && vv && vv.height && vh && vv.height < vh-120);
    if(kb) vh=vv.height;
    if(vh>200) root.style.setProperty('--vh', Math.round(vh)+'px');
    // 키보드가 열려 시야가 스크롤됐으면 그만큼 body 를 내린다.
    const off = kb ? Math.max(0, Math.round(vv.offsetTop||0)) : 0;
    root.style.setProperty('--vvt', off+'px');
    document.body.classList.toggle('kbopen', off>0);
    // iOS 가 문서를 밀어 올렸으면 되돌린다(입력창이 위로 튀는 원인).
    if(kb && (window.scrollY||0)!==0) window.scrollTo(0,0);
  };
  // '캐시 지우고 새로고침'이 붙인 ?fresh= 표식은 한 번 쓰고 지운다(주소를 깨끗하게)
  try{
    const u=new URL(location.href);
    if(u.searchParams.has('fresh')){
      u.searchParams.delete('fresh');
      history.replaceState(null,'',u.pathname+(u.searchParams.toString()?'?'+u.searchParams:'')+u.hash);
    }
  }catch(e){}
  // 로드 직후엔 브라우저가 뷰포트를 몇 번 더 정리한다. 몇 차례 다시 잰다.
  fitH(); requestAnimationFrame(fitH);
  setTimeout(fitH,120); setTimeout(fitH,400); setTimeout(fitH,1200);
  addEventListener('resize', fitH);
  addEventListener('orientationchange', ()=>{ fitH(); setTimeout(fitH,120); setTimeout(fitH,420); });
  addEventListener('pageshow', ()=>setTimeout(fitH,60));
  document.addEventListener('visibilitychange', ()=>{ if(!document.hidden) setTimeout(fitH,80); });
  if(window.visualViewport){
    window.visualViewport.addEventListener('resize', fitH);
    window.visualViewport.addEventListener('scroll', fitH);
  }
  // ?diag=1 이면 화면 값이 그대로 보이게 한다(실기기 확인용)
  if(/[?&#]diag/.test(location.href)){
    const d=document.createElement('div');
    d.style.cssText='position:fixed;left:6px;top:6px;z-index:9999;background:#000c;color:#0f0;font:11px/1.45 monospace;padding:6px 8px;border-radius:8px;white-space:pre;pointer-events:none';
    const paint=()=>{const vv=window.visualViewport||{};
      d.textContent='iw='+innerWidth+' ih='+innerHeight
        +'\ndoc='+document.documentElement.clientWidth+'x'+document.documentElement.clientHeight
        +'\nvv='+Math.round(vv.width||0)+'x'+Math.round(vv.height||0)+' top='+Math.round(vv.offsetTop||0)
        +'\n--vh='+getComputedStyle(document.documentElement).getPropertyValue('--vh').trim()
        +'\ndpr='+devicePixelRatio+' sa='+(getComputedStyle(document.documentElement).getPropertyValue('--sat-top').trim()||'-');
    };
    paint(); document.body.appendChild(d);
    addEventListener('resize',()=>setTimeout(paint,80));
  }
})();

let busy=false, curJob=null, stream=null, toastTimer=null, jobWatch=null, lastUserText='';

function el(t,c,h){const e=document.createElement(t);if(c)e.className=c;if(h!=null)e.innerHTML=h;return e;}
/* HTML 이스케이프. 큰따옴표·홑따옴표까지 막는다.
 예전엔 & < > 만 바꿔서, 지시문에 " 가 들어간 예약을 '고치기'로 열면
 value="..." 속성이 거기서 끊겨 내용이 조용히 잘렸다. */
function esc(s){return String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function fileExt(n){
  const m=String(n||'').match(/\.([a-z0-9]+)$/i); return m?m[1].toLowerCase():'';
}
function fileIcon(ext){
  return ({pdf:'📕',docx:'📘',doc:'📘',xlsx:'📗',xls:'📗',csv:'📗',
           pptx:'📙',ppt:'📙',md:'📄',txt:'📄',
           png:'🖼️',jpg:'🖼️',jpeg:'🖼️',gif:'🖼️',webp:'🖼️'})[ext] || '📎';
}
/* 서버가 만든 파일을 말풍선 안 카드로 그린다. [[file:파일이름|보이는이름]] */
function fileCard(name, label){
  const ext=fileExt(name);
  const href='/out/'+encodeURIComponent(name);
  const isImg=['png','jpg','jpeg','gif','webp'].includes(ext);
  const a=document.createElement('a');
  a.className='filecard'+(isImg?' hasimg':''); a.href=href; a.target='_blank'; a.rel='noopener';
  a.innerHTML='<span class="fc-ico">'+fileIcon(ext)+'</span>'+
              '<span class="fc-txt"><b>'+esc(label||name)+'</b>'+
              '<i>'+esc(ext.toUpperCase()||'파일')+' · 내려받기</i></span>';
  if(isImg){
    const im=document.createElement('img');
    im.src=href; im.alt=label||name; im.loading='lazy';
    // 사진은 위에 크게, 이름은 아래에 작게 (QR 코드를 폰으로 바로 스캔할 수 있게)
    a.insertBefore(im, a.querySelector('.fc-txt'));
  }
  return a;
}
/* 본문에 남은 [[file:...]] 자리를 실제 파일 카드로 바꾼다(텍스트 노드를 직접 훑는다). */
function fillFileCards(root){
  const re=/\[\[file:([^|\]]+)(?:\|([^\]]*))?\]\]/g;
  const walker=document.createTreeWalker(root, NodeFilter.SHOW_TEXT, null);
  const targets=[]; let n;
  while((n=walker.nextNode())){
    if(n.nodeValue && n.nodeValue.indexOf('[[file:')>=0) targets.push(n);
  }
  for(const tn of targets){
    const txt=tn.nodeValue; let m, last=0, hit=false;
    const frag=document.createDocumentFragment(); re.lastIndex=0;
    while((m=re.exec(txt))){
      hit=true;
      if(m.index>last) frag.appendChild(document.createTextNode(txt.slice(last,m.index)));
      frag.appendChild(fileCard(m[1], m[2]||m[1]));
      last=m.index+m[0].length;
    }
    if(!hit) continue;
    if(last<txt.length) frag.appendChild(document.createTextNode(txt.slice(last)));
    tn.parentNode.replaceChild(frag, tn);
  }
}
function inlineMd(x){
  return x
    .replace(/`([^`]+)`/g,'<code>$1</code>')
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g,'<a href="$2" target="_blank" rel="noopener">$1</a>')
    .replace(/\*\*(.+?)\*\*/g,'<b>$1</b>')
    // 모델이 표 칸·문장에 <br> 을 섞어 쓴다. esc() 뒤라 &lt;br&gt; 로 들어오므로
    // 여기서 되돌린다. 안 하면 태그가 글자로 보인다(신고).
    .replace(/&lt;br\s*\/?&gt;/gi,'<br>');
}
function fmt(t){
  let s=esc(t||'');
  // 코드 블록은 먼저 떼어 둔다(안쪽은 건드리지 않는다)
  const codes=[];
  s=s.replace(/```[a-zA-Z]*\n([\s\S]*?)```/g,(m,body)=>{
    codes.push(body.replace(/\n$/,''));
    return '\u0000CODE'+(codes.length-1)+'\u0000';
  });
  const lines=s.split('\n');
  let out=[], buf=[], obuf=[];
  // 번호 목록은 글 전체에서 이어 센다. 모델이 문단마다 '1.'부터 다시 쓰기 때문에
  // 그 숫자를 그대로 믿으면 '1. 1. 1.' 이 된다.
  let numSeq=0, obufStart=1;
  const flush=()=>{
    if(buf.length){ out.push('<ul class="mdl">'+buf.map(x=>'<li>'+inlineMd(x)+'</li>').join('')+'</ul>'); buf=[]; }
    if(obuf.length){
      out.push('<ol class="mdl"'+(obufStart>1?' start="'+obufStart+'"':'')+'>'+
        obuf.map(x=>'<li>'+inlineMd(x)+'</li>').join('')+'</ol>');
      obuf=[];
    }
  };
  let qbuf=[];
  const flushq=()=>{
    if(qbuf.length){ out.push('<blockquote>'+qbuf.map(x=>inlineMd(x)).join('<br>')+'</blockquote>'); qbuf=[]; }
  };
  // GFM 표: | a | b | 형태. 구분줄(|---|)이 있으면 첫 줄이 머리.
  let tbuf=[], tSep=false;
  const flushT=()=>{
    if(!tbuf.length){ tbuf=[]; tSep=false; return; }
    const head=tSep?tbuf[0]:null;
    const body=tSep?tbuf.slice(1):tbuf;
    // 3열 이상이면 폰에서 세로 카드로 푼다(2열은 표가 더 읽기 좋아 그대로 둔다).
    const wide = !!(head && head.length>=3);
    const plain = (c)=>String(c).replace(/\*\*/g,'').replace(/`/g,'').trim();
    let h='<div class="mdtablewrap"><table class="mdtable'+(wide?' stack':'')+'">';
    if(head) h+='<thead><tr>'+head.map(c=>'<th>'+inlineMd(c)+'</th>').join('')+'</tr></thead>';
    h+='<tbody>'+body.map(r=>'<tr>'+r.map((c,i)=>{
      const lab=(wide && head && head[i]) ? ' data-l="'+esc(plain(head[i]))+'"' : '';
      return '<td'+lab+'>'+inlineMd(c)+'</td>';
    }).join('')+'</tr>').join('')+'</tbody></table></div>';
    out.push(h); tbuf=[]; tSep=false;
  };
  lines.forEach(ln=>{
    let m;
    // GFM 표 줄
    if(/^\s*\|.*\|\s*$/.test(ln)){
      flush(); flushq();
      const cells=ln.trim().replace(/^\|/,'').replace(/\|$/,'').split('|').map(c=>c.trim());
      if(cells.length && cells.every(c=>/^:?-{1,}:?$/.test(c))){ if(tbuf.length) tSep=true; return; }
      tbuf.push(cells); return;
    }
    if(tbuf.length) flushT();
    // esc() 를 먼저 하므로 '>' 는 '&gt;' 로 들어온다. 둘 다 받는다.
    if(m=ln.match(/^\s*(?:>|&gt;)\s?(.*)$/)){ flush(); qbuf.push(m[1]); return; }
    if(qbuf.length) flushq();
    if(m=ln.match(/^\s*[-•*]\s+(.*)$/)){ if(obuf.length) flush(); buf.push(m[1]); return; }
    if(m=ln.match(/^\s*\d+[.)]\s+(.*)$/)){
      if(buf.length) flush();
      numSeq++;
      if(!obuf.length) obufStart=numSeq;
      obuf.push(m[1]); return;
    }
    if(m=ln.match(/^\s*#{1,4}\s+(.*)$/)){
      flush(); numSeq=0;   // 소제목이 나오면 번호를 새로 센다
      out.push('<div class="mdh">'+inlineMd(m[1])+'</div>'); return;
    }
    flush(); out.push(inlineMd(ln));
  });
  flush(); flushq(); flushT();
  let html=out.join('\n');
  // 코드 블록을 먼저 되살린 뒤, 블록 태그에 붙은 줄바꿈을 지운다.
  // (.bub 는 pre-wrap 이라 블록 사이 줄바꿈이 빈 줄처럼 벌어진다)
  html=html.replace(/\u0000CODE(\d+)\u0000/g,(m,i)=>'<pre><code>'+esc(codes[+i])+'</code></pre>');
  const BLK='(?:ul|ol|blockquote|pre|div class="mdh"|div class="mdtablewrap")';
  html=html.replace(new RegExp('\\n(?=<'+BLK+')','g'),'');
  html=html.replace(new RegExp('(</'+BLK+'>)\\n','g'),'$1');
  html=html.replace(/\n{3,}/g,'\n\n');
  return html;
}
function dayLabel(ts){
  if(!ts) return '';
  const d=new Date(ts*1000);
  const now=new Date();
  const same=(a,b)=>a.getFullYear()===b.getFullYear()&&a.getMonth()===b.getMonth()&&a.getDate()===b.getDate();
  if(same(d,now)) return '오늘';
  const y=new Date(now); y.setDate(now.getDate()-1);
  if(same(d,y)) return '어제';
  return d.getFullYear()+'. '+(d.getMonth()+1)+'. '+d.getDate()+'.';
}
function nearBottom(){ return log.scrollHeight-log.scrollTop-log.clientHeight < 120; }
/* 프로그램으로 위치를 옮길 때는 부드러운 스크롤을 잠깐 끈다.
   #log 에 scroll-behavior:smooth 가 걸려 있어서, 대화를 다시 그릴 때마다
   맨 위(0)에서 맨 아래까지 화면이 훑고 내려가는 게 보인다. */
function jumpScroll(top){
  const prev=log.style.scrollBehavior;
  log.style.scrollBehavior='auto';
  log.scrollTop=top;
  // 이미지·카드가 늦게 자리 잡으면 높이가 바뀌어 위치가 밀린다. 두 프레임 더 맞춘다.
  requestAnimationFrame(()=>{
    log.scrollTop=top;
    requestAnimationFrame(()=>{
      log.scrollTop=top;
      log.style.scrollBehavior=prev||'';
    });
  });
}
function scrollDown(force){ if(force||nearBottom()) jumpScroll(log.scrollHeight); }

/* ---------- 읽던 자리 기억 ----------
   폰에서 다른 앱에 갔다 오면 iOS 가 페이지를 아예 새로 띄우기도 한다.
   그때는 메모리에 있던 위치가 사라지므로 localStorage 에 남겨 둔다. */
const LOGTOP_KEY='maccle.logtop';
let logTopSaveT=0;
let lastScrollTs=0;
function saveLogTop(force){
  if(!log) return;
  const now=Date.now();
  if(!force && now-logTopSaveT<400) return;
  logTopSaveT=now;
  try{
    /* ★위치는 '맨 위에서 몇 px'이 아니라 '바닥에서 몇 px'로 남긴다.
       사진·카드가 늦게 붙어 높이가 커져도 같은 자리에 서기 때문이다. */
    localStorage.setItem(LOGTOP_KEY, JSON.stringify({
      fromBottom: Math.max(0, log.scrollHeight-log.clientHeight-log.scrollTop),
      top:log.scrollTop, bottom:nearBottom(),
      atTop: log.scrollTop<=4, ts:now
    }));
  }catch(e){}
}
function readLogTop(){
  try{
    const v=JSON.parse(localStorage.getItem(LOGTOP_KEY)||'null');
    if(!v) return null;
    if(typeof v.fromBottom!=='number' && typeof v.top!=='number') return null;
    if(Date.now()-(v.ts||0) > 24*3600*1000) return null;
    return v;
  }catch(e){ return null; }
}
/* ★돌아왔을 때 '쭉 올라간 옛 대화'가 보이던 문제(신고).
 저장해 둔 자리를 무조건 믿으면, 오래전에 위로 올려 읽던 위치나
 메시지 수가 달라진 시점의 fromBottom 이 엉뚱한 곳에 앉힌다.
 복원은 '최근 3분 안에, 일부러 올려 읽던 자리'일 때만 한다.
 그 밖에는 늘 마지막 대화(바닥)로 간다. */
const RESTORE_MAX_AGE = 3*60*1000;
function restorableTop(){
  const v=readLogTop();
  if(!v) return null;
  if(v.bottom) return null;                       // 바닥을 보고 있었다 → 바닥으로
  if(v.atTop) return null;                        // 맨 위였다 → 굳이 옛 자리로
  if(Date.now()-(v.ts||0) > RESTORE_MAX_AGE) return null;
  return v;
}

/* ★저장한 자리로 되돌린다.
   한 번만 옮기면 안 된다. 새로 뜬 페이지는 대화를 다 그리기 전이라 높이가 작고,
   그때 옮기면 브라우저가 위쪽으로 잘라 버린다. 그래서 몇 초 동안 계속 맞춘다. */
let logRestoreTimer=null;
function cancelRestore(){
  if(logRestoreTimer){ clearInterval(logRestoreTimer); logRestoreTimer=null; }
}
function applyLogTop(v){
  if(!log || !v) return;
  let target;
  if(v.bottom) target=log.scrollHeight;
  else if(typeof v.fromBottom==='number')
    target=log.scrollHeight-log.clientHeight-v.fromBottom;
  else target=v.top;
  jumpScroll(Math.max(0,target));
}
/* ★돌아왔을 때 scrollTop 이 이미 0 으로 리셋돼 있는 경우가 있다.
   (iOS 가 화면을 되살리며 스크롤만 잃는 경우) 그때 0 을 믿으면 맨 위로 간다.
   저장해 둔 값이 '맨 위가 아니었다'고 말하면 그쪽을 믿는다. */
function lostPosition(){
  if(!log) return null;
  if(log.scrollTop>4) return null;
  return restorableTop();
}
function restoreLogTop(ms){
  const v=restorableTop();
  if(!v){ scrollDown(true); return; }
  const until=Date.now()+(ms||2600);
  if(logRestoreTimer){ clearInterval(logRestoreTimer); logRestoreTimer=null; }
  const step=()=>{
    applyLogTop(v);
    if(Date.now()>until){
      cancelRestore();
      if(typeof syncJumpBtn==='function') syncJumpBtn();
    }
  };
  step();
  logRestoreTimer=setInterval(step,150);
}
let wantFocus=false;   // 다른 탭에서 넘어왔을 때 '새 카드 자리'로 정확히 앉히라는 표식
// 한 줄을 화면 위쪽(머리글 바로 아래)에 앉힌다. 카드가 길어도 처음부터 보인다.
let lastFocusTs=0;   // 방금 초점을 옮겼는지(곧이어 바닥으로 내리는 이동을 막는다)
function focusRow(row){
  if(!row) return;
  lastFocusTs=Date.now();
  // 카드가 대화의 마지막 항목이면 스크롤이 바닥에 붙어 화면 아래로 밀린다.
  // 아래에 빈 여백을 확보해 카드가 머리글 바로 아래에 오게 한다.
  try{
    let pad=document.getElementById('logpad');
    const need=log.clientHeight-(row.offsetHeight||0)-28;
    if(need>0){
      if(!pad){ pad=el('div'); pad.id='logpad'; log.appendChild(pad); }
      pad.style.height=need+'px';
    } else if(pad){ pad.remove(); }
  }catch(e){}
  const d=row.getBoundingClientRect().top-log.getBoundingClientRect().top;
  jumpScroll(Math.max(0, log.scrollTop+d-12));
}
function focusLast(){
  const rows=[...log.querySelectorAll('.row.ai')];
  const last=rows[rows.length-1];
  if(last){ wantFocus=false; focusRow(last); }
}
function toast(msg){
  toastEl.textContent=msg; toastEl.classList.add('on');
  clearTimeout(toastTimer); toastTimer=setTimeout(()=>toastEl.classList.remove('on'),2200);
}
let CURMODEL='';
function shortModel(n){
  if(!n) return '';
  return n.replace(/^gemini-/,'')
          .replace(/-preview$/,'')
          .replace(/:.*$/,'')
          .replace(/-a\d+b(-it)?(-qat)?$/i,'')
          .replace(/-flash-lite$/i,'-lite');
}
function setModelChip(name,isLocal){
  const el2=document.getElementById('hmodel');
  if(!el2) return;
  CURMODEL=name||'';
  if(!name){ el2.textContent=''; el2.style.display='none';
    const _h0=document.getElementById('hstat'); if(_h0) _h0.classList.remove('has-model');
    return; }
  el2.style.display='';
  el2.textContent=shortModel(name);
  el2.classList.toggle('local', !!isLocal);
  const _hs=document.getElementById('hstat');
  if(_hs) _hs.classList.toggle('has-model', !!name);
  el2.title=(isLocal?'로컬 LLM · ':'API · ')+name;
}
let ENGINE_MODEL={name:'',local:false};
function loadModelChip(){
  fetch('/api/engine').then(r=>r.json()).then(d=>{
    const e=d.engine||{};
    ENGINE_MODEL={name:(e.mode==='local'?e.model:e.apiModel)||'', local:e.mode==='local'};
    // 작업이 도는 중이면 그 작업의 모델을 그대로 둔다(설정값으로 덮지 않는다)
    if(!RUNMODEL) setModelChip(ENGINE_MODEL.name, ENGINE_MODEL.local);
  }).catch(()=>{});
}
/* 예약은 예약마다 모델이 다를 수 있다. 작업이 도는 동안 헤더에는
   설정값이 아니라 '실제로 도는 모델'을 보여 준다. */
let RUNMODEL='';
function setRunModel(name){
  if((name||'')===RUNMODEL) return;
  RUNMODEL=name||'';
  if(RUNMODEL){
    const local=!/^gemini-/.test(RUNMODEL);
    setModelChip(RUNMODEL, local);
  }else{
    // 작업이 끝나면 늘 설정값으로 돌아온다. 설정을 아직 못 받았으면 받아 온다.
    if(ENGINE_MODEL.name) setModelChip(ENGINE_MODEL.name, ENGINE_MODEL.local);
    else loadModelChip();
  }
}
function setStat(mode,text){
  // ★className 을 통째로 덮으면 has-model 이 사라진다. 그러면 좁은 화면에서
  // 상태 글자와 모델명이 같이 보이며 모델명이 '3....' 로 잘린다(신고).
  hstat.className='hstat'+(mode?' '+mode:'')+(CURMODEL?' has-model':'');
  hstatT.textContent=text;
}

function hhmm(ts){
  if(!ts) return '';
  const d=new Date(ts*1000);
  const h=d.getHours(), m=String(d.getMinutes()).padStart(2,'0');
  return (h<12?'오전 ':'오후 ')+(h%12===0?12:(h%12))+':'+m;
}
/* ---------- 복사 ----------
   이 콘솔은 http 주소라서 navigator.clipboard 가 아예 없거나 막힌다(보안 컨텍스트 아님).
   예전엔 실패해도 '복사됨'만 띄워서 붙여넣기가 안 됐다. 순서대로 시도하고,
   전부 실패하면 직접 고를 수 있는 칸을 띄운다. */
function copyText(txt){
  txt = txt == null ? '' : String(txt);
  /* 순서가 중요하다.
     ① execCommand 는 **누른 그 순간(사용자 제스처 안)** 에 동기로 불러야 iOS 가 허락한다.
     ② navigator.clipboard 는 https 에서만 있고, 권한이 없으면 조용히 실패한다.
     ③ 둘 다 안 되면 직접 골라 복사하는 창을 띄운다. */
  if(copyByExec(txt)) return Promise.resolve(true);
  if(navigator.clipboard && navigator.clipboard.writeText && window.isSecureContext){
    return navigator.clipboard.writeText(txt)
      .then(()=>true)
      .catch(()=>{ showCopySheet(txt); return false; });
  }
  showCopySheet(txt);
  return Promise.resolve(false);
}
function copyByExec(txt){
  /* iOS 사파리는 조건이 까다롭다.
     - readonly 면 선택이 막혀 복사가 빈 값으로 된다
     - 화면 밖(z-index:-1, top:-9999px)에 두면 복사가 안 된다
     - 폰트가 16px 미만이면 확대되며 선택이 풀린다
     그래서 '화면 안에, 투명하게, 읽기전용 아님'으로 둔다. */
  let ta=null;
  try{
    ta=document.createElement('textarea');
    ta.value=txt;
    ta.setAttribute('autocapitalize','off');
    ta.setAttribute('autocomplete','off');
    ta.setAttribute('spellcheck','false');
    // iOS 에서 복사용 칸을 골라도 키보드가 올라오지 않게
    ta.setAttribute('inputmode','none');
    ta.style.cssText='position:fixed;left:0;top:0;width:1px;height:1px;padding:0;margin:0;'+
      'border:0;outline:0;opacity:0.01;font-size:16px;line-height:1;'+
      '-webkit-user-select:text;user-select:text;z-index:2147483647';
    document.body.appendChild(ta);
    const sel=getSelection(); const saved=(sel&&sel.rangeCount)?sel.getRangeAt(0):null;
    ta.focus({preventScroll:true});
    ta.select();
    try{ ta.setSelectionRange(0, ta.value.length); }catch(e){}
    try{ ta.setSelectionRange(0, 999999); }catch(e){}
    let ok=false;
    try{ ok=document.execCommand('copy'); }catch(e){ ok=false; }
    if(saved && sel){ try{ sel.removeAllRanges(); sel.addRange(saved); }catch(e){} }
    try{ ta.blur(); }catch(e){}
    ta.remove(); ta=null;
    return !!ok;
  }catch(e){
    if(ta) ta.remove();
    return false;
  }
}
function showCopySheet(txt){
  document.querySelectorAll('.copysheet').forEach(n=>n.remove());
  const wrap=el('div','msgsheet copysheet');
  const bg=el('div','ms-bg'); bg.onclick=()=>wrap.remove();
  const sheet=el('div','ms-panel');
  sheet.appendChild(el('div','cs-title','이 글을 길게 눌러 골라 복사해 주세요'));
  const ta=document.createElement('textarea');
  ta.className='cs-text'; ta.value=txt; ta.readOnly=false;
  sheet.appendChild(ta);
  const row=el('div','cs-row');
  const sel=el('button','btn primary','전체 선택');
  sel.onclick=()=>{ ta.focus(); ta.select(); ta.setSelectionRange(0,ta.value.length); };
  const close=el('button','btn','닫기');
  close.onclick=()=>wrap.remove();
  row.appendChild(sel); row.appendChild(close);
  sheet.appendChild(row);
  wrap.appendChild(bg); wrap.appendChild(sheet);
  document.body.appendChild(wrap);
  setTimeout(()=>{ ta.focus(); ta.select(); }, 80);
}

const TIER_NAME={local:'로컬',nano:'나노',lite:'경량',main:'주력',pro:'고난도'};
function modelLabel(n, tier){
  if(!n) return '';
  const m=String(n);
  let base;
  if(/gemma/i.test(m)) base='로컬 · gemma 26B';
  else if(/hydrogen/.test(m)) base='Gemini 4 Hydrogen';
  else if(/gemini-3\.8/.test(m)) base='Gemini 3.8 Flash';
  else if(/3\.1-flash-lite/.test(m)) base='Gemini 3.1 Flash Lite';
  else if(/3\.5-flash-lite/.test(m)) base='Gemini 3.5 Flash Lite';
  else if(/flash-lite/i.test(m)) base='Gemini Flash Lite';
  else if(/gemini/i.test(m)) base='Gemini';
  else base=shortModel(m);
  // 어느 계층으로 골랐는지 앞에 붙인다. '나노'처럼 한눈에 보이게.
  const t=TIER_NAME[tier];
  return t ? (t+' · '+base) : base;
}
function elapsedLabel(sec){
  const n=Number(sec);
  if(!isFinite(n) || n<=0) return '';
  if(n<60) return Math.max(1,Math.round(n))+'초';
  const m=Math.floor(n/60), r=Math.round(n%60);
  if(m<60) return r? (m+'분 '+r+'초') : (m+'분');
  const h=Math.floor(m/60);
  return h+'시간 '+(m%60)+'분';
}
function bubble(role,text,ts,model,elapsed,tier){
  const r=el('div','row '+(role==='user'?'me':role==='sys'?'sys':'ai'));
  r.dataset.ts=ts||''; r.dataset.role=role;
  const b=el('div','bub'); b.innerHTML=fmt(text); fillFileCards(b);
  const col=el('div','msgcol'); col.appendChild(b);
  // 어떤 모델이 답했는지 말풍선 아래에 작게 남긴다
  if(role!=='user' && model){
    const took=elapsedLabel(elapsed);
    const mm=el('div','bubmodel', '🧠 '+modelLabel(model,tier));
    if(took) mm.appendChild(el('span','took',' · ⏱ '+took));
    col.appendChild(mm);
  }
  r.appendChild(col);
  const t=hhmm(ts);
  if(role!=='sys'){
    const acts=el('div','acts');
    const cp=el('button',null,'복사');
    cp.onclick=async ()=>{
      const ok=await copyText(b.innerText);
      if(ok){
        cp.textContent='복사됨';
        setTimeout(()=>cp.textContent='복사',1400);
        toast('복사했어요');
      }
    };
    if(t) acts.appendChild(el('span','mtime',esc(t)));
    acts.appendChild(cp);
    if(role!=='user'){
      const rt=el('button',null,'다시 시도');
      rt.onclick=()=>{
        if(busy){toast('지금 하던 일이 끝나면 다시 할 수 있어요');return;}
        // '다시 시도'는 **이 답변 바로 앞의 내 말**을 다시 보낸다.
        // 예전엔 대화의 마지막 사용자 말을 보내서, 옛 답변에서 누르면
        // 엉뚱한 말이 다시 나갔다.
        let node=r.previousElementSibling, mine=null;
        while(node){
          if(node.classList && node.classList.contains('row') &&
             node.dataset && node.dataset.role==='user'){
            const bb=node.querySelector('.bub'); if(bb){mine=bb;break;}
          }
          node=node.previousElementSibling;
        }
        if(!mine){ const prev=[...log.querySelectorAll('.row.me .bub')].pop(); mine=prev; }
        if(!mine){toast('다시 보낼 말이 없어요');return;}
        goalEl.value=mine.innerText; goalEl.dispatchEvent(new Event('input'));
        send();
      };
      acts.appendChild(rt);
    }
    col.appendChild(acts);
  }
  if(role!=='sys'){
    const rx=el('div','reactslot'); rx.dataset.ts=String(ts||'');
    const saved=reactionOf(ts); if(saved){ rx.textContent=saved; rx.classList.add('on'); }
    col.appendChild(rx);
  }
  if(role!=='sys') attachMsgGestures(r,b);
  log.appendChild(r);
  scrollDown(); return r;
}

/* ---------- 말풍선 제스처: 왼쪽으로 밀면 메뉴, 길게 누르면 이모지 ---------- */
function reactionOf(ts){
  try{
    const all=JSON.parse(localStorage.getItem('maccle.reactions')||'{}');
    return all[String(ts||'')]||'';
  }catch(e){ return ''; }
}
function setReaction(ts,emo){
  let all={};
  try{ all=JSON.parse(localStorage.getItem('maccle.reactions')||'{}'); }catch(e){ all={}; }
  const k=String(ts||'');
  if(!emo) delete all[k]; else all[k]=emo;
  try{ localStorage.setItem('maccle.reactions',JSON.stringify(all)); }catch(e){}
  document.querySelectorAll('.reactslot').forEach(n=>{
    if(n.dataset.ts===k){
      n.textContent=emo||''; n.classList.toggle('on',!!emo);
    }
  });
}
const EMOJI=['👍','❤️','😂','🎉','😮','🙏','🔥','👀'];
function emojiBar(row){
  const old=document.querySelector('.emojibar'); if(old) old.remove();
  const bar=el('div','emojibar');
  EMOJI.forEach(e=>{
    const b=el('button',null,e);
    b.onclick=(ev)=>{ ev.stopPropagation(); setReaction(row.dataset.ts,e); bar.remove(); toast('남겼어요'); };
    bar.appendChild(b);
  });
  const ts=row.dataset.ts;
  if(reactionOf(ts)){
    const x=el('button','emo-x','지우기');
    x.onclick=(ev)=>{ ev.stopPropagation(); setReaction(ts,''); bar.remove(); };
    bar.appendChild(x);
  }
  row.appendChild(bar);
  setTimeout(()=>{ const off=(ev)=>{ if(!bar.contains(ev.target)){ bar.remove(); document.removeEventListener('pointerdown',off);} };
    document.addEventListener('pointerdown',off); }, 60);
}
function attachMsgGestures(row,b){
  let sx=0, sy=0, moved=false, dragging=false, lp=null, pid=null;
  const clear=()=>{ if(lp){ clearTimeout(lp); lp=null; } };
  row.addEventListener('pointerdown',(ev)=>{
    if(ev.button!==undefined && ev.button>0) return;
    // 말풍선 안의 단추·링크를 누를 때는 제스처를 시작하지 않는다
    if(ev.target.closest('button,a,input,textarea,.steps')) return;
    pid=ev.pointerId; sx=ev.clientX; sy=ev.clientY; moved=false; dragging=false;
    clear();
    lp=setTimeout(()=>{ lp=null; if(!moved){ emojiBar(row); if(navigator.vibrate) navigator.vibrate(12); } }, 500);
  });
  row.addEventListener('pointermove',(ev)=>{
    if(pid===null || ev.pointerId!==pid) return;
    const dx=ev.clientX-sx, dy=ev.clientY-sy;
    if(Math.abs(dx)>7||Math.abs(dy)>7){ moved=true; clear(); }
    if(dx<-14 && Math.abs(dx)>Math.abs(dy)*1.2){
      dragging=true;
      row.style.transition='none';
      row.style.transform='translateX('+Math.max(-72,dx*0.7)+'px)';
    }
  });
  const finish=(ev)=>{
    if(pid===null) return;
    clear();
    const dx=(ev.clientX||sx)-sx;
    row.style.transition='transform .18s';
    row.style.transform='';
    const wasDrag=dragging; dragging=false; pid=null;
    if(wasDrag && dx<-52){ openMsgSheet(row,b); if(navigator.vibrate) navigator.vibrate(10); }
  };
  row.addEventListener('pointerup',finish);
  row.addEventListener('pointercancel',finish);
  row.addEventListener('contextmenu',(ev)=>{ ev.preventDefault(); emojiBar(row); });
}

/* ---------- 답장 대상 ---------- */
let replyTo=null;
function setReplyTo(row,b){
  replyTo={text:(b.innerText||'').slice(0,140), role:row.dataset.role};
  renderReplyChip();
  if(goalEl) goalEl.focus();
}
function clearReplyTo(){ replyTo=null; renderReplyChip(); }
function renderReplyChip(){
  const host=document.getElementById('replychip');
  if(!host) return;
  if(!replyTo){ host.hidden=true; host.innerHTML=''; return; }
  host.hidden=false;
  host.innerHTML='<div class="rc-bar"><div class="rc-t"><b>'+
    (replyTo.role==='user'?'내 말':'맥클')+'</b>'+esc(replyTo.text)+'</div>'+
    '<button id="rc-x" aria-label="답장 취소">✕</button></div>';
  document.getElementById('rc-x').onclick=clearReplyTo;
}

function openMsgSheet(row,b){
  document.querySelectorAll('.msgsheet').forEach(n=>n.remove());
  const wrap=el('div','msgsheet');
  const bg=el('div','ms-bg'); bg.onclick=()=>wrap.remove();
  const sheet=el('div','ms-panel');
  const quote=el('div','ms-quote', (b.innerText||'').slice(0,90));
  sheet.appendChild(quote);
  const mk=(label,fn,cls)=>{
    const x=el('button','ms-item'+(cls?(' '+cls):''),label);
    x.onclick=()=>{ wrap.remove(); fn(); };
    sheet.appendChild(x);
  };
  mk('💬 이 말에 답장',()=>setReplyTo(row,b));
  if(row.dataset.role!=='user'){
    mk('🔁 이 답 이어서 시키기',()=>{
      goalEl.value='앞선 답을 이어서: '; goalEl.dispatchEvent(new Event('input'));
      setReplyTo(row,b); goalEl.focus();
    });
  } else {
    mk('🔁 이걸 다시 시키기',()=>{
      goalEl.value=b.innerText; goalEl.dispatchEvent(new Event('input')); send();
    });
  }
  mk('😀 이모지 남기기',()=>emojiBar(row));
  mk('📋 복사',async ()=>{
    const ok=await copyText(b.innerText);
    if(ok) toast('복사했어요');
  });
  const cancel=el('button','ms-item ms-cancel','닫기'); cancel.onclick=()=>wrap.remove();
  sheet.appendChild(cancel);
  wrap.appendChild(bg); wrap.appendChild(sheet);
  document.body.appendChild(wrap);
}

/* ---------- 대화 복원 ---------- */
const SUGGEST=[
  {t:'오늘 우리 동네 날씨 알려줘', i:'☀️', s:'바로 확인'},
  {t:'신청 들어온 거 확인해줘', i:'📋', s:'늘 하던 확인'},
  {t:'유튜브에서 요즘 뜨는 영상 3개 찾아줘', i:'▶️', s:'찾아보기'},
  {t:'매일 아침 8시에 날씨 알려줘', i:'⏰', s:'예약 걸기'}
];
function nextBubble(nxt){
  const nr=el('div','row ai'); const nb=el('div','bub next');
  nb.innerHTML='<div class="nx-t">이어서 할 만한 것</div>'+fmt(nxt)+
    '<button class="nx-go">이걸로 할게요</button>';
  const go=nb.querySelector('.nx-go');
  go.onclick=()=>{
    // 제안은 맥클이 한 말이므로 내 말풍선에 그 문장을 그대로 앉히지 않는다.
    // 내가 한 말은 '네, 그걸로 할게요'이고, 무엇을 고른 건지는 ↪ 로 보여 준다.
    goalEl.value='네, 그걸로 해 주세요. '+nxt;
    goalEl.dispatchEvent(new Event('input'));
    send('네, 그걸로 할게요\n↪ '+nxt);
  };
  nr.appendChild(nb);
  return nr;
}
function emptyState(){
  const w=el('div','empty');
  w.innerHTML='<div class="ico"><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="3.2"/>'+
    '<circle cx="12" cy="12" r="7.6" opacity=".45"/></svg></div>'+
    (curThread==='main'
      ? '<div class="empty-t">무엇을 맡길까요?</div>'+
        '크롬을 직접 열어 확인하고, 로그인이 필요하면 알려 드려요.'
      : '<div class="empty-t">'+esc(curThreadTitle||'새 대화')+'</div>'+
        '이 대화에서만 오가는 이야기예요. 기본 채팅과 따로 쌓입니다.');
  const cs=el('div','qgrid');
  SUGGEST.forEach(o=>{
    const c=el('button','qcard');
    c.innerHTML='<span class="qi">'+o.i+'</span><span class="qt">'+esc(o.t)+'</span><span class="qs">'+esc(o.s)+'</span>';
    c.onclick=()=>{
      goalEl.value=o.t; goalEl.dispatchEvent(new Event('input'));
      goalEl.focus();
      goalEl.classList.remove('flash'); void goalEl.offsetWidth; goalEl.classList.add('flash');
      setTimeout(()=>goalEl.classList.remove('flash'),900);
      setTimeout(()=>scrollDown(true),120);
    };
    cs.appendChild(c);
  });
  w.appendChild(cs);
  log.appendChild(w);
}
function renderHistory(items){
  /* 위로 올려 지난 대화를 읽는 중이면 화면을 바닥으로 끌어내리지 않는다.
     새 결과가 도착해 다시 그려도 보던 자리를 그대로 지킨다. */
  /* 페이지가 새로 뜬 직후(앱을 다녀와서)면 화면에 아무것도 없어 scrollTop 이 0 이다.
     그때 0 을 '맨 위'로 믿으면 늘 위에서 시작한다. 저장해 둔 자리를 쓴다. */
  const fresh = log.childElementCount===0;
  /* ★0 으로 리셋된 상태(scrollTop 0)를 '맨 위에서 읽는 중'으로 착각하면 안 된다.
     저장해 둔 값이 있으면 그것이 진실이다. */
  const lost = fresh ? null : lostPosition();
  const remembered = fresh ? restorableTop() : lost;
  const keepTop = log.scrollTop;
  const keepStill = remembered ? false : !nearBottom();
  /* ★처음에는 최근 메시지만 그린다.
     대화가 길어질수록 매번 전부 그려서 로딩이 느려졌다.
     위로 올리면 그때 예전 것을 붙인다(읽던 자리는 지킨다). */
  log.innerHTML='';
  HIST_ALL=items.slice();
  /* 이미 서버에서 더 받아 둔 옛 대화는 새 응답보다 앞선 것만 남겨 붙인다. */
  if(HIST_OLD.length && items.length){
    const firstTs=items[0].ts||0;
    const older=HIST_OLD.filter(m=>(m.ts||0)<firstTs);
    if(older.length) HIST_ALL=older.concat(HIST_ALL);
  }
  if(!items.length){ emptyState(); return; }
  const CHUNK=Math.max(40, Math.min(HIST_SHOWN||0, HIST_ALL.length));
  HIST_SHOWN=0;
  const tail=HIST_ALL.slice(-CHUNK);
  const top=el('div','loadmore'); top.id='loadmore';
  top.innerHTML='<button class="lm-btn" onclick="loadOlder()">이전 대화 더 보기</button>';
  log.appendChild(top);
  HIST_TOP=top;
  renderChunk(tail,true);
  HIST_SHOWN=tail.length;
  updateLoadMore();
  afterRenderP(items, fresh, remembered, keepTop, keepStill);
}
let HIST_ALL=[], HIST_SHOWN=0, HIST_TOP=null, HIST_LOADING=false;
/* 서버에서 거꾸로 더 받아 둔 옛 메시지. 새 메시지가 와서 다시 그려도
   이건 남겨서 사용자가 불러 둔 옛 대화가 사라지지 않게 한다. */
let HIST_OLD=[], HIST_SERVER_DONE=false;
function renderChunk(list, bottom){
  const frag=document.createDocumentFragment();
  let lastDay=null;
  const anchor=bottom?null:(HIST_TOP?HIST_TOP.nextSibling:log.firstChild);
  let prevDay=null;
  if(!bottom && anchor && anchor.classList && anchor.classList.contains('daysep')) prevDay=anchor.textContent;
  // ★ anchor 가 날짜 구분선이면 그 날짜부터 이어진다. 이걸 lastDay 에 넣지 않으면
  // 같은 날짜 구분선이 두 번 찍힌다("어제 | 어제", 발견).
  if(prevDay) lastDay=prevDay;
  list.forEach(m=>{
    // 아직 끝나지 않은 작업의 '생각 중…' 기록은 일반 말풍선으로 그리지 않는다.
    // 그리면 진행 카드와 겹쳐 '생각 중' 말풍선이 두 개로 보인다.
    /* 진행 중인 작업의 '생각 중…' 만 숨긴다. 예전 기록에는 done 이 없어서
       !m.done 으로 보면 이미 끝난 예약 답까지 새로고침 때 사라졌다. */
    if(m.job && m.role==='assistant' && m.done===false) return;
    const day=dayLabel(m.ts);
    if(day && day!==lastDay){
      frag.appendChild(el('div','daysep',esc(day)));
      lastDay=day;
    }
    if(m.origin){
      const lab=el('div','row sys');
      lab.appendChild(el('div','bub', '먼저 알려드려요 · '+esc(m.origin)+(m.title?' · '+esc(m.title):'')));
      frag.appendChild(lab);
    }
    const row=bubble(m.role==='user'?'user':'ai', m.text, m.ts, m.model, m.elapsed, m.route_tier);
    // 진행 카드였던 답은 '무슨 일을 했는지' 접이식으로 되살린다(새로고침해도 남는다)
    if(m.role==='assistant' && Array.isArray(m.steps) && m.steps.length){
      const shownSteps=m.steps.map(stepText).filter(Boolean);
      /* 1단계짜리 카드는 '무슨 일을 했는지 (1단계)'만 남아 소음이 된다.
         실제로 내용이 있는 2단계 이상만 보인다. */
      if(shownSteps.length>1){
        const det=el('details','stepslog');
        const sum=el('summary',null,'무슨 일을 했는지 ('+shownSteps.length+'단계)');
        const list=el('div');
        shownSteps.forEach(t=>list.appendChild(el('div','st done',esc(t))));
        det.appendChild(sum); det.appendChild(list);
        const holder=el('div','steps'); holder.appendChild(det);
        row.querySelector('.msgcol').insertBefore(holder, row.querySelector('.msgcol').firstChild);
        row.classList.add('hassteps');
      }
    }
    // 가장 최근 답변에는 동작을 항상 보이게
    if(row.classList.contains('ai')) row.classList.add('show-acts');
    // 답 → 그 다음 제안 순서. 예전엔 제안을 먼저 붙여 새로고침하면
    // '추가로 물어보는 말'이 답보다 위에 보였다(신고).
    frag.appendChild(row);
    if(m.next && m.role==='assistant') frag.appendChild(nextBubble(m.next));
  });
  if(bottom) log.appendChild(frag);
  else if(anchor) log.insertBefore(frag, anchor);
  else log.appendChild(frag);
  dedupeDaysep();
}
/* 같은 날짜 구분선이 붙어 있으면 하나만 남긴다.
   부분 렌더(위로 더 불러오기)에서 경계가 겹치면 "어제 | 어제"가 된다.
   앞 행과 비교하는 대신, 그려진 전체를 훑어 다시 계산한다. */
function dedupeDaysep(){
  // 바로 앞 행만 보면 안 된다. 위로 더 불러올 때 경계가 겹치면 같은 날짜
  // 구분선이 사이에 말풍선을 끼고 두 번 찍힌다("어제... 어제",).
  // 마지막으로 본 날짜를 기억하고, 같은 날짜가 또 나오면 그 구분선을 지운다.
  let last=null;
  Array.from(log.children).forEach(k=>{
    if(!k.classList || !k.classList.contains('daysep')) return;
    const t=(k.textContent||'').trim();
    if(t && t===last){ k.remove(); return; }
    if(t) last=t;
  });
}
function updateLoadMore(){
  if(!HIST_TOP) return;
  const restN=HIST_ALL.length-HIST_SHOWN;
  if(restN>0){
    HIST_TOP.innerHTML='<button class="lm-btn" onclick="loadOlder()">이전 대화 더 보기 ('+
      restN+'개)</button>';
  } else if(!HIST_SERVER_DONE){
    HIST_TOP.innerHTML='<button class="lm-btn" onclick="loadOlder()">이전 대화 더 불러오기</button>';
  } else {
    HIST_TOP.remove();
  }
}
function loadOlder(){
  if(HIST_LOADING) return;
  const rest=HIST_ALL.slice(0, HIST_ALL.length-HIST_SHOWN);
  /* 이미 받아 둔 것도 다 그렸으면 서버에 옛 대화를 더 달라고 한다.
     예전엔 여기서 버튼을 지워, 300개보다 앞의 대화는 볼 길이 없었다. */
  if(!rest.length){ loadOlderFromServer(); return; }
  const chunk=rest.slice(-40);
  HIST_LOADING=true;
  const keepH=log.scrollHeight, keepTop=log.scrollTop;
  log.style.scrollBehavior='auto';
  renderChunk(chunk,false);
  HIST_SHOWN+=chunk.length;
  log.scrollTop = keepTop + (log.scrollHeight - keepH);
  log.style.scrollBehavior='';
  updateLoadMore();
  HIST_LOADING=false;
}
function loadOlderFromServer(){
  if(HIST_LOADING) return;
  if(HIST_SERVER_DONE){ updateLoadMore(); return; }
  HIST_LOADING=true;
  const offset=HIST_ALL.length;
  fetch('/api/history?thread='+encodeURIComponent(curThread)+'&limit=60&offset='+offset)
    .then(r=>r.json()).then(h=>{
      HIST_LOADING=false;
      const got=(h.items||[]).filter(m=>!(m.job&&m.role==='assistant'&&m.done===false));
      if(!got.length){ HIST_SERVER_DONE=true; updateLoadMore(); return; }
      const keepH=log.scrollHeight, keepTop=log.scrollTop;
      log.style.scrollBehavior='auto';
      HIST_OLD=got.concat(HIST_OLD);
      HIST_ALL=got.concat(HIST_ALL);
      renderChunk(got,false);
      HIST_SHOWN+=got.length;
      log.scrollTop = keepTop + (log.scrollHeight - keepH);
      log.style.scrollBehavior='';
      updateLoadMore();
    }).catch(()=>{ HIST_LOADING=false; });
}
function afterRenderP(items, fresh, remembered, keepTop, keepStill){
  // 마지막 것만 동작을 보인다
  const ais=[...log.querySelectorAll('.row.ai.show-acts')];
  ais.slice(0,-1).forEach(n=>n.classList.remove('show-acts'));
  // 아침 보고처럼 긴 '먼저 알려드려요' 글이 마지막이면 맨 아래(끝줄)가 아니라
  // 그 글의 **처음**이 보이게 둔다. 안 그러면 인사말을 놓치고 꼬리만 본다.
  const last=items[items.length-1];
  if(!fresh && !remembered && last && last.origin && charLen(last.text)>500){
    const target=[...log.querySelectorAll('.row.sys')].pop();
    if(target){
      // offsetTop 은 offsetParent 기준이라 로그 위치에 따라 어긋난다. 화면 좌표로 계산한다.
      const d=target.getBoundingClientRect().top-log.getBoundingClientRect().top;
      jumpScroll(Math.max(0, log.scrollTop+d-10));
      return;
    }
  }
  if(remembered){
    // 앱을 다녀온 참이면 보던 자리로 돌아간다(높이가 늦게 잡혀도 계속 맞춘다)
    restoreLogTop(fresh?2600:1200);
    if(typeof applySearch==='function') applySearch();
    if(typeof syncJumpBtn==='function') setTimeout(syncJumpBtn,60);
    return;
  }
  if(keepStill){
    // 읽던 자리를 되돌린다(그 사이 새 글이 아래에 붙어도 위쪽은 그대로다)
    jumpScroll(keepTop);
    if(typeof applySearch==='function') applySearch();
    if(typeof syncJumpBtn==='function') setTimeout(syncJumpBtn,60);
    return;
  }
  // 방금 특정 카드에 초점을 맞췄거나 다른 탭에서 넘어온 참이면 바닥으로 내리지 않는다
  if(!wantFocus && Date.now()-lastFocusTs>=600) scrollDown(true);
  if(typeof applySearch==='function') applySearch();
  if(typeof syncJumpBtn==='function') setTimeout(syncJumpBtn,60);
}
let histSeq=0;
function loadHistory(){
  /* 스레드를 빨리 바꾸면 이전 요청이 늦게 도착해 옛 대화를 덮어쓴다.
     늦게 온 응답은 버린다. */
  const seq=++histSeq;
  const thread=curThread;
  return fetch('/api/history?thread='+encodeURIComponent(thread)).then(r=>r.json()).then(h=>{
    if(seq!==histSeq || thread!==curThread) return;
    const k=msgKey(h.items||[]);
    /* 내용이 그대로면 다시 그리지 않는다. 탭을 오갈 때마다 대화를 통째로
       새로 그리면 스크롤이 맨 위로 튀었다가 내려오는 게 눈에 보인다. */
    const same = (k===lastMsgKey && log.childElementCount>0);
    /* ★폴링 지문(h.fp)과 여기서 만든 k 가 어긋나면 7초마다 다시 그린다.
       어긋나도 화면 내용이 그대로면 그리지 않는 것이 안전하다. */
    const sameByServer = (h.fp && lastServerFp && h.fp===lastServerFp && log.childElementCount>0);
    lastMsgKey=k;
    if(h.fp) lastServerFp=h.fp;
    if(!same && !sameByServer) renderHistory(h.items);
    if(h.pausedJob) parkProgress();
    if(h.handoff) showHandoff(h.handoff);
    if(h.needCred && !credRecentlyDone(h.needCred.service))
      showCred(h.needCred.service, h.needCred.reason, h.needCred.url);
    /* ★서버에 handoff 가 없는데 화면에 카드가 남아 있으면 지운다(신고:
 "이상한 카드가 계속 떠 있다"). 이게 없으면 취소·재개 뒤 새로고침 전까지
 옛 카드와 입력칸이 화면에 그대로 남아 있었다. */
    if(!h.handoff && !h.pausedJob){
      const _hc=document.getElementById('ho-card');
      if(_hc){ const _r=_hc.closest('.row'); if(_r) _r.remove(); else _hc.remove(); stopLive(); }
    }
    /* 대기 작업도 없고 저장을 마친 서비스면, 남아 있는 '입력 필요' 표시를 내린다 */
    if(!h.needCred && !h.handoff && !h.pausedJob && hstat.classList.contains('wait'))
      setStat(curJob?'run':'', curJob?'작업 중':'준비됨');
    updateBadge(h.unread, h.unreadTitles);
    if(h.active) attachJob(h.active, h.progress||[], h.runTitle||'');
    if(!h.keyOk && !document.getElementById('key-card')) showKeyCard();
  });
}

/* ---------- 안 읽은 자동 결과 ---------- */
function updateBadge(n, titles){
  const b=document.getElementById('chat-badge');
  if(!b) return;
  const onChat = chatview.style.display!=='none' && document.visibilityState==='visible';
  if(onChat){
    // 대화를 보고 있으면 바로 읽은 것으로 처리한다
    b.hidden=true;
    if(n>0) fetch('/api/read',{method:'POST'}).catch(()=>{});
    return;
  }
  if(n>0){ b.hidden=false; b.textContent=n>9?'9+':String(n); }
  else { b.hidden=true; }
}

/* ---------- 진행 카드 ---------- */
const LABEL={goto:'페이지 열기',click:'누르기',type:'입력하기',scroll:'스크롤',
  back:'뒤로 가기',read:'화면 읽기',ask_human:'사람에게 묻기',finish:'정리하기',
  remember:'기억해 두기',add_schedule:'예약 걸기',add_goal:'목표 등록',
  login_with_saved:'저장된 로그인 시도',need_login:'로그인 정보 묻기',
  mac_app:'맥 앱 조작',mac_shot:'맥 화면 캡처'};
function stepText(e){
  const lab=LABEL[e.tool]||e.tool; const a=e.args||{};
  if(e.tool==='goto'&&a.url){
    // 긴 주소는 읽기 좋게 줄인다(호스트만 남기고 경로는 잘라 쓴다)
    let u=a.url.replace(/^https?:\/\//,'');
    try{ u=decodeURIComponent(u); }catch(e){}      // %EC%9D… → 한글
    u=u.replace(/\?.*$/,'');                       // 물음표 뒤는 길기만 하고 의미가 없다
    if(u.length>46) u=u.slice(0,44)+'…';
    return lab+' — '+u;
  }
  if(e.tool==='click'){
    // '누르기 — 47번'은 사용자에게 아무 의미가 없다. 무엇을 눌렀는지 보여 준다.
    const t=(e.label||'').trim();
    return t?lab+' — '+t:lab;
  }
  if(e.tool==='type'){
    const t=(e.label||'').trim();
    const v=(a.text||'').slice(0,30);
    if(t&&v) return lab+' — '+t+'에 "'+v+'"';
    if(v) return lab+' — "'+v+'"';
    return t?lab+' — '+t:lab;
  }
  // 스크롤·읽기는 사용자에게 의미가 없다. 목록에서 뺀다.
  if(e.tool==='scroll'||e.tool==='read') return '';
  if(e.tool==='remember'&&a.fact) return lab+' — '+(a.fact||'').slice(0,30);
  if(e.tool==='add_schedule'&&a.goal) return lab+' — '+(a.goal||'').slice(0,30);
  if(e.tool==='mac_app'){
    // 이유는 첫 문장만. 길면 단계 목록이 이유 설명으로 가득 찬다.
    const w=((a.why||'').trim().split(/[.。]/)[0]||'').trim();
    if(!w) return lab;
    return lab+' — '+(w.length>52?w.slice(0,50)+'…':w);
  }
  return lab;
}

function attachJob(job, existing, jobTitleIn){
  // 같은 작업의 카드가 이미 화면에 있으면 새로 만들지 않고 그 카드를 쓴다.
  // pollState 가 7초마다 부르므로 이 방어가 없으면 카드가 계속 쌓인다.
  const _prev=log.querySelector('.progress-row[data-job="'+job+'"]');
  if(_prev && curJob===job){
    // 이미 붙어 있는 카드 — 알약만 다시 맞추고 끝낸다
    if(jobTitleIn) fpStart(job, jobTitleIn);
    return;
  }
  // 앞 작업의 감시·스트림이 살아 있으면 진행 카드가 두 개로 겹쳐 돈다
  if(jobWatch){clearInterval(jobWatch);jobWatch=null;}
  if(stream){try{stream.close();}catch(e){}stream=null;}
  if(curJob && curJob!==job){
    document.querySelectorAll('#log .steps').forEach(n=>{
      n.querySelectorAll('button.stop').forEach(b=>b.remove());
      n.classList.add('done');
      const _t=n.querySelector('[data-role="sumtxt"]');
      if(_t) _t.textContent='다른 모델로 이어서 계속했어요';
      const d=n.querySelector('details'); if(d) d.open=false;
      const im=n.parentElement&&n.parentElement.nextElementSibling;
      if(im&&im.classList&&im.classList.contains('row')&&im.querySelector('.shot')) im.remove();
    });
  }
  // 끝난 진행 카드는 접어 두고 새 카드만 펼친다
  document.querySelectorAll('.steps.done').forEach(n=>{
    const d=n.querySelector('details'); if(d) d.open=false;
  });
  curJob=job; busy=true; sendBtn.disabled=false;
  setStat('run','작업 중');
  fpStart(job, jobTitleIn||(job&&(job.title||job.name))||'');
  const row=el('div','row ai'); row.classList.add('progress-row');
  row.dataset.job=job;
  const box=el('div','steps');
  // 위쪽 알약이 진행을 보여 주므로 대화 안 카드는 접어 둔다(같은 내용이 두 번 보이지 않게)
  const det=el('details'); det.open=false;
  const sum=el('summary');
  sum.appendChild(el('span','spin'));
  // 제목과 시작 시각을 함께 보여 준다(무슨 일이 언제부터 도는지 한눈에)
  const sumTxt=el('span','sumtxt','생각하는 중…');
  sumTxt.dataset.role='sumtxt';
  sum.appendChild(sumTxt);
  const _now=new Date();
  const _hh=_now.getHours(), _mm=String(_now.getMinutes()).padStart(2,'0');
  const sumTime=el('span','stime',(_hh<12?'오전 ':'오후 ')+(_hh%12===0?12:(_hh%12))+':'+_mm);
  sum.appendChild(sumTime);
  const jobTitle=(jobTitleIn||(job&&(job.title||job.name))||'');
  if(jobTitle){
    const tt=el('div','jobtitle',esc(String(jobTitle)));
    det.appendChild(tt);
  }
  const list=el('div'); det.appendChild(sum); det.appendChild(list); box.appendChild(det);
  const stopBtn=el('button','btn ghost stop','멈추기');
  stopBtn.style.marginTop='10px';
  stopBtn.onclick=()=>cancelJob(stopBtn);
  box.appendChild(stopBtn);
  row.appendChild(box); log.appendChild(row);
  const focusMe=wantFocus; wantFocus=false;
  // 화면 캡처는 진행 카드 안에 작게 넣는다(큰 그림이 내 질문을 밀어내지 않게)
  const img=null;   // 미리보기는 화면 아래 고정 패널(#livepeek)이 맡는다
  // 예약에서 넘어온 경우에는 이 카드를 화면 위에 앉힌다. 아니면 평소처럼 바닥으로.
  if(false){   // 진행 카드는 위 알약이 보여 준다. 대화 위에 고정하면 빈 여백만 생긴다
    focusRow(row);
    setTimeout(()=>focusRow(row),260);
    setTimeout(()=>focusRow(row),900);
  } else scrollDown();

  const setSum=()=>{
    const n=list.querySelectorAll('.st').length;
    const t=sum.querySelector('[data-role="sumtxt"]');
    if(t) t.textContent = n ? ('진행 중 · '+n+'단계') : '생각하는 중…';
  };
  (existing||[]).forEach(e=>{ if(e.kind==='step'){ const t=stepText(e); if(t) list.appendChild(el('div','st done',esc(t))); }});
  setSum();

  // 미리보기는 화면 아래 고정 패널(#livepeek)이 맡는다.
  const refreshShot=()=>{};
  const tick=null;
  // 작업이 실제로 살아 있는지 가끔 확인한다(프로세스가 죽어 표시만 남는 경우 대비)
  const watch=setInterval(()=>{
    fetch('/api/history').then(r=>r.json()).then(h=>{
      if(!h.active && curJob===job){
        clearInterval(watch);
        if(stream){stream.close();stream=null;}
        clearInterval(tick);
        det.open=false; box.classList.add('done');
        if(img) img.remove();
        // 끝난 카드에 '멈추기' 버튼이 남아 있으면 아직 도는 것처럼 보인다
        box.querySelectorAll('button.stop').forEach(b=>b.remove());
        busy=false; sendBtn.disabled=false; curJob=null; setStat('','준비됨');
        fpDone(true);
        loadHistory();
      }
    }).catch(()=>{});
  },6000);
  jobWatch=watch;
  if(stream) stream.close();
  stream=new EventSource('/events/'+job);
  stream.onmessage=(m)=>{
    const e=JSON.parse(m.data);
    if(e.kind==='step'){
      list.querySelectorAll('.st.run').forEach(n=>{n.classList.remove('run');n.classList.add('done');});
      const stxt=stepText(e);
      if(stxt){ const d=el('div','st run',esc(stxt)); list.appendChild(d); fpStep(stxt); }
      setSum();
      if(img) img.hidden=false;
      setTimeout(refreshShot,400);
      scrollDown();
    } else if(e.kind==='log'){
      list.appendChild(el('div','st',esc(e.text))); fpSub(e.text); scrollDown();
    } else if(e.kind==='need_cred'){
      if(credRecentlyDone(e.service)) return;
      setSum(); setStat('wait','입력 필요');
      showCred(e.service, e.reason, e.url);
      setTimeout(refreshShot,800);
    } else if(e.kind==='handoff'){
      setStat('wait','사람 필요');
      showHandoff({reason:e.reason,url:e.url,kind:e.kind0||e.hkind,
                   options:e.options||[],recommend:e.recommend||0});
    } else if(e.kind==='switch' && e.job){
      // 에스컬레이션으로 작업이 새 id 로 넘어갔다 — 지금 바로 새 카드로 붙는다
      const _t=sum.querySelector('[data-role="sumtxt"]');
      if(_t) _t.textContent='다른 모델로 이어서 하는 중…';
      attachJob(e.job, [], e.title||jobTitle||'');
      return;
    } else if(e.kind==='done'){
      clearCards();
      finishJob(box,det,sum,list,e.answer,img,tick,e.next,e.model,e.elapsed,e.tier);
    }
  };
  stream.onerror=()=>{ /* 자동 재연결 */ };
}

function finishJob(box,det,sum,list,answer,img,tick,nxt,model,elapsed,tier){
  fpDone(true);
  if(tick) clearInterval(tick);
  if(jobWatch){clearInterval(jobWatch);jobWatch=null;}
  if(stream){stream.close();stream=null;}
  det.open=false;
  box.classList.add('done');
  // 끝난 작업에는 멈추기 버튼이 남지 않게 한다
  box.querySelectorAll('button.stop').forEach(n=>n.remove());
  // 시각(sumTime)이 아니라 글자(sumTxt)만 바꾼다.
  const cnt=list.querySelectorAll('.st').length;
  const sumT=sum?sum.querySelector('[data-role="sumtxt"]'):null;
  if(sumT) sumT.textContent=cnt?('무슨 일을 했는지 ('+cnt+'단계)'):'무슨 일을 했는지';
  // 도구 호출 없이 1스텝(finish 만)으로 끝난 답은 카드를 접어 숨긴다.
  // 사용자가 읽을 것은 답변뿐인데 '무슨 일을 했는지 (1단계)'가 위에 붙어 있었다.
  if(cnt<=1 && box && box.parentElement){ box.style.display='none'; }
  if(img) img.remove();
  const isErr=/^\s*⚠️/.test(answer||'');
  const r=bubble('ai', answer||'', null, model, elapsed, tier);
  if(isErr) r.querySelector('.bub').classList.add('err');
  r.classList.add('show-acts');
  log.querySelectorAll('.row.ai.show-acts').forEach(n=>{ if(n!==r) n.classList.remove('show-acts'); });

  if(nxt && nxt.trim()) log.appendChild(nextBubble(nxt));
  busy=false; sendBtn.disabled=false; curJob=null;
  setStat('','준비됨');
  scrollDown();
  // 대기 중이던 다음 작업이 있으면 이어서 붙는다
  setTimeout(()=>{
    fetch('/api/history').then(r=>r.json()).then(h=>{
      if(h.active && h.active!==curJob){ attachJob(h.active, h.progress||[], h.runTitle||''); }
    }).catch(()=>{});
  },900);
}

/* ---------- 작업 취소 ---------- */
let jobStopArm=0;
function cancelJob(btn){
  /* 카드 안의 멈추기도 한 번 더 눌러야 실제로 취소한다 */
  if(btn && !btn.classList.contains('arm')){
    if(Date.now()-jobStopArm>3000) jobStopArm=0;
    btn.classList.add('arm');
    btn.textContent='한 번 더 누르면 멈춰요';
    clearTimeout(window.__jobStopT);
    window.__jobStopT=setTimeout(()=>{
      jobStopArm=0;
      if(btn){ btn.classList.remove('arm'); btn.textContent='멈추기'; }
    },3000);
    jobStopArm=Date.now();
    return;
  }
  if(btn){ btn.classList.remove('arm'); btn.disabled=true;btn.textContent='멈추는 중…';}
  fetch('/api/cancel',{method:'POST'}).then(r=>r.json()).then(j=>{
    if(!j.ok){toast(j.reason||'진행 중인 작업이 없어요');if(btn){btn.disabled=false;btn.textContent='멈추기';}return;}
    toast('멈추라고 했어요');
    const s=fpEl('fp-sub'); if(s){ s.dataset.step='1'; s.textContent='멈추는 중…'; }
  }).catch(()=>toast('취소 요청을 보내지 못했어요'));
}

/* ---------- 키 없음 안내 ---------- */
function showKeyCard(){
  if(document.getElementById('key-card')) return;
  const w=el('div','row ai'); const box=el('div','ho'); box.id='key-card';
  box.innerHTML=
    '<div class="ho-t"><svg viewBox="0 0 24 24"><circle cx="8" cy="15" r="4"/><path d="M11 12l8-8M17 6l2 2M15 8l2 2"/></svg>AI 키가 아직 없어요</div>'+
    '<div class="m">일을 시키려면 Gemini API 키가 필요합니다. 설정에서 한 번만 넣어 주세요.</div>'+
    '<div class="m dim">키는 맥 안 ~/agent/secrets/gemini.key 에만 저장되고 채팅에는 남지 않아요.</div>';
  const btn=el('button','btn primary','설정 열기');
  btn.onclick=()=>{go('set');};
  box.appendChild(btn); w.appendChild(box); log.appendChild(w);
}

/* ---------- 카드 정리 ---------- */
function clearCards(){
  document.querySelectorAll('.ho').forEach(n=>{
    const row=n.closest('.row'); if(row) row.remove(); else n.remove();
  });
  document.querySelectorAll('.row').forEach(r=>{
    if(!r.textContent.trim()) r.remove();
  });
}

/* ---------- 로그인 정보 입력 ---------- */
const SERVICE_NAME={coupang:'쿠팡',naver:'네이버',youtube:'유튜브',daum:'다음',
  instagram:'인스타그램',gmail:'지메일',google:'구글',kakao:'카카오',nate:'네이트'};
const MAIL_SVC=new Set(['naver','gmail','daum','kakao','nate']);
const API_SVC=new Set(['naverapi']);
function svcName(s){ return SERVICE_NAME[(s||'').toLowerCase()] || s || '이 사이트'; }
const CRED_DONE={};   /* 방금 저장을 마친 서비스 — 폴링이 카드를 되살리지 못하게 */
function credRecentlyDone(service){
  const t=CRED_DONE[(service||'').toLowerCase()];
  return t && (Date.now()-t < 5*60*1000);   /* 5분 동안은 다시 띄우지 않는다 */
}
function showCred(service, reason, url){
  if(document.getElementById('cred-card')) return;
  if(credRecentlyDone(service)) return;
  const isMail=MAIL_SVC.has((service||'').toLowerCase());
  const isApi=API_SVC.has((service||'').toLowerCase());
  setStat('wait','입력 필요');
  parkProgress('로그인을 기다리는 중');
  const w=el('div','row ai'); const box=el('div','ho'); box.id='cred-card';
  const host=(()=>{ try{ return url? new URL(url).hostname.replace(/^www\./,'') : ''; }catch(e){ return ''; } })();
  box.innerHTML=
    '<div class="ho-t"><svg viewBox="0 0 24 24"><rect x="4" y="10" width="16" height="10" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/></svg>'+esc(svcName(service))+(isApi?' 키 등록':(isMail?' 연결':' 로그인이 필요해요'))+'</div>'+
    '<div class="m">'+(reason?esc(reason)+'<br><br>':'')+(isApi?'한 번만 넣어 두면 앞으로는 상품 검색·가격 비교를 맥클이 알아서 합니다.':(isMail?'한 번만 넣어 두면 앞으로는 메일 확인·검색을 맥클이 알아서 합니다.':'한 번만 넣어 두면 앞으로는 맥클이 알아서 로그인합니다.'))+'</div>'+
    (host?'<div class="m dim">'+esc(host)+'</div>':'')+
    '<div class="m dim">맥의 키체인에 암호화되어 저장되고, 채팅 기록이나 서버 파일에는 남지 않아요.</div>'+
    (isApi?'<div class="m" style="background:rgba(255,190,60,.12);border-radius:10px;padding:8px 10px">API 키는 각 서비스 개발자센터에서 발급받아 넣어 주세요.</div>':(isMail?'<div class="m" style="background:rgba(255,190,60,.12);border-radius:10px;padding:8px 10px">메일은 <b>앱 비밀번호</b>가 필요해요. 네이버는 [메일 → 환경설정 → POP3/IMAP 설정]에서 IMAP 을 켜고 앱 비밀번호를 만들고, 지메일은 2단계 인증 후 앱 비밀번호를 만듭니다.</div>':''));
  const u=document.createElement('input'); u.type='text'; u.placeholder=isApi?'Client ID':(isMail?'메일 주소 (예: abc@naver.com)':'아이디 또는 이메일'); u.autocomplete='off';
  const p=document.createElement('input'); p.type='password'; p.placeholder=isApi?'Client Secret':(isMail?'앱 비밀번호':'비밀번호'); p.autocomplete='new-password';
  const btn=el('button','btn primary',isApi?'키체인에 저장':(isMail?'키체인에 저장하고 연결':'키체인에 저장하고 로그인'));
  btn.onclick=()=>{
    if(!p.value){toast('비밀번호를 넣어 주세요');return;}
    btn.disabled=true; btn.textContent='저장 중…';
    fetch('/api/cred',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
      body:new URLSearchParams({service:service,username:u.value,password:p.value})})
      .then(r=>r.json()).then(j=>{
        p.value='';
        if(j.ok){
          /* 저장이 끝났으면 이 카드는 즉시 사라져야 한다. 폴링(loadHistory)이
 서버에서 같은 needCred 를 다시 받아 카드를 되살리는 일이 있었다
 (신고: 연결 폼이 살아나고 우상단이 '입력 필요'로 남음).
 처리한 서비스를 기억해 그 사이 폴링이 와도 다시 띄우지 않는다. */
          CRED_DONE[service]=Date.now();
          clearCards();
          if(!curJob) setStat('','준비됨');
          const sname=svcName(service);
          bubble('sys', sname+' 정보를 키체인에 저장했어요.'+(j.suggest?' 필요하면 '+svcName(j.suggest)+' 도 연결해 드릴게요.':' 이어서 진행합니다.'));
          const rid=(j.resumed&&j.resumed.length)?j.resumed[0]:null;
          setTimeout(()=>{ if(rid) attachJob(rid); else loadHistory(); }, 600);
        }
        else{box.querySelector('.ho-t').textContent='저장 실패';btn.disabled=false;btn.textContent='다시 시도';}
      }).catch(()=>{btn.disabled=false;btn.textContent='다시 시도';});
  };
  const skip=el('button','btn ghost','나중에');
  skip.style.marginTop='8px';
  skip.onclick=()=>{
    fetch('/api/cred/skip',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
      body:new URLSearchParams({service})}).catch(()=>{});
    clearCards(); setStat('','준비됨');
    bubble('sys', svcName(service)+' 로그인은 나중에 하기로 했어요. 다시 시키면 그때 물어볼게요.');
  };
  box.appendChild(u); box.appendChild(p); box.appendChild(btn); box.appendChild(skip);
  w.appendChild(box); log.appendChild(w);
  setTimeout(()=>{box.scrollIntoView({block:'center',behavior:'smooth'});u.focus();},120);
}

/* ---------- 사람 개입 ---------- */
/* 사람 차례가 되면 진행 카드를 '대기'로 접는다.
   계속 도는 것처럼 보이면 사용자가 기다려야 하는 줄 안다. */
function parkProgress(text){
  document.querySelectorAll('.steps').forEach(n=>{
    if(n.classList.contains('done')) return;
    n.classList.add('done');
    const sp=n.querySelector('.spin'); if(sp) sp.remove();
    const sm=n.querySelector('summary');
    if(sm && sm.lastChild) sm.lastChild.textContent=text||'사람 차례를 기다리는 중';
    const d=n.querySelector('details'); if(d) d.open=false;
  });
  document.querySelectorAll('img.shot').forEach(n=>{ if(n.parentElement) n.parentElement.remove(); });
  busy=false; curJob=null; sendBtn.disabled=false;
}

/* 핸드오프 카드는 '무엇을 도와드릴지'에 맞춰 버튼을 바꾼다.
 예전엔 로그인·목록 확인·폼 입력 어떤 상황이든 '내 정보로 채우기'와
 이름·생년월일·휴대폰 칸이 떠서, 지금과 상관없는 화면이 보였다(신고). */
const HO_KINDS={
  login:   {t:'로그인이 필요해요', d:'아래 화면에서 로그인을 마쳐 주세요. 끝나면 「다 했어요」를 누르면 이어서 합니다.'},
  identify:{t:'본인인증이 필요해요', d:'아래 간편인증·인증서 화면을 직접 진행해 주세요. 자동으로 채우거나 인증을 요청할 수 있어요.'},
  captcha: {t:'로봇 확인이 필요해요', d:'아래 화면의 캡차·보안문자를 직접 풀어 주세요. 끝나면 이어서 진행합니다.'},
  payment: {t:'결제·확인 직전이에요', d:'금액과 내용을 확인하고 아래 화면에서 직접 마무리해 주세요. 맥클은 임의로 결제하지 않아요.'},
  select:  {t:'목록에서 골라 주세요', d:'아래 화면에서 해당 항목을 골라 주세요. 끝나면 이어서 진행합니다.'},
  form:    {t:'입력이 필요해요', d:'아래 화면의 칸을 직접 채워 주세요. 끝나면 이어서 진행합니다.'},
  other:   {t:'사람이 필요해요', d:'아래 화면을 그대로 눌러 마쳐 주세요. 끝나면 「다 했어요」를 누르면 이어서 합니다.'}
};
function handoffSig(h){
  return JSON.stringify([(h&&h.reason)||'', (h&&h.kind)||'', (h&&h.options)||[]]);
}
function showHandoff(h){
  // 옛 카드가 남아 있어도 내용이 다르면 새 카드로 바꾼다.
  // 예전엔 무조건 return 해서, 앞 카드를 처리하지 않은 채 새 요청이 오면
  // 사용자는 옛 보기만 계속 보게 됐다(엣지 점검).
  const old=document.getElementById('ho-card');
  if(old){
    const same=old.dataset.sig===handoffSig(h);
    if(same) return;
    old.parentElement && old.parentElement.remove();
  }
  const kind=(h&&h.kind&&HO_KINDS[h.kind])?h.kind:'other';
  const K=HO_KINDS[kind];
  setStat('wait','사람 필요');
  parkProgress('사람 차례를 기다리는 중');
  const w=el('div','row ai'); const box=el('div','ho'); box.id='ho-card';
  box.dataset.sig=handoffSig(h);
  // 종류별 버튼
  let bar='';
  if(kind==='identify'){
    bar='<div class="ho-bar">'+
      '<button class="btn primary" id="ho-fill">내 정보로 채우기</button>'+
      '<button class="btn ghost" id="ho-request">인증 요청</button>'+
      '<button class="btn ghost" id="ho-kakao">카카오톡</button>'+
    '</div>';
  }
  // 캡차·보안문자는 읽어야 할 부분만 크게 보여 준다(전체 화면은 뭉개진다)
  const focusImg = h.focus ? '<img class="ho-focus" src="/api/focus/'+encodeURIComponent(h.focus)+'" alt="확인할 부분">' : '';
  const needText = (kind==='captcha'||kind==='form'||kind==='select');
  const answerBox = needText
    ? '<div class="ho-bar ho-answer"><input id="ho-answer" placeholder="'+
        (kind==='captcha'?'보안문자를 입력하세요':'답을 입력하세요')+'" autocomplete="off">'+
      '<button class="btn primary" id="ho-send">보내고 이어서</button></div>'
    : '';
  box.innerHTML=
    '<div class="ho-t"><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 8v5M12 16.5v.01"/></svg>'+K.t+'</div>'+
    '<div class="m">'+esc(h.reason||'')+'</div>'+
    '<div class="m dim">'+K.d+'</div>'+
    focusImg+
    '<div class="ho-live" id="ho-live">'+
      '<img id="ho-img" src="/shot.png?t='+Date.now()+'" alt="맥클 화면">'+
      '<div class="ho-cur" id="ho-cur"></div>'+
    '</div>'+
    bar+ answerBox+
    '<div class="ho-bar">'+
      '<input id="ho-url" placeholder="주소로 바로 가기 (예: work24.go.kr)" autocomplete="off">'+
      '<button class="btn ghost" id="ho-go">이동</button>'+
      '<button class="btn ghost" id="ho-enter">Enter</button>'+
      '<button class="btn ghost" id="ho-back">뒤로</button>'+
    '</div>';
  // 답 입력칸이 있으면 전송 처리를 붙인다.
  const ansInput=box.querySelector('#ho-answer');
  const ansSend=box.querySelector('#ho-send');
  if(ansSend && ansInput){
    const submit=()=>{
      const v=(ansInput.value||'').trim();
      if(!v){ ansInput.focus(); return; }
      ansSend.disabled=true; ansSend.textContent='보내는 중…';
      fetch('/task',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
        body:new URLSearchParams({goal:v, shown:v, followup:'1'})}).then(r=>r.json()).then(j=>{
          clearCards(); bubble('sys','답을 받았어요. 이어서 진행합니다.');
          const rid=j.id||(j.resumed&&j.resumed[0])||null;
          setTimeout(()=>{ if(rid) attachJob(rid); else loadHistory(); },600);
        }).catch(()=>{ ansSend.disabled=false; ansSend.textContent='보내고 이어서'; toast('보내지 못했어요'); });
    };
    ansSend.onclick=submit;
    ansInput.onkeydown=e=>{ if(e.key==='Enter') submit(); };
  }

  // 보기가 있으면 번호 버튼 카드로 그린다. 누르면 그 글이 답으로 간다.
  const opts=(h.options||[]).filter(x=>String(x||'').trim());
  const rec=Number(h.recommend||0);
  if(opts.length){
    box.classList.add('has-opts');
    const pickBox=el('div','ho-opts');
    opts.forEach((t,i)=>{
      const b=el('button','ho-opt');
      b.innerHTML='<span class="n">'+(i+1)+'</span><span class="tx">'+esc(t)+'</span>'+
        (rec===i+1?'<span class="rc">👍</span>':'<span class="ck"></span>');
      b.onclick=()=>chooseOption(t,b,pickBox);
      pickBox.appendChild(b);
    });
    // 보기 카드는 화면 인계 없이 고르는 것만 한다(보기 위에 버튼을 둔다)
    box.insertBefore(pickBox, box.querySelector('.ho-live'));
    w.appendChild(box);          // 이 줄이 없으면 카드가 화면에 안 붙는다
    log.appendChild(w); scrollDown(); return;
  }
  const btn=el('button','btn primary','다 했어요, 이어서 진행');
  btn.onclick=()=>{btn.disabled=true;btn.textContent='이어서 진행 중…';
    stopLive();
    fetch('/done',{method:'POST'}).then(r=>r.json()).then(j=>{
      clearCards();
      bubble('sys','이어서 진행합니다.');
      const rid=(j.resumed&&j.resumed.length)?j.resumed[0]:null;
      setTimeout(()=>{ if(rid) attachJob(rid); else loadHistory(); }, 600);
    });};
  box.appendChild(btn); w.appendChild(box); log.appendChild(w); scrollDown();
  startLive(box);
}

/* 보기 카드에서 하나를 고른다. 고른 글은 서버로 보내 이어서 진행한다. */
function chooseOption(text,btn,boxEl){
  if(boxEl&&boxEl.dataset.locked==='1') return;
  if(boxEl) boxEl.dataset.locked='1';
  document.querySelectorAll('.ho-opt').forEach(n=>n.classList.remove('pick'));
  if(btn){ btn.classList.add('pick'); const ck=btn.querySelector('.ck'); if(ck) ck.textContent='✓'; }
  bubble('user',text);
  fetch('/choose',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
    body:new URLSearchParams({text})}).then(r=>r.json()).then(j=>{
      if(j.ok===false){ toast(j.reason||'고르지 못했어요'); if(boxEl) boxEl.dataset.locked='0'; return; }
      stopLive(); clearCards();
      bubble('sys','이어서 진행합니다.');
      const rid=(j.resumed&&j.resumed.length)?j.resumed[0]:null;
      setTimeout(()=>{ if(rid) attachJob(rid); else loadHistory(); },600);
    }).catch(()=>{ toast('고르지 못했어요'); if(boxEl) boxEl.dataset.locked='0'; });
}

/* ---------- 사람 차례: 화면을 직접 눌러 조작 ---------- */
let hoTimer=null;
function stopLive(){ if(hoTimer){clearInterval(hoTimer);hoTimer=null;} }

async function interact(payload){
  try{
    const r=await fetch('/api/interact',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(payload)});
    if(!r.ok) return false;
    return true;
  }catch(e){ return false; }
}

function showIdentityForm(){
  if(document.getElementById('id-card')) return;
  const w=el('div','row ai'); const box=el('div','ho'); box.id='id-card';
  box.innerHTML=
    '<div class="ho-t">본인 정보 한 번만 넣기</div>'+
    '<div class="m dim">간편인증 화면을 자동으로 채우는 데 씁니다. 이 맥에만 저장되고 채팅에는 남지 않아요.</div>'+
    '<div class="ho-bar"><input id="id-name" placeholder="이름"></div>'+
    '<div class="ho-bar"><input id="id-birth" placeholder="생년월일 8자리 (19900101)"></div>'+
    '<div class="ho-bar"><input id="id-phone" placeholder="휴대폰 번호 (01012345678)"></div>'+
    '<div class="ho-bar"><button class="btn primary" id="id-save">저장</button></div>';
  w.appendChild(box); log.appendChild(w); scrollDown();
  document.getElementById('id-save').onclick=async ()=>{
    const b=document.getElementById('id-birth').value.trim();
    const p=document.getElementById('id-phone').value.trim();
    const n=document.getElementById('id-name').value.trim();
    if(!n||!b||!p){ alert('세 칸을 다 넣어 주세요'); return; }
    const r=await fetch('/api/identity',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({name:n,birth:b,phone:p})});
    const j=await r.json();
    if(j.ok){ box.closest('.row').remove(); bubble('sys','본인 정보를 저장했어요. 이제 「내 정보로 채우기」가 됩니다.'); }
    else alert('저장하지 못했어요');
  };
}

function startLive(box){
  const img=document.getElementById('ho-img');
  const cur=document.getElementById('ho-cur');
  if(!img) return;
  let meta={w:null,h:null};
  const refresh=async()=>{
    try{
      const r=await fetch('/api/shotmeta'); meta=await r.json();
      if(meta&&meta.url) cur.textContent=meta.url;
      if(img._dragging) return;   // 끄는 동안에는 그림을 바꾸지 않는다
      const nx=new Image(); nx.onload=()=>{ img.src=nx.src; }; nx.src='/shot.png?t='+Date.now();
    }catch(e){}
  };
  refresh();
  stopLive(); hoTimer=setInterval(refresh,2000);

  // 그림을 누르면 그 좌표의 크롬을 누른다(그림 크기 → 실제 화면 크기로 환산)
  img.style.cursor='pointer';
  img.addEventListener('click', async (ev)=>{
    if(img._dragSent && Date.now()-img._dragSent<900) return;   // 끌기였으면 클릭으로 또 보내지 않는다
    const rect=img.getBoundingClientRect();
    const w=meta.w||img.naturalWidth, h=meta.h||img.naturalHeight;
    const x=(ev.clientX-rect.left)/rect.width*w;
    const y=(ev.clientY-rect.top)/rect.height*h;
    img.style.opacity='.6';
    await interact({kind:'click',x:Math.round(x),y:Math.round(y)});
    setTimeout(()=>{img.style.opacity='1';refresh();},350);
  });
  // 끌기(드래그)도 전달한다 — 캡차 퍼즐처럼 누른 채 옮기는 조작 
  {
    let d0=null, moved=false;
    const toXY=(ev)=>{const r=img.getBoundingClientRect(); const w=meta.w||img.naturalWidth, h=meta.h||img.naturalHeight;
      return [Math.round((ev.clientX-r.left)/r.width*w), Math.round((ev.clientY-r.top)/r.height*h)];};
    img.style.touchAction='none';
    img.addEventListener('pointerdown', (ev)=>{
      if(ev.button!==0) return;
      moved=false; d0=toXY(ev); img._dragging=true;
      try{ img.setPointerCapture(ev.pointerId); }catch(e){}
    });
    img.addEventListener('pointermove', (ev)=>{ if(!d0) return; const p=toXY(ev);
      if(Math.abs(p[0]-d0[0])+Math.abs(p[1]-d0[1])>6) moved=true; });
    img.addEventListener('pointerup', async (ev)=>{
      if(!d0) return; const a=d0; d0=null; img._dragging=false;
      if(!moved) return;
      const b=toXY(ev);
      img._dragSent=Date.now();
      img.style.opacity='.6';
      await interact({kind:'drag', x1:a[0], y1:a[1], x2:b[0], y2:b[1]});
      setTimeout(()=>{img.style.opacity='1'; refresh();}, 350);
    });
    img.addEventListener('pointercancel', ()=>{ d0=null; img._dragging=false; });
  }
  document.getElementById('ho-go').onclick=async ()=>{
    const u=document.getElementById('ho-url').value.trim();
    if(!u) return;
    await interact({kind:'goto',url:u});
    setTimeout(refresh,600);
  };
  document.getElementById('ho-enter').onclick=async ()=>{
    await interact({kind:'key',key:'Enter'}); setTimeout(refresh,400);
  };
  document.getElementById('ho-back').onclick=async ()=>{
    await interact({kind:'key',key:'Alt+Left'}); setTimeout(refresh,500);
  };
  document.getElementById('ho-url').addEventListener('keydown',(e)=>{
    if(e.key==='Enter'){e.preventDefault();document.getElementById('ho-go').click();}
  });
  // 본인인증 자동 입력: 이름·생년월일·휴대폰·전체동의
  const fillBtn=document.getElementById('ho-fill');
  if(fillBtn) fillBtn.onclick=async ()=>{
    fillBtn.disabled=true; const old=fillBtn.textContent; fillBtn.textContent='채우는 중…';
    try{
      const r=await fetch('/api/autofill',{method:'POST'});
      const j=await r.json();
      if(j.ok){
        const got=(j.result&&j.result.filled)||[];
        fillBtn.textContent = got.length ? ('채움: '+got.join(', ')) : '채울 칸을 못 찾았어요';
      } else if(j.error==='no_identity'){
        fillBtn.textContent='정보를 먼저 넣어 주세요';
        showIdentityForm();
      } else {
        fillBtn.textContent='못 채웠어요';
      }
    }catch(e){ fillBtn.textContent='못 채웠어요'; }
    setTimeout(()=>{fillBtn.disabled=false;fillBtn.textContent=old;refresh();},2200);
  };
  // 인증 요청 / 카카오톡: 채우기 → 수단 선택 → 다시 채우기 → 요청 을 한 번에
  const verify=async (method, btn)=>{
    const old=btn.textContent; btn.disabled=true; btn.textContent='하는 중…';
    try{
      const r=await fetch('/api/verify',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({method:method||'',request:true})});
      const j=await r.json();
      if(j.ok){
        const log=(j.result&&j.result.log)||[];
        const done=log.some(x=>x.indexOf('요청 완료')>=0);
        btn.textContent = done ? '요청 보냄' : '요청 못 누름';
        if(!done) console.log('verify log', log);
      } else if(j.error==='no_identity'){ btn.textContent='정보 먼저'; showIdentityForm(); }
      else btn.textContent='안 됨';
    }catch(e){ btn.textContent='안 됨'; }
    setTimeout(()=>{btn.disabled=false;btn.textContent=old;refresh();},2500);
  };
  const reqB=document.getElementById('ho-request'), kakB=document.getElementById('ho-kakao');
  if(reqB) reqB.onclick=(e)=>verify('', e.currentTarget);
  if(kakB) kakB.onclick=(e)=>verify('카카오톡', e.currentTarget);
}

/* ---------- 보내기 ---------- */
/* ---------- 사진·파일 첨부 ---------- */
let pendingFiles=[];
const fileEl=document.getElementById('file');
const attachList=document.getElementById('attachlist');
document.getElementById('attach').onclick=()=>fileEl.click();
fileEl.onchange=()=>{
  for(const f of fileEl.files) pendingFiles.push(f);
  fileEl.value='';
  renderAttach();
};

/* ---------- 붙여넣기(클립보드)로 첨부 ----------
   스크린샷을 복사한 뒤 입력창에서 Ctrl/⌘+V 하면 바로 첨부된다.
   파일 탐색기에서 복사한 파일은 clipboardData.files 로 들어오고,
   캡처 도구가 이미지로 넣은 것은 items 의 image/* 로 들어온다. */
const PASTE_MAX = 25*1024*1024;
function stampName(){
  const d=new Date(), p=x=>String(x).padStart(2,'0');
  return '붙여넣기-'+d.getFullYear()+p(d.getMonth()+1)+p(d.getDate())+'-'+p(d.getHours())+p(d.getMinutes())+p(d.getSeconds());
}
function addPastedFiles(list){
  let added=0, tooBig=0;
  for(const f of list){
    if(!f) continue;
    if(f.size>PASTE_MAX){ tooBig++; continue; }
    let file=f;
    if(!file.name || file.name==='image.png' || file.name==='blob'){
      const ext=(file.type&&file.type.split('/')[1])||'png';
      file=new File([file], stampName()+'.'+ext.replace('jpeg','jpg'), {type:file.type||'image/png'});
    }
    pendingFiles.push(file); added++;
  }
  if(added) renderAttach();
  if(tooBig) toast(tooBig+'개는 25MB 를 넘어 빠졌어요');
  return added;
}
function handlePaste(e){
  const cd=e.clipboardData;
  if(!cd) return;
  const files=[];
  if(cd.files && cd.files.length){
    for(const f of cd.files) files.push(f);
  } else if(cd.items){
    for(const it of cd.items){
      if(it.kind==='file'){ const f=it.getAsFile(); if(f) files.push(f); }
    }
  }
  if(!files.length) return;
  e.preventDefault();
  addPastedFiles(files);
}
goalEl.addEventListener('paste', handlePaste);
document.addEventListener('paste', (e)=>{
  const t=e.target;
  if(t===goalEl) return;
  if(t && (t.tagName==='INPUT' || t.tagName==='TEXTAREA' || t.isContentEditable)) return;
  handlePaste(e);
});

function fmtSize(n){
  if(n<1024) return n+'B';
  if(n<1024*1024) return (n/1024).toFixed(0)+'KB';
  return (n/1024/1024).toFixed(1)+'MB';
}
function renderAttach(){
  attachList.innerHTML='';
  if(!pendingFiles.length){ attachList.setAttribute('hidden',''); return; }
  attachList.removeAttribute('hidden');
  pendingFiles.forEach((f,i)=>{
    const d=document.createElement('div'); d.className='afile';
    if(f.type&&f.type.startsWith('image/')){
      const im=document.createElement('img');
      im.src=URL.createObjectURL(f);
      d.appendChild(im);
    }
    const nm=document.createElement('span'); nm.className='nm';
    nm.textContent=f.name; d.appendChild(nm);
    const sz=document.createElement('span'); sz.style.color='var(--ink-3)';
    sz.textContent=fmtSize(f.size); d.appendChild(sz);
    const x=document.createElement('button'); x.textContent='×'; x.setAttribute('aria-label','빼기');
    x.onclick=()=>{pendingFiles.splice(i,1);renderAttach();};
    d.appendChild(x);
    attachList.appendChild(d);
  });
}
async function uploadFiles(files){
  const fd=new FormData();
  files.forEach(f=>fd.append('files',f,f.name));
  const r=await fetch('/api/upload',{method:'POST',body:fd});
  if(!r.ok) throw new Error('upload '+r.status);
  return await r.json();
}

function send(showText){
  // 버튼 onclick 이 이벤트 객체를 넘기면 말풍선에 [object PointerEvent] 가 찍힌다
  if(typeof showText!=='string') showText='';
  const text=goalEl.value.trim();
  const files=pendingFiles.slice();
  if(!text&&!files.length) return;
  document.querySelectorAll('.chip').forEach(n=>n.remove());
  const empty=log.querySelector('.empty'); if(empty) empty.remove();
  goalEl.value=''; goalEl.style.height='auto';
  pendingFiles=[]; renderAttach();
  lastUserText=text;
  // 답장 대상은 보내기 전에 먼저 붙잡아 둔다(아래에서 칩을 지우기 때문)
  const quoted=replyTo?('\n\n[답장 대상 · '+(replyTo.role==='user'?'내 말':'맥클의 앞선 답')+']\n'+replyTo.text):'';
  const quoteShow=quoted?('\n↪ '+quoted.trim().split('\n').pop().slice(0,80)):'';
  bubble('user',(showText||text)+(quoteShow||'')+(files.length?('\n📎 '+files.map(f=>f.name).join(', ')):''),Date.now()/1000);
  if(replyTo) clearReplyTo();
  // 사이드 채팅이 '새 대화'면 첫 메시지로 이름을 붙인다
  if(curThread!=='main' && (curThreadTitle||'새 대화')==='새 대화' && text){
    const auto=text.replace(/\s+/g,' ').slice(0,24);
    fetch('/api/threads/rename',{method:'POST',
      headers:{'Content-Type':'application/x-www-form-urlencoded'},
      body:new URLSearchParams({slug:curThread,title:auto})})
     .then(()=>{ curThreadTitle=auto; renderThreadBar(); }).catch(()=>{});
  }
  const start=(paths)=>{
    // 화면에 보인 그대로를 shown 으로 함께 보낸다(새로고침해도 지시문이 드러나지 않게)
    const body={goal:(text||'이 첨부를 읽고 무엇인지 알려줘')+quoted, thread:curThread,
      shown:(showText||text)+(quoteShow||'')};
    if(paths&&paths.length) body.files=JSON.stringify(paths);
    // 지금 작업이 돌고 있으면 큐에 쌓지 않고 그 작업에 바로 전한다
    if(busy) body.followup='1';
    fetch('/task',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
      body:new URLSearchParams(body)})
     .then(r=>r.json()).then(j=>{
       if(!j.id){ bubble('sys','작업을 시작하지 못했어요. 잠시 뒤 다시 보내 주세요.'); return; }
       if(j.note){
         toast('일하는 중에 전달했어요');
         // 내 말을 진행 카드 아래로 내려 '내 말 → 답' 순서를 지킨다
         const pr=curJob?log.querySelector('.progress-row[data-job="'+curJob+'"]'):null;
         if(pr){ log.appendChild(pr); scrollDown(); }
       }
       else if(j.queued || busy){ toast('지금 하던 일이 끝나면 이어서 할게요'); }
       else { attachJob(j.id); }
     }).catch(()=>{
       bubble('sys','맥클에 닿지 못했어요. 연결을 확인하고 다시 보내 주세요.');
       setStat('','준비됨');
     });
  };
  if(!files.length){ start(null); return; }
  setStat('run','올리는 중');
  uploadFiles(files).then(j=>{ setStat('','준비됨'); start(j.paths||[]); })
    .catch(()=>{ setStat('','준비됨');
      bubble('sys','파일을 올리지 못했어요. 크기를 줄이거나 다시 보내 주세요.'); });
}
sendBtn.onclick=()=>send();
goalEl.addEventListener('keydown',e=>{ if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();send();} });
goalEl.addEventListener('input',()=>{goalEl.style.height='auto';
  goalEl.style.height=Math.min(goalEl.scrollHeight,132)+'px';});
goalEl.addEventListener('focus',()=>{
  // 키보드가 올라오는 동안 iOS 가 문서를 스크롤한다. 몇 차례 되돌린다.
  [0,80,200,380,600].forEach(ms=>setTimeout(()=>{
    if((window.scrollY||0)!==0) window.scrollTo(0,0);
    window.dispatchEvent(new Event('resize'));
  },ms));
  setTimeout(()=>scrollDown(true),320);
});
goalEl.addEventListener('blur',()=>{
  setTimeout(()=>{
    document.body.classList.remove('kbopen');
    document.documentElement.style.setProperty('--vvt','0px');
  },120);
});
// 모바일에서 키보드가 올라오면 화면이 줄어든다 — 그때 마지막 대화를 유지
if(window.visualViewport){
  window.visualViewport.addEventListener('resize',()=>{setTimeout(()=>scrollDown(),200);});
}

/* ---------- 대화 검색 ---------- */
const searchBar=document.getElementById('searchbar');
const qEl=document.getElementById('q');
const qCount=document.getElementById('qcount');
let qText='';
function applySearch(){
  const q=qText.trim().toLowerCase();
  let shown=0, total=0;
  log.querySelectorAll('.row').forEach(r=>{
    // 진행 카드('무슨 일을 했는지')는 검색 대상이 아니다.
    // 예전엔 return 만 해서 숨기지도 않았다 → "7개"라고 세면서
    // 진행 카드가 그대로 남아 화면이 지저분했다.
    if(r.querySelector('.steps') || r.classList.contains('progress-row')){
      r.classList.toggle('hide', !!q);
      return;
    }
    total++;
    const hit = !q || (r.innerText||'').toLowerCase().includes(q);
    r.classList.toggle('hide', !hit);
    if(hit) shown++;
  });
  qCount.textContent = q ? (shown+'개') : '';
}
/* ---------- 새로고침 ---------- */
/* 홈화면 앱(standalone)에는 브라우저 새로고침이 없다.
   현재 탭만 다시 불러오고, 대화면에서는 기록을 다시 받아 그린다. */
const reloadBtn=document.getElementById('reload-btn');
/* 페이지 전체를 다시 불러온다.
   서버에서 화면을 고쳤을 때(업데이트) 홈화면 앱에는 브라우저 새로고침이 없어서
   이 단추가 유일한 길이다. 기록만 다시 받는 것으로는 새 화면이 안 나온다. */
reloadBtn.onclick=()=>{
  reloadBtn.classList.remove('spin'); void reloadBtn.offsetWidth; reloadBtn.classList.add('spin');
  try{ sessionStorage.setItem('maccle.tab', curTab||'chat'); }catch(e){}
  setTimeout(()=>{ location.reload(); }, 120);
};
/* 캐시까지 지우고 새로고침.
   새 화면을 올렸는데 예전 화면이 계속 보이면, 브라우저·홈화면 앱이 예전
   파일을 캐시에서 꺼내 쓰는 것이다. 저장소(cache/localStorage 아님)·서비스워커·
   HTTP 캐시를 비우고 주소에 새 표식을 붙여 다시 연다.
   대화·설정 같은 localStorage 값은 지우지 않는다(사용자 데이터). */
const hardReloadBtn=document.getElementById('hardreload-btn');
hardReloadBtn.onclick=async ()=>{
  hardReloadBtn.classList.remove('spin'); void hardReloadBtn.offsetWidth; hardReloadBtn.classList.add('spin');
  try{ sessionStorage.setItem('maccle.tab', curTab||'chat'); }catch(e){}
  toast('캐시를 지우고 새로 불러오는 중…');
  try{
    if(window.caches){ const ks=await caches.keys(); await Promise.all(ks.map(k=>caches.delete(k))); }
  }catch(e){}
  try{
    if(navigator.serviceWorker){
      const rs=await navigator.serviceWorker.getRegistrations();
      await Promise.all(rs.map(r=>r.unregister()));
    }
  }catch(e){}
  setTimeout(()=>{
    // 주소에 표식을 붙여 브라우저 HTTP 캐시도 건너뛰게 한다
    const u=new URL(location.href);
    u.searchParams.set('fresh', String(Date.now()));
    location.replace(u.toString());
  }, 260);
};
/* 당겨서 새로고침(iOS 는 standalone 에서 기본으로 안 된다)
   ★ 여기서 window.scrollY 만 보면 안 된다. 대화는 #log 안에서 스크롤되고
   window 는 늘 0 이라, 지난 대화를 읽으려고 위로 올릴 때(손가락은 아래로)
   그 동작이 '당겨서 새로고침'으로 잡혀 화면이 통째로 다시 불러와졌다.
   실제로 스크롤되는 상자가 맨 위일 때만 무장한다. */
function scrollerAt(){
  const cv=document.getElementById('chatview');
  const pv=document.getElementById('pageview');
  if(cv && getComputedStyle(cv).display!=='none') return document.getElementById('log');
  if(pv && getComputedStyle(pv).display!=='none') return pv;
  return null;
}
function atVeryTop(){
  const el=scrollerAt();
  if(el) return el.scrollTop<=0;
  return (window.scrollY||document.documentElement.scrollTop)<=0;
}
let pullY=null, pullT=0;
document.addEventListener('touchstart',e=>{
  pullY=null;
  if(e.touches.length!==1) return;
  if(!atVeryTop()) return;            // 스크롤된 상태면 당김 새로고침이 아니다
  pullY=e.touches[0].clientY; pullT=Date.now();
},{passive:true});
document.addEventListener('touchend',e=>{
  if(pullY==null) return;
  const dy=(e.changedTouches[0]?e.changedTouches[0].clientY:pullY)-pullY;
  const fast=Date.now()-pullT<900;
  pullY=null;
  // 끝나는 순간에도 맨 위여야 한다(중간에 스크롤됐으면 취소)
  if(dy>90 && fast && atVeryTop()){ reloadBtn.click(); }
},{passive:true});

document.getElementById('search-btn').onclick=()=>{
  const open=searchBar.hasAttribute('hidden');
  if(open){
    searchBar.removeAttribute('hidden');
    go('chat');
    qEl.focus();
  } else {
    searchBar.setAttribute('hidden','');
    qText=''; qEl.value=''; applySearch();
  }
};
document.getElementById('qclose').onclick=()=>{
  searchBar.setAttribute('hidden',''); qText=''; qEl.value=''; applySearch();
};
qEl.addEventListener('input',()=>{ qText=qEl.value; applySearch(); });
qEl.addEventListener('keydown',e=>{ if(e.key==='Escape'){ document.getElementById('qclose').click(); } });

/* ---------- 탭 ---------- */
const TAB_TITLE={chat:'대화',lib:'보관함',idea:'제안',app:'앱',mem:'기억',goal:'목표',sch:'예약',set:'설정'};
function setNav(which){
  document.querySelectorAll('#tabbar button').forEach(b=>b.classList.toggle('on',b.dataset.tab===which));
  // PC 헤더가 비지 않게 지금 탭 이름을 CSS 변수로 넘긴다
  try{ document.documentElement.style.setProperty('--ptitle','"'+ (TAB_TITLE[which]||'대화') +'"'); }catch(e){}
}
let curTab=(()=>{ try{ return sessionStorage.getItem('maccle.tab')||'chat'; }catch(e){ return 'chat'; } })();
let curThread=(()=>{ try{ return sessionStorage.getItem('maccle.thread')||'main'; }catch(e){ return 'main'; } })();
let curThreadTitle='기본 채팅';
function renderThreadBar(){
  const t=document.getElementById('chat-thread');
  if(!t) return;
  if(curThread==='main'){ t.hidden=true; t.innerHTML=''; return; }
  t.hidden=false;
  t.innerHTML='<span class="dot"></span><b>'+esc(curThreadTitle||'사이드 채팅')+'</b>'+
    '<button id="thread-exit">기본 채팅으로</button>';
  document.getElementById('thread-exit').onclick=()=>{ setThread('main','기본 채팅'); };
}
function setThread(slug,title){
  curThread=slug||'main';
  curThreadTitle=title||'기본 채팅';
  try{ sessionStorage.setItem('maccle.thread',curThread); }catch(e){}
  renderThreadBar();
  if(curTab==='chat' && document.getElementById('log')) loadHistory();
}
let savedLogTop=null;
function go(which, opts){
  const toBottom=!!(opts&&opts.bottom);
  // 대화를 숨겼다 다시 보이면 브라우저가 스크롤 위치를 0으로 되돌린다.
  // 떠나기 전 위치를 기억해 두었다가 그대로 돌려놓는다.
  if(which!=='chat' && curTab==='chat' && log) savedLogTop=log.scrollTop;
  // 다른 탭에서 새로 생긴 항목으로 갈 때는 옛 위치를 되돌리면 엉뚱한 곳에 선다.
  if(toBottom) savedLogTop=null;
  curTab=which;
  setNav(which);
  stopTabTimers(which);
  // 다른 탭으로 가면 검색줄은 접는다(대화에만 있는 기능)
  if(which!=='chat' && searchBar && !searchBar.hasAttribute('hidden')){
    searchBar.setAttribute('hidden',''); qText=''; qEl.value=''; applySearch();
  }
  if(which==='chat'){
    chatview.style.display='flex'; pageview.classList.remove('on');
    // 스레드가 바뀌었을 수 있으니 띠도 다시 그린다
    renderThreadBar();
    const keep = savedLogTop;
    savedLogTop = null;
    loadHistory().then(()=>{
      if(toBottom){
        // 방금 특정 카드에 초점을 맞췄으면 바닥으로 끌어내리지 않는다
        const justFocused=Date.now()-lastFocusTs<600;
        if(!justFocused){
          jumpScroll(log.scrollHeight);
          setTimeout(()=>{ if(Date.now()-lastFocusTs>=600) jumpScroll(log.scrollHeight); },120);
        }
      }
      else if(keep!=null) jumpScroll(keep);
    });
    return;
  }
  chatview.style.display='none'; pageview.classList.add('on'); pageview.scrollTop=0;
  if(which==='lib') loadLib();
  else if(which==='mem') loadMem();
  else if(which==='idea') loadIdeas();
  else if(which==='app') loadApps();
  else if(which==='goal') loadGoals();
  else if(which==='sch') loadSched();
  else loadSettings();
}
document.querySelectorAll('#tabbar button').forEach(b=>b.onclick=()=>go(b.dataset.tab));
// 탭을 떠나면 그 탭에서만 쓰는 타이머를 멈춘다. 안 멈추면 설정 탭을 나와도
// 15초마다 게스트 목록을, 3초마다 화면 미리보기를 계속 받아 댄다(발견).
function stopTabTimers(which){
  if(which!=='set'){
    if(typeof guestTimer!=='undefined' && guestTimer){ clearInterval(guestTimer); guestTimer=null; }
    if(typeof shotTimer!=='undefined' && shotTimer){ clearInterval(shotTimer); shotTimer=null; }
  }
}

/* ---------- 보관함 ---------- */
function fmtDate(ts){
  const d=new Date((ts||0)*1000);
  const p=n=>String(n).padStart(2,'0');
  return d.getFullYear()+'.'+p(d.getMonth()+1)+'.'+p(d.getDate())+' '+p(d.getHours())+':'+p(d.getMinutes());
}
function fmtBytes(n){
  if(!n) return '';
  if(n<1024) return n+'B';
  if(n<1024*1024) return (n/1024).toFixed(0)+'KB';
  return (n/1024/1024).toFixed(1)+'MB';
}
let LIB_SEG='art', LIB_ITEMS=[];
const IMG_EXT=['png','jpg','jpeg','gif','webp','svg'];
function libIsMedia(it){ return IMG_EXT.includes((it.ext||'').toLowerCase()); }
function libDay(ts){
  const d=new Date((ts||0)*1000); const now=new Date();
  const same=(a,b)=>a.getFullYear()===b.getFullYear()&&a.getMonth()===b.getMonth()&&a.getDate()===b.getDate();
  if(same(d,now)) return '오늘';
  const y=new Date(now); y.setDate(now.getDate()-1);
  if(same(d,y)) return '어제';
  return d.getFullYear()+'. '+(d.getMonth()+1)+'. '+d.getDate()+'.';
}
function libRender(){
  const box=document.getElementById('libbox'); if(!box) return;
  const seg=document.getElementById('libseg');
  if(seg){ seg.querySelectorAll('button').forEach(b=>b.classList.toggle('on',b.dataset.seg===LIB_SEG)); }
  const rows=LIB_ITEMS.filter(it=> LIB_SEG==='media' ? libIsMedia(it) : true);
  if(!rows.length){
    box.className='empty';
    box.innerHTML = LIB_SEG==='media'
      ? '아직 만든 그림·사진이 없어요.<br>대화에서 "포스터 그려 줘", "이미지 만들어 줘" 하시면 여기에 쌓입니다.'
      : '아직 만든 파일이 없어요.<br>대화에서 "보고서 만들어 줘", "표로 정리해 줘" 하시면 여기에 쌓입니다.';
    return;
  }
  box.className=''; box.innerHTML='';
  // 날짜별 묶음
  let curDay=null, grid=null;
  for(const it of rows){
    const day=libDay(it.ts);
    if(day!==curDay){
      curDay=day;
      const h=document.createElement('div'); h.className='libday'; h.textContent=day;
      box.appendChild(h);
      grid=document.createElement('div'); grid.className='libgrid';
      box.appendChild(grid);
    }
    const a=document.createElement('a');
    a.className='libitem'; a.href='/out/'+encodeURIComponent(it.name);
    a.target='_blank'; a.rel='noopener';
    const ext=(it.ext||'').toLowerCase();
    const isImg=IMG_EXT.includes(ext);
    a.innerHTML='<div class="li-thumb">'+
      (isImg? '<img src="/out/'+encodeURIComponent(it.name)+'" loading="lazy" alt="">'
            : '<span class="li-ico">'+fileIcon(ext)+'</span>')+
      '<button class="li-del" aria-label="지우기" title="지우기">✕</button>'+
      '</div>'+
      '<div class="li-name">'+esc(it.name.replace(/_[0-9]{4}-[0-9]{6}\.[a-z0-9]+$/i,''))+'</div>'+
      '<div class="li-meta">'+esc((ext||'file').toUpperCase())+' · '+fmtBytes(it.size)+
      ' · '+fmtDate(it.ts)+'</div>';
    const db=a.querySelector('.li-del');
    if(db){
      db.onclick=(ev)=>{
        ev.preventDefault(); ev.stopPropagation();
        if(!confirm('이 파일을 보관함에서 지울까요?\n(휴지통으로 옮겨 되돌릴 수 있어요)')) return;
        fetch('/api/library/delete',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
          body:new URLSearchParams({name:it.name})}).then(r=>r.json()).then(j=>{
            if(!j.ok){ toast(j.reason||'지우지 못했어요'); return; }
            const i=LIB_ITEMS.findIndex(x=>x.name===it.name); if(i>=0) LIB_ITEMS.splice(i,1);
            libRender(); toast('보관함에서 지웠어요');
          }).catch(()=>toast('지우지 못했어요'));
      };
    }
    grid.appendChild(a);
  }
}
function loadLib(){
  pageview.innerHTML='<h2 class="page-h">보관함</h2>'+
    '<p class="page-sub">제가 만들어 드린 파일과 그림이에요. 누르면 바로 열립니다.</p>'+
    '<div class="libseg" id="libseg">'+
      '<button data-seg="art" class="on" onclick="LIB_SEG=\'art\';libRender()">아티팩트</button>'+
      '<button data-seg="media" onclick="LIB_SEG=\'media\';libRender()">미디어</button>'+
    '</div>'+
    '<div id="libbox" class="empty">불러오는 중…</div>';
  fetch('/api/library').then(r=>r.json()).then(d=>{
    LIB_ITEMS=(d&&Array.isArray(d.items))?d.items:[];
    libRender();
  }).catch(e=>{
    const b=document.getElementById('libbox'); if(b) b.innerHTML='목록을 불러오지 못했어요.';
  });
}

/* ---------- 오늘 맡겨 볼 일 ---------- */
let ideaCat='전체';
let ideaPoll=null, IDEA_GEN=false;
let ideaFp='', ideaPollN=0, ideaFpItems=[];
function ideaSig(list){
  return (list||[]).map(x=>x.id||x.title).join('|');
}
function syncIdeaBtn(){
  const rf=document.querySelector('.idea-refresh');
  if(!rf) return;
  rf.classList.toggle('busy',IDEA_GEN);
  rf.disabled=IDEA_GEN;
  const sp=rf.querySelector('span');
  if(sp) sp.textContent=IDEA_GEN?'새 제안 만드는 중…':'새 제안 만들기';
}
function loadIdeas(refresh){
  const first = !pageview.querySelector('.idea');
  if(first && !refresh){
    pageview.innerHTML='<h2 class="page-h">오늘 맡겨 볼 일</h2>'+
      '<p class="page-sub">제가 지금 상황을 보고 준비해 둔 일이에요. 누르면 그대로 맡깁니다.</p>'+
      '<div class="empty">불러오는 중…</div>';
  }
  if(refresh){
    IDEA_GEN=true; ideaPollN=0; syncIdeaBtn();
    const b=document.querySelector('.idea-refresh');
    if(b){ b.classList.add('busy'); const sp=b.querySelector('span');
      if(sp) sp.textContent='새 제안 만드는 중…'; }
  }
  fetch('/api/ideas'+(refresh?'?refresh=1':''),{cache:'no-store'})
    .then(r=>r.json()).then(d=>{
      const gen=!!d.generating;
      IDEA_GEN=gen;
      const all=Array.isArray(d.ideas)?d.ideas:[];
      // 새 목록이 왔는지 지문으로 본다.
      const sig=ideaSig(all);
      const changed = sig && sig!==ideaFp;

      if(gen){
        ideaPollN++;
        // 3초마다 다시 묻는다. 45회(약 2분 15초)까지.
        if(!ideaPoll) ideaPoll=setTimeout(()=>{ ideaPoll=null; loadIdeas(false); },3000);
        if(!all.length){
          pageview.innerHTML='<h2 class="page-h">오늘 맡겨 볼 일</h2>'+
            '<p class="page-sub">제가 지금 상황을 보고 준비해 둔 일이에요. 누르면 그대로 맡깁니다.</p>'+
            '<div class="empty">지금 제안을 만들고 있어요. 보통 30초~1분 걸려요.'+
            '<div class="chips"><button class="chip" onclick="loadIdeas(false)">다시 확인</button></div></div>';
          return;
        }
      } else if(ideaPoll){ clearTimeout(ideaPoll); ideaPoll=null; }

      if(!all.length){
        pageview.innerHTML='<h2 class="page-h">오늘 맡겨 볼 일</h2>'+
          '<div class="empty">아직 준비된 제안이 없어요.'+
          '<div class="chips"><button class="chip" onclick="loadIdeas(true)">새로 만들기</button></div></div>';
        return;
      }

      // 화면 틀이 이미 있으면 목록만 갈아 끼운다(스크롤·버튼 위치 보존).
      const hasFrame = !!pageview.querySelector('.idea-refresh');
      if(!hasFrame){
        const cats=['전체'].concat(Array.isArray(d.categories)?d.categories:[]);
        let host='<h2 class="page-h">오늘 맡겨 볼 일</h2>'+
          '<p class="page-sub">제가 지금 상황을 보고 준비해 둔 일이에요. 누르면 그대로 맡깁니다.</p>'+
          '<div class="ideacats">';
        // ideas.CATEGORIES 와 정확히 맞춰야 한다. 어긋나면 모든 갈래가
        // 같은 ✨ 로 보여 구분이 안 된다(발견).
        const CAT_EMOJI={'전체':'🗂️','추천':'✨','혜택':'💰','생활 정리':'🏠',
          '찾기·조사':'🔎','예약·여행':'✈️','일정·알림':'⏰','문서·업무':'💼'};
        cats.forEach(c=>{
          const n=(c==='전체'?all.length:all.filter(x=>x.category===c).length);
          const em=CAT_EMOJI[c]||'•';
          host+='<button data-c="'+esc(c)+'" class="'+(c===ideaCat?'on':'')+'">'+em+' '+esc(c)+
                (n?' <span style="opacity:.55">'+n+'</span>':'')+'</button>';
        });
        host+='</div><div id="idealist"></div>'+
          '<button class="idea-refresh" onclick="loadIdeas(true)">'+
          '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 5v6h-6"/></svg>'+
          '<span>새 제안 만들기</span></button>';
        pageview.innerHTML=host;
        pageview.querySelectorAll('.ideacats button').forEach(b=>{
          b.onclick=()=>{ideaCat=b.dataset.c;
            pageview.querySelectorAll('.ideacats button').forEach(x=>x.classList.toggle('on',x===b));
            renderIdeas(all);};
        });
      }else{
        // 갈래 탭 숫자만 새로 고친다
        pageview.querySelectorAll('.ideacats button').forEach(b=>{
          const c=b.dataset.c;
          const n=(c==='전체'?all.length:all.filter(x=>x.category===c).length);
          const sp=b.querySelector('span'); if(sp) sp.textContent=n||'';
          b.onclick=()=>{ideaCat=c;
            pageview.querySelectorAll('.ideacats button').forEach(x=>x.classList.toggle('on',x===b));
            renderIdeas(all);};
        });
      }
      if(changed && ideaFp){
        // 이미 보던 목록이 있는데 새 목록이 왔을 때만 알린다.
        // '몇 개가 늘었는지'를 말해야 한다 — 전체 개수를 말하면
        // 새로 만든 게 없어도 늘어난 것처럼 들린다.
        const before=(ideaFpItems||[]).length;
        const added=Math.max(0, all.length-before);
        ideaFpItems=all.map(x=>x.id||x.title);
        if(added) toast('새 제안 '+added+'개를 더 준비했어요');
        else toast('새로 더할 제안이 없어요. 기존 제안을 그대로 뒀어요.');
      }
      if(changed) ideaFp=sig;
      else if(!ideaFp) ideaFp=sig;
      if(!ideaFpItems.length) ideaFpItems=all.map(x=>x.id||x.title);
      syncIdeaBtn();
      renderIdeas(all,true);
      if(refresh && !gen && !changed){
        toast('새로 더할 제안이 없었어요. 기존 제안을 그대로 뒀어요');
      }
    }).catch(()=>{
      IDEA_GEN=false; syncIdeaBtn();
      if(!pageview.querySelector('.idea-refresh')){
        pageview.innerHTML='<h2 class="page-h">오늘 맡겨 볼 일</h2>'+
          '<div class="empty">맥클에 닿지 못했어요.</div>';
      }else{ toast('불러오지 못했어요'); }
    });
}
const IDEA_PAGE=12;
let ideaShown=IDEA_PAGE;
function renderIdeas(all,keepShown){
  const host=document.getElementById('idealist');
  if(!host) return;
  let list=(ideaCat==='전체')?all.slice():all.filter(x=>x.category===ideaCat);
  if(!list.length) list=all.slice();
  // 남겨둔 카드는 늘 맨 위에 모아 둔다. 시간이 지나도 사라지지 않으니
  // 아래로 밀려 안 보이면 남겨 둔 의미가 없다.
  list.sort((a,b)=>(b.pinned?1:0)-(a.pinned?1:0));
  host.innerHTML='';
  if(!list.length){
    host.innerHTML='<div class="empty">이 갈래엔 지금 준비된 게 없어요.</div>'; return;
  }
  // 제안이 많이 쌓여도 한 번에 다 그리지 않는다. 카드마다 DOM을 만들면
  // 60개에서 탭 진입이 눈에 띄게 느려진다(지적).
  if(!keepShown) ideaShown=IDEA_PAGE;
  const slice=list.slice(0,ideaShown);
  slice.forEach(it=>{
    const d=el('div','idea li'+(it.pinned?' pinned':''));
    // 위: 제목과 갈래. 남긴 카드는 압정 표시를 제목 옆에 조그맣게 붙인다.
    const head=el('div','idea-head');
    const ttl=el('div','idea-t',esc(it.title));
    head.appendChild(ttl);
    const tag=el('span','idea-tag',esc(it.category||'추천'));
    head.appendChild(tag);
    if(it.pinned){
      const flag=el('span','idea-flag');
      flag.innerHTML='<svg viewBox="0 0 24 24" fill="currentColor" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"><path d="M12 17v5"/><path d="M9 3h6l-1 6 3 3v2H7v-2l3-3-1-6z"/></svg>';
      head.appendChild(flag);
    }
    d.appendChild(head);
    d.appendChild(el('div','idea-b',esc(it.body||'')));

    // 아래: '시작'이 넓게, 그 오른쪽에 아이콘 두 개를 나란히.
    const row=el('div','idea-row');
    const go=el('button','btn primary idea-go','시작');
    go.onclick=()=>takeIdea(it,go);
    row.appendChild(go);

    const icons=el('div','idea-icons');
    const pinb=el('button','idea-ic'+(it.pinned?' on':''));
    pinb.setAttribute('aria-label',it.pinned?'남겨두기 해제':'이 제안 남겨두기');
    pinb.title=it.pinned?'남겨두기 해제':'남겨두기';
    pinb.innerHTML='<svg viewBox="0 0 24 24" fill="'+(it.pinned?'currentColor':'none')+
      '" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'+
      '<path d="M12 17v5"/><path d="M9 3h6l-1 6 3 3v2H7v-2l3-3-1-6z"/></svg>';
    pinb.onclick=()=>{
      const want=!it.pinned;
      fetch('/api/ideas/pin',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
        body:new URLSearchParams({id:it.id,on:want?1:0})})
      .then(r=>r.json()).then(j=>{
        if(!j.ok){ toast('바꾸지 못했어요'); return; }
        it.pinned=want;
        renderIdeas(all,true);
        toast(want?'남겨뒀어요. 시간이 지나도 안 지워져요':'남겨두기를 풀었어요');
      }).catch(()=>toast('바꾸지 못했어요'));
    };
    icons.appendChild(pinb);

    const del=el('button','idea-ic danger');
    del.setAttribute('aria-label','이 제안 지우기');
    del.title='지우기';
    del.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M5 7h14M9 7V5.5A1.5 1.5 0 0 1 10.5 4h3A1.5 1.5 0 0 1 15 5.5V7"/><path d="M7 7l.8 12.1A1.9 1.9 0 0 0 9.7 21h4.6a1.9 1.9 0 0 0 1.9-1.9L17 7"/></svg>';
    del.onclick=()=>{
      fetch('/api/ideas/dismiss',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
        body:new URLSearchParams({id:it.id})})
      .then(r=>r.json()).then(j=>{
        const i=all.findIndex(x=>x.id===it.id); if(i>=0) all.splice(i,1);
        renderIdeas(all,true); toast('이 제안은 다시 만들지 않을게요');
      }).catch(()=>toast('지우지 못했어요'));
    };
    icons.appendChild(del);
    row.appendChild(icons);
    d.appendChild(row);
    host.appendChild(d);
  });
  if(list.length>ideaShown){
    const more=el('button','idea-more');
    more.textContent='제안 더 보기 ('+ideaShown+'/'+list.length+')';
    more.onclick=()=>{ ideaShown+=IDEA_PAGE*2; renderIdeas(all,true); };
    host.appendChild(more);
  }
}
function takeIdea(it,btn){
  btn.disabled=true; btn.textContent='맡기는 중…';
  fetch('/task',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
    body:new URLSearchParams({goal:it.request, shown:it.request})})
   .then(r=>r.json()).then(j=>{
     if(!j.id){ btn.disabled=false; btn.textContent='이 일 맡기기'; toast('시작하지 못했어요'); return; }
     // 맡긴 그 말풍선이 화면에 보이는 자리로 간다(옛 위치 복원 금지)
     go('chat',{bottom:true});
     const ub=bubble('user',it.request,Date.now()/1000);
     try{ const lr=log.getBoundingClientRect(), ur=ub.getBoundingClientRect();
       jumpScroll(Math.max(0, log.scrollTop + (ur.top - lr.top) - 8)); }catch(e){}
     if(j.queued) toast('지금 하던 일이 끝나면 이어서 할게요');
     else attachJob(j.id);
   }).catch(()=>{ btn.disabled=false; btn.textContent='이 일 맡기기';
     toast('맥클에 닿지 못했어요'); });
}

/* ---------- 미니앱 ---------- */
function loadApps(){
  pageview.innerHTML=
    '<h2 class="page-h">앱</h2>'+
    '<p class="page-sub">말로 시키면 작은 앱을 만들어 드려요. 기록은 앱을 다시 열어도 남습니다.</p>'+
    '<div class="apphero">'+
      '<textarea id="appreq" placeholder="예: 매일 쓰는 식단 기록장 만들어 줘. 끼니·메뉴·칼로리 적고 하루 합계 보이게."></textarea>'+
      '<button class="btn primary" id="appmake">앱 만들기</button>'+
      '<div class="apphint">만드는 데 30초쯤 걸려요. 다 되면 아래 목록에 생깁니다.</div>'+
    '</div>'+
    '<div id="applist"><div class="card-m dim">불러오는 중…</div></div>';
  const btn=document.getElementById('appmake');
  const req=document.getElementById('appreq');
  btn.onclick=()=>makeApp(btn,req);
  loadAppList();
}
function loadAppList(){
  const host=document.getElementById('applist');
  if(!host) return;
  fetch('/api/apps').then(r=>r.json()).then(d=>{
    const apps=d.apps||[];
    if(!apps.length){
      host.innerHTML='<div class="empty">아직 만든 앱이 없어요.<br>위에 무엇을 하고 싶은지 적어 보세요.</div>';
      return;
    }
    host.innerHTML='<div class="appgrid"></div>';
    const grid=host.querySelector('.appgrid');
    apps.forEach(a=>{
      const card=el('a','appcard');
      card.href='javascript:void(0)';
      card.innerHTML='<div class="appico">'+esc(a.icon||'🧩')+'</div>'+
        '<div class="appmeta"><div class="appname">'+esc(a.title||a.slug)+'</div>'+
        '<div class="appdesc">'+esc(a.desc||'')+'</div></div>';
      const del=el('button','appdel');
      del.setAttribute('aria-label','이 앱 지우기');
      del.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><path d="M5 7h14M9 7V5.5A1.5 1.5 0 0 1 10.5 4h3A1.5 1.5 0 0 1 15 5.5V7"/><path d="M7 7l.8 12.1A1.9 1.9 0 0 0 9.7 21h4.6a1.9 1.9 0 0 0 1.9-1.9L17 7"/></svg>';
      del.onclick=(e)=>{e.preventDefault();e.stopPropagation();
        if(!confirm('「'+(a.title||a.slug)+'」 앱과 그 안의 기록을 지울까요?')) return;
        fetch('/api/apps/delete',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
          body:new URLSearchParams({slug:a.slug})})
        .then(r=>r.json()).then(j=>{ loadAppList(); toast('지웠어요'); })
        .catch(()=>toast('지우지 못했어요'));
      };
      card.onclick=()=>openApp(a);
      card.appendChild(del);
      grid.appendChild(card);
    });
  }).catch(()=>{ if(host) host.innerHTML='<div class="empty">불러오지 못했어요.</div>'; });
}
function makeApp(btn,reqEl){
  const req=(reqEl.value||'').trim();
  if(!req){ toast('무엇을 하는 앱인지 적어 주세요'); reqEl.focus(); return; }
  btn.disabled=true; btn.textContent='만드는 중…';
  fetch('/api/apps',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
    body:new URLSearchParams({req})})
   .then(r=>r.json()).then(j=>{
     btn.disabled=false; btn.textContent='앱 만들기';
     if(!j.ok){ toast(j.reason||'만들지 못했어요'); return; }
     reqEl.value='';
     toast('「'+(j.app.title||'앱')+'」 만들었어요');
     loadAppList();
   }).catch(()=>{ btn.disabled=false; btn.textContent='앱 만들기'; toast('맥클에 닿지 못했어요'); });
}
let appSlug=null;
function openApp(a){
  appSlug=a.slug;
  document.getElementById('apptitle').textContent=a.title||a.slug;
  const f=document.getElementById('appframe');
  f.src='/app/'+encodeURIComponent(a.slug)+'?t='+Date.now();
  document.getElementById('appview').classList.add('on');
  try{ sessionStorage.setItem('maccle.app', a.slug); }catch(e){}
}
function closeApp(){
  document.getElementById('appview').classList.remove('on');
  document.getElementById('appframe').src='about:blank';
  appSlug=null;
  try{ sessionStorage.removeItem('maccle.app'); }catch(e){}
}
document.getElementById('appback').onclick=closeApp;
document.getElementById('appreload').onclick=()=>{
  const f=document.getElementById('appframe');
  if(appSlug) f.src='/app/'+encodeURIComponent(appSlug)+'?t='+Date.now();
};

/* ---------- 기억 ---------- */
let memSecs=[];       // [{title, items:[...]}] — 화면에서 고친 구조
let memRaw='';        // 서버 원문(원문 편집용)
let memQ='';          // 기억 검색어
let memClosed={};     // 접어 둔 섹션 {title:true}
function cleanMd(t){
  // 화면에 보일 때는 **, `, - 같은 표시를 걷어낸다
  let x=(t||'').replace(/\*\*([^*]+)\*\*/g,'<em>$1</em>').replace(/`([^`]+)`/g,'$1');
  x=x.replace(/\[([^\]]+)\]\([^)]*\)/g,'$1');
  return x;
}
function parseMem(text){
  const secs=[]; let cur=null;
  (text||'').split('\n').forEach(ln=>{
    const t=ln.trim();
    if(!t || t.startsWith('<!--')) return;
    if(/^##\s+/.test(t)){ cur={title:t.replace(/^##\s+/,'').trim(),items:[]}; secs.push(cur); return; }
    if(/^#\s+/.test(t)) return;                  // 문서 제목은 화면에 쓰지 않는다
    if(/^[-*]\s+/.test(t)){
      if(!cur){ cur={title:'기억',items:[]}; secs.push(cur); }
      cur.items.push(t.replace(/^[-*]\s+/,'')); return;
    }
    if(!cur){ cur={title:'기억',items:[]}; secs.push(cur); }
    cur.items.push(t);
  });
  return secs.filter(x=>x.items.length);
}
function memToText(){
  const out=['# 기억',''];
  memSecs.forEach(sec=>{
    if(!sec.items.length) return;
    out.push('## '+sec.title);
    sec.items.forEach(i=>out.push('- '+i));
    out.push('');
  });
  return out.join('\n').trim()+'\n';
}
function saveMemSecs(){
  fetch('/api/memory',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
    body:new URLSearchParams({memory:memToText()})}).then(()=>{ memRaw=memToText(); });
}
function memRow(si,ii,it){
  const long=(it||'').length>110;
  return '<div class="memrow" data-s="'+si+'" data-i="'+ii+'">'+
    '<div class="mt"><div class="mtext'+(long?' clamp':'')+'">'+cleanMd(it)+'</div></div>'+
    '<div class="mx"><button onclick="editMem('+si+','+ii+',this)">고치기</button>'+
    '<button class="del" onclick="delMem('+si+','+ii+')">지우기</button></div>'+
  '</div>';
}
function memHit(it){ return !memQ || (it||'').toLowerCase().includes(memQ.toLowerCase()); }
function toggleMemSec(title){
  memClosed[title] = !memClosed[title];
  renderMem();
}
function memSearch(v){
  memQ = (v||'').trim();
  renderMem();
  const el=document.getElementById('memq');
  if(el){ el.focus(); el.setSelectionRange(el.value.length, el.value.length); }
}
function renderMem(){
  const host=document.getElementById('membody'); if(!host) return;
  const total=memSecs.reduce((n,s)=>n+s.items.length,0);
  const cnt=document.getElementById('memcount'); if(cnt) cnt.textContent=total+'개';
  if(!total){ host.innerHTML='<div class="memempty">아직 기억한 것이 없어요.<br>아래 칸에 직접 적어 두거나, 대화에서 알려 주세요.</div>'; return; }
  const q=memQ.toLowerCase();
  const shown=memSecs.map(sec=>{
    const items=sec.items.map((it,ii)=>({it,ii})).filter(o=>memHit(o.it));
    return {sec,items};
  }).filter(o=>o.items.length);
  if(memQ && !shown.length){
    host.innerHTML='<div class="memempty">"'+esc(memQ)+'" 에 맞는 기억이 없어요.</div>'; return;
  }
  host.innerHTML=shown.map(({sec,items})=>{
    const si=memSecs.indexOf(sec);
    const closed = !memQ && !!memClosed[sec.title];
    const head='<div class="memsec-h" onclick="toggleMemSec(\''+esc(sec.title).replace(/'/g,"\\'")+'\')">'+
      '<b>'+esc(sec.title)+'</b><span>'+(memQ? items.length+'/'+sec.items.length : sec.items.length)+'</span>'+
      '<i class="memchev'+(closed?' closed':'')+'">▾</i></div>';
    const rows = closed ? '' : items.map(o=>memRow(si,o.ii,o.it)).join('');
    return '<div class="memsec'+(closed?' folded':'')+'">'+head+rows+'</div>';
  }).join('');
  // 긴 항목 펼치기 — 글 아래에 붙인다
  host.querySelectorAll('.mtext.clamp').forEach((n)=>{
    const b=document.createElement('button');
    b.className='more'; b.textContent='더 보기';
    b.onclick=(e)=>{ e.stopPropagation();
      n.classList.remove('clamp'); b.remove(); };
    n.after(b);
  });
}
function editMem(si,ii,btn){
  const row=btn.closest('.memrow'); if(!row) return;
  const cur=memSecs[si].items[ii];
  row.classList.add('open');
  row.innerHTML='<input class="mi" value="'+esc(cur).replace(/"/g,'&quot;')+'">'+
    '<div class="mx"><button onclick="commitMem('+si+','+ii+',this)">저장</button>'+
    '<button onclick="renderMem()">취소</button></div>';
  const inp=row.querySelector('input.mi'); inp.focus();
  inp.setSelectionRange(inp.value.length,inp.value.length);
  inp.onkeydown=e=>{ if(e.key==='Enter') commitMem(si,ii,inp); if(e.key==='Escape') renderMem(); };
}
function commitMem(si,ii,el){
  const v=(el.value||'').trim();
  if(!v){ delMem(si,ii); return; }
  memSecs[si].items[ii]=v;
  saveMemSecs(); renderMem(); toast('기억을 고쳤어요');
}
function delMem(si,ii){
  const it=memSecs[si].items[ii];
  if(!confirm('이 기억을 지울까요?\n\n'+it)) return;
  memSecs[si].items.splice(ii,1);
  saveMemSecs(); renderMem(); toast('지웠어요');
}
function addMem(){
  const el=document.getElementById('memadd'); if(!el) return;
  const v=(el.value||'').trim(); if(!v){ toast('적어 주세요'); el.focus(); return; }
  let sec=memSecs.find(s=>s.title==='직접 적어 둔 것');
  if(!sec){ sec={title:'직접 적어 둔 것',items:[]}; memSecs.unshift(sec); }
  sec.items.push(v);
  el.value='';
  saveMemSecs(); renderMem(); toast('기억에 넣었어요');
}
/* 성격·말투 — 편집창 대신 읽기 좋은 카드로 보여 주고, 필요할 때만 연다 */
let perEditing=false, perRaw='';
function renderPersona(){
  const host=document.getElementById('perbody'); if(!host) return;
  if(perEditing){
    host.innerHTML='<div class="field"><textarea id="per" style="min-height:150px;line-height:1.75">'+esc(perRaw)+'</textarea></div>'+
      '<div class="per-edit"><button class="btn primary" onclick="savePerEdit()">저장</button>'+
      '<button class="btn ghost" style="margin-left:8px" onclick="perEditing=false;renderPersona()">취소</button></div>'+
      '<div class="per-hint">맥클이 어떤 사람인지, 어떻게 말하는지를 적어 두면 그대로 따라 합니다.</div>';
    const t=document.getElementById('per'); if(t) t.focus();
    return;
  }
  // 문단·소제목·목록으로 나눠 읽기 좋게 보여 준다(마크다운 기호는 걷어낸다)
  const blocks=[]; let cur={type:'p',lines:[]};
  const pushP=()=>{ if(cur.lines.length){ blocks.push(cur); } cur={type:'p',lines:[]}; };
  (perRaw||'').split('\n').forEach(raw=>{
    const t=raw.trim();
    if(!t){ pushP(); cur={type:'p',lines:[]}; return; }
    if(/^#{1,6}\s+/.test(t)){ pushP(); blocks.push({type:'h',text:t.replace(/^#{1,6}\s+/,'')}); cur={type:'p',lines:[]}; return; }
    if(/^[-*]\s+/.test(t)){
      if(cur.type!=='ul'){ pushP(); cur={type:'ul',lines:[]}; }
      cur.lines.push(t.replace(/^[-*]\s+/,'')); return;
    }
    if(cur.type==='ul'){ pushP(); }
    cur.lines.push(t);
  });
  pushP();
  const html=blocks.map(b=>{
    if(b.type==='h') return '<div class="per-h">'+esc(b.text)+'</div>';
    if(b.type==='ul') return '<ul class="per-ul">'+b.lines.map(x=>'<li>'+cleanMd(x)+'</li>').join('')+'</ul>';
    return '<p>'+cleanMd(b.lines.join(' '))+'</p>';
  }).join('');
  host.innerHTML='<div class="per-txt">'+(html||'<p class="per-hint">아직 적어 둔 성격이 없어요.</p>')+'</div>'+
    '<div class="per-edit"><button class="btn ghost" onclick="perEditing=true;renderPersona()">고치기</button></div>';
}
function savePerEdit(){
  const v=(document.getElementById('per')||{}).value||'';
  fetch('/api/persona',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
    body:new URLSearchParams({persona:v})})
    .then(()=>{ perRaw=v; perEditing=false; renderPersona(); toast('성격과 말투를 저장했어요'); });
}
function loadMem(){
  fetch('/api/memory').then(r=>r.json()).then(d=>{
    if(!d || typeof d !== 'object') d = {};
    memRaw=d.memory||'';
    memSecs=parseMem(memRaw);
    perRaw=d.persona||'';
    perEditing=false;
    pageview.innerHTML=
      '<h2 class="page-h">기억</h2>'+
      '<p class="page-sub">맥클이 다음 대화에 참고하는 내용이에요. 항목을 눌러 바로 고치거나 지울 수 있어요.</p>'+
      '<div class="card memcard"><div class="card-h"><div class="card-t">기억하는 것</div>'+
        '<span class="tag on" id="memcount">0개</span></div>'+
        '<div class="memsearch"><input id="memq" placeholder="기억 검색" '+
          'oninput="memSearch(this.value)" value="'+esc(memQ)+'"></div>'+
        '<div id="membody"></div>'+
        '<div class="memadd"><input id="memadd" placeholder="직접 적어 둘 것 한 줄 (예: 커피는 아이스 아메리카노, 시럽 없이)" '+
          'onkeydown="if(event.key===\'Enter\')addMem()">'+
          '<button onclick="addMem()">추가</button></div>'+
      '</div>'+
      '<div class="card memcard"><div class="card-h"><div class="card-t">성격과 말투</div></div>'+
        '<div id="perbody"></div>'+
      '</div>'+
      '<details class="card" style="margin-top:12px"><summary style="cursor:pointer;font-size:13px;color:var(--ink-3)">원문 보기 · 고치기</summary>'+
      '<div class="field"><textarea id="mem" aria-label="기억 원문" style="min-height:240px;line-height:1.7;margin-top:10px">'+esc(memRaw)+'</textarea></div>'+
      '<button class="btn ghost" onclick="saveMem()">원문 그대로 저장</button></details>';
    renderMem(); renderPersona();
  });
}
function saveMem(){
  fetch('/api/memory',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
    body:new URLSearchParams({memory:document.getElementById('mem').value})})
    .then(()=>{ toast('기억을 저장했어요'); loadMem(); });
}
function savePer(){
  fetch('/api/persona',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
    body:new URLSearchParams({persona:document.getElementById('per').value})})
    .then(()=>toast('성격을 저장했어요'));
}

/* ---------- 목표 ---------- */
let goalForm = {goal:false, watch:false, digest:false};
function toggleForm(k){ goalForm[k]=!goalForm[k]; loadGoals(); }

function loadGoals(){
  fetch('/api/goals').then(r=>r.json()).then(d=>{
    if(!d || !Array.isArray(d.items)) d = {items: []};
    const goals = d.items.length ? d.items.map(g=>
      '<div class="card">'+
        '<div class="card-h"><div class="card-t">'+esc(g.title)+'</div>'+
        '<span class="tag '+(g.active?'on':'off')+'">'+(g.active?'진행 중':'멈춤')+'</span></div>'+
        '<div class="card-m">'+(g.state?esc(g.state):'아직 적어 둔 상태가 없어요')+'</div>'+
        (g.notes&&g.notes.length?('<div class="notes">'+g.notes.map(n=>'<div class="note">'+esc(n)+'</div>').join('')+'</div>'):'')+
        '<div class="btn-row cardacts">'+
          '<button class="btn ghost" onclick="addNote(\''+esc(g.id)+'\')">기록 남기기</button>'+
          '<button class="btn ghost" onclick="editGoal(\''+esc(g.id)+'\')">상태 고치기</button>'+
          '<button class="btn ghost" onclick="toggleGoal(\''+esc(g.id)+'\')">'+(g.active?'멈추기':'다시 진행')+'</button>'+
          '<button class="btn danger" onclick="delGoal(\''+esc(g.id)+'\')">지우기</button>'+
        '</div>'+
      '</div>').join('')
      : '<div class="empty"><div class="ico"><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4.5"/></svg></div>'+
        '아직 목표가 없어요.<br>오래 가는 일을 하나 적어 두면<br>맥클이 그 방향으로 판단합니다.</div>';

    const goalFormHtml = goalForm.goal ?
      '<div class="card">'+
        '<div class="field"><label>이루려는 것</label><input id="g-title" placeholder="예: 3개월 안에 5kg 감량"></div>'+
        '<div class="field"><label>지금 상태</label><input id="g-state" placeholder="예: 주 3회 운동 시작함"></div>'+
        '<div class="btn-row"><button class="btn primary" style="flex:1;margin-top:0" onclick="addGoal()">만들기</button>'+
        '<button class="btn ghost" onclick="toggleForm(\'goal\')">취소</button></div>'+
      '</div>'
      : '<button class="btn ghost addbtn" onclick="toggleForm(\'goal\')">+ 새 목표</button>';

    const pros = (Array.isArray(d.proactive)&&d.proactive.length) ? d.proactive.map(r=>
      '<div class="card">'+
        '<div class="card-h"><div class="card-t">'+esc(r.title||r.id)+'</div>'+
        '<span class="tag">'+(r.type==='watch'?'감시':'브리핑')+'</span></div>'+
        '<div class="card-m">'+(r.type==='watch'
          ? esc(r.url||'')+'<br>'+esc(String(r.every_minutes||30))+'분마다 확인'
          : '매일 '+esc(r.at||''))+
          (r.last_run?'<br>마지막 확인 '+esc(fmtWhen(r.last_run)):'')+'</div>'+
        '<div class="btn-row"><button class="btn danger" onclick="delPro(\''+esc(r.id)+'\')">지우기</button></div>'+
      '</div>').join('')
      : '<div class="card-m" style="padding:4px 2px 10px">아직 없어요.</div>';

    const watchForm = goalForm.watch ?
      '<div class="card">'+
        '<div class="field"><label>이름</label><input id="p-title" placeholder="예: 매주 월요일 아침 브리핑"></div>'+
        '<div class="field"><label>볼 주소</label><input id="p-url" placeholder="https://..."></div>'+
        '<div class="field"><label>확인 주기 (분)</label><input id="p-every" type="number" value="30" min="5"></div>'+
        '<div class="field"><label>바뀌면 시킬 일</label><input id="p-goal" placeholder="바뀐 내용을 확인해서 알려줘"></div>'+
        '<div class="btn-row"><button class="btn primary" style="flex:1;margin-top:0" onclick="addWatch()">감시 걸기</button>'+
        '<button class="btn ghost" onclick="toggleForm(\'watch\')">취소</button></div>'+
      '</div>' : '';

    const digestForm = goalForm.digest ?
      '<div class="card">'+
        '<div class="field"><label>이름</label><input id="p-btitle" placeholder="예: 아침 브리핑"></div>'+
        '<div class="field"><label>시각</label><input id="p-at" type="time" value="08:00"></div>'+
        '<div class="btn-row"><button class="btn primary" style="flex:1;margin-top:0" onclick="addDigest()">브리핑 걸기</button>'+
        '<button class="btn ghost" onclick="toggleForm(\'digest\')">취소</button></div>'+
      '</div>' : '';

    pageview.innerHTML=
      '<h2 class="page-h">목표</h2>'+
      '<p class="page-sub">오래 가는 일을 적어 두면, 맥클이 지시를 해석할 때 이 방향을 참고합니다.</p>'+
      goals+
      goalFormHtml+
      '<div class="sec-h">먼저 알려 주기</div>'+
      '<p class="page-sub" style="margin-bottom:10px">페이지가 바뀌거나 정해진 시각이 되면 맥클이 먼저 확인합니다.</p>'+
      pros+
      '<div class="btn-row" style="margin-bottom:12px">'+
        '<button class="btn ghost" onclick="toggleForm(\'watch\')">+ 감시</button>'+
        '<button class="btn ghost" onclick="toggleForm(\'digest\')">+ 브리핑</button>'+
      '</div>'+
      watchForm+digestForm;
  });
}
function addGoal(){
  const t=document.getElementById('g-title').value.trim();
  const st=document.getElementById('g-state').value.trim();
  if(!t){toast('목표를 적어 주세요');return;}
  fetch('/api/goals',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
    body:new URLSearchParams({title:t,state:st})})
    .then(()=>{goalForm.goal=false;toast('목표를 만들었어요');loadGoals();});
}
function addNote(id){
  const t=prompt('오늘의 진행을 한 줄로 적어 주세요');
  if(!t||!t.trim())return;
  fetch('/api/goals/note',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
    body:new URLSearchParams({id,text:t.trim()})})
    .then(r=>r.json()).then(j=>{toast(j.ok?'기록을 남겼어요':'남기지 못했어요');loadGoals();});
}
function toggleGoal(id){fetch('/api/goals/toggle',{method:'POST',
  headers:{'Content-Type':'application/x-www-form-urlencoded'},
  body:new URLSearchParams({id})}).then(()=>loadGoals());}
function delGoal(id){if(!confirm('이 목표를 지울까요?'))return;
  fetch('/api/goals/delete',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
  body:new URLSearchParams({id})}).then(()=>{toast('지웠어요');loadGoals();});}
function editGoal(id){
  fetch('/api/goals/one?id='+encodeURIComponent(id)).then(r=>r.json()).then(d=>{
    const st=prompt('지금 상태를 적어 주세요', d.state||'');
    if(st===null)return;
    fetch('/api/goals/update',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
      body:new URLSearchParams({id,title:d.title,state:st,active:d.active?'1':'0'})})
      .then(()=>{toast('고쳤어요');loadGoals();});
  });
}
function addWatch(){
  const t=document.getElementById('p-title').value.trim();
  const u=document.getElementById('p-url').value.trim();
  const e=document.getElementById('p-every').value;
  const g=document.getElementById('p-goal').value.trim();
  if(!u){toast('주소를 넣어 주세요');return;}
  fetch('/api/proactive',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
    body:new URLSearchParams({type:'watch',title:t,url:u,every:e,goal:g})})
    .then(()=>{goalForm.watch=false;toast('감시를 걸었어요');loadGoals();});
}
function addDigest(){
  const t=document.getElementById('p-btitle').value.trim()||'브리핑';
  const at=document.getElementById('p-at').value;
  fetch('/api/proactive',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
    body:new URLSearchParams({type:'digest',title:t,at})})
    .then(()=>{goalForm.digest=false;toast('브리핑을 걸었어요');loadGoals();});
}
function delPro(id){if(!confirm('이 알림을 지울까요?'))return;
  fetch('/api/proactive/delete',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
  body:new URLSearchParams({id})}).then(()=>{toast('지웠어요');loadGoals();});}

/* ---------- 예약 ---------- */
const WD=['월','화','수','목','금','토','일'];
let schedForm=null;   // null | {} (새로 만들기) | {id,...} (고치기)
let schedDays=[];

function dayChips(){
  return '<div class="dayrow">'+WD.map((d,i)=>
    '<button type="button" class="daychip'+(schedDays.includes(i)?' on':'')+
    '" onclick="toggleDay('+i+')">'+d+'</button>').join('')+'</div>';
}
function toggleDay(i){
  schedDays = schedDays.includes(i) ? schedDays.filter(x=>x!==i) : schedDays.concat([i]).sort();
  const box=document.getElementById('sched-form-box');
  if(box){ box.querySelector('.dayrow').outerHTML=dayChips(); }
}
function schedFormHtml(){
  const f=schedForm||{};
  return '<div class="card" id="sched-form-box">'+
    '<div class="field"><label>이름</label><input id="s-title" value="'+esc(f.title||'')+'" placeholder="예: 아침 날씨"></div>'+
    '<div class="field"><label>할 일</label><textarea id="s-goal" rows="4" style="min-height:92px;line-height:1.6;resize:vertical" placeholder="오늘 우리 동네 날씨 알려줘">'+esc(f.goal||'')+'</textarea>'+
      ((f.summary && f.goal && f.summary!==f.goal) ?
        '<div class="m dim" style="margin-top:6px;font-size:12px">요약: '+esc(f.summary)+'</div>' : '')+
    '</div>'+
    '<div class="field"><label>모델</label>'+
      '<select id="s-model">'+
        '<option value=""'+(f.model?'':' selected')+'>기본 (지금 설정된 메인 모델)</option>'+
        '<option value="gemini-3.8-flash"'+(f.model==='gemini-3.8-flash'?' selected':'')+'>Gemini 3.8 Flash (빠르고 똑똑)</option>'+
        '<option value="gemini-3.1-flash-lite"'+(f.model==='gemini-3.1-flash-lite'?' selected':'')+'>Gemini 3.1 Flash Lite (경량 웹)</option>'+
        '<option value="gemini-3.5-flash-lite"'+(f.model==='gemini-3.5-flash-lite'?' selected':'')+'>Gemini 3.5 Flash Lite (초저가)</option>'+
        '<option value="gemini-4-hydrogen"'+(f.model==='gemini-4-hydrogen'?' selected':'')+'>Gemini 4 Hydrogen (고난도)</option>'+
        '<option value="qwen4-35b-a3b:iq3_xxs"'+(f.model==='qwen4-35b-a3b:iq3_xxs'?' selected':'')+'>로컬 qwen4 35B (무료 · 약 40 tok/s)</option>'+
      '</select></div>'+
    '<div class="field"><label>시각</label><input id="s-at" type="time" value="'+esc(f.at||'08:00')+'"></div>'+
    '<div class="field"><label>반복 간격 (분) — 비우면 위 시각에 하루 한 번</label>'+
      '<input id="s-every" type="number" min="5" step="5" value="'+esc(f.every||'')+'" placeholder="예: 30"></div>'+
    '<div class="field"><label>반복 시간대 (선택 · 간격을 채웠을 때만)</label>'+
      '<div class="dayrow"><input id="s-from" type="time" value="'+esc(f['from']||'')+'">'+
      '<span style="align-self:center;color:var(--ink-3)">~</span>'+
      '<input id="s-until" type="time" value="'+esc(f.until||'')+'"></div></div>'+
    '<div class="field"><label>요일 (아무것도 안 고르면 매일)</label>'+dayChips()+'</div>'+
    '<div class="field"><label>한 번만 (선택 · 채우면 요일·시각은 무시)</label>'+
      '<input id="s-once" type="datetime-local" value="'+esc(f.once||'')+'"></div>'+
    '<div class="btn-row">'+
      '<button class="btn primary" style="flex:1;margin-top:0" onclick="saveSched()">'+(f.id?'저장':'만들기')+'</button>'+
      '<button class="btn ghost" onclick="schedForm=null;loadSched()">취소</button>'+
    '</div></div>';
}

/* 예약 카드에 보일 짧은 요약. summary 가 없으면 지시문에서 만든다.
   예전엔 summary 없는 예약이 URL·지시문 전체를 카드에 그대로 쏟았다. */
function schedSummary(goal){
  let t = String(goal || '').replace(/\s+/g, ' ').trim();
  if(!t) return '';
  // 주소는 사람이 읽는 요약에서 뺀다
  t = t.replace(/\(?https?:\/\/[^\s)]+\)?/g, '').replace(/\s{2,}/g, ' ').trim();
  // 첫 문장까지만
  const m = t.match(/^(.+?[.。!?])\s/);
  let s = m ? m[1] : t;
  if(s.length > 70) s = s.slice(0, 68).replace(/[\s,·]+$/, '') + '…';
  return s || String(goal || '').slice(0, 60);
}
function loadSched(){
  fetch('/api/schedules').then(r=>r.json()).then(d=>{
    if(!d || !Array.isArray(d.items)) d = {items: []};
    const list = d.items.length ? d.items.map(j=>{
      const days = Array.isArray(j.days) ? j.days : [];
      const hasDays = days.length && days.length<7;
      const when = j.once ? ('한 번 · '+esc(fmtOnce(j.once)))
        : j.every ? ((hasDays ? days.map(i=>WD[i]||'').join('·')+' ' : '매일 ')+
                     esc(j.from||j.at||'')+(j.until?('~'+esc(j.until)):'')+' '+esc(String(j.every))+'분마다')
        : (hasDays ? (days.map(i=>WD[i]||'').join('·')+' '+esc(j.at||''))
                   : ('매일 '+esc(j.at||'')));
      return '<div class="card">'+
        '<div class="card-h"><div class="card-t">'+esc(j.title||j.id)+'</div>'+
        '<span class="tag '+(j.enabled===false?'off':'on')+'">'+(j.enabled===false?'꺼짐':'켜짐')+'</span></div>'+
        '<div class="card-m sched-meta">'+when+
          (nextRun(j)?' · 다음 '+esc(nextRun(j)):'')+'</div>'+
        ((j.last_run||j.model)?
          '<div class="card-m sched-meta2">'+
          (j.last_run?'마지막 '+esc(fmtWhen(j.last_run)):'')+
          (j.model?(j.last_run?' · ':'')+esc(shortModel(j.model)):'')+'</div>':'')+
        '<div class="kv block"><span class="k">할 일</span><span class="v">'+
          esc(j.summary || schedSummary(j.goal))+'</span></div>'+
        (j.goal && (j.summary || schedSummary(j.goal)) !== j.goal ?
          '<details class="sched-more"><summary>지시문 전체 보기</summary>'+
          '<div class="sched-full">'+esc(j.goal)+'</div></details>' : '')+
        '<div class="btn-row cardacts">'+
          '<button class="btn ghost" onclick="runSched(\''+esc(j.id)+'\')">지금 실행</button>'+
          '<button class="btn ghost" onclick="editSched(\''+esc(j.id)+'\')">고치기</button>'+
          '<button class="btn ghost" onclick="toggleSched(\''+esc(j.id)+'\','+(j.enabled===false?'false':'true')+')">'+(j.enabled===false?'켜기':'끄기')+'</button>'+
          '<button class="btn danger" onclick="delSched(\''+esc(j.id)+'\')">지우기</button>'+
        '</div>'+
      '</div>';
    }).join('')
      : '<div class="empty"><div class="ico"><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 7.5V12l3.2 2"/></svg></div>'+
        '아직 예약이 없어요.<br>정해진 때에 맥클이 알아서 일하게 해 보세요.</div>';

    const form = schedForm ? schedFormHtml()
      : '<button class="btn ghost addbtn" onclick="newSched()">+ 새 예약</button>';

    pageview.innerHTML=
      '<h2 class="page-h">예약</h2>'+
      '<p class="page-sub">정해진 때에 맥클이 알아서 일하고, 결과를 대화에 남깁니다.</p>'+
      list+form;
  }).catch(e=>{
    pageview.innerHTML='<h2 class="page-h">예약</h2>'+
      '<div class="empty">예약 목록을 불러오지 못했어요.<br>잠시 뒤 다시 열어 주세요.</div>';
  });
}
/* 폼이 목록 맨 아래에 생기므로, 열자마자 그 자리로 데려간다.
   예전엔 화면 밖(폰에서 2000px 아래)에 생겨 '버튼이 안 눌린다'고 느꼈다. */
function scrollToSchedForm(){
  setTimeout(()=>{
    const box=document.getElementById('sched-form-box');
    if(!box) return;
    const pv=document.getElementById('pageview');
    const top=box.getBoundingClientRect().top;
    if(pv) pv.scrollTop += top - 12;
    else box.scrollIntoView({block:'start'});
    const t=document.getElementById('s-title');
    if(t && !t.value) t.focus();
  }, 60);
}
function newSched(){ schedForm={}; schedDays=[]; loadSched(); scrollToSchedForm(); }
function editSched(id){
  fetch('/api/schedules').then(r=>r.json()).then(d=>{
    const j=d.items.find(x=>x.id===id);
    if(!j){toast('예약을 찾지 못했어요');return;}
    schedForm=j; schedDays=(j.days||[]).slice(); loadSched(); scrollToSchedForm();
  });
}
function fmtOnce(v){ return fmtWhen(v); }
/* 다음에 언제 도는지 계산한다. 못 구하면 빈 문자열. */
function nextRun(j){
  if(j.enabled===false) return '';
  if(j.once){
    const d=new Date(j.once);
    if(isNaN(d)) return '';
    return d.getTime()>Date.now() ? fmtSoon(d) : '지난 예약';
  }
  /* every(반복) 예약: 시작 시각부터 every 분 간격으로 다음 회차를 찾는다.
 예전엔 at 만 보고 '매일 08:00 · 다음 내일 08:00' 으로 잘못 보였다. */
  if(j.every){
    const ev=Number(j.every)||0;
    const st=String(j.from||j.at||'').split(':').map(Number);
    if(!ev||st.length<2||isNaN(st[0])) return '';
    const days=(j.days&&j.days.length)?j.days:[0,1,2,3,4,5,6];
    const now=new Date();
    for(let i=0;i<8;i++){
      const base=new Date(now); base.setDate(now.getDate()+i);
      const ws=new Date(base); ws.setHours(st[0],st[1],0,0);
      let we;
      if(j.until){ const e=String(j.until).split(':').map(Number); we=new Date(base); we.setHours(e[0],e[1],0,0); if(we<=ws) we.setDate(we.getDate()+1); }
      else { we=new Date(ws); we.setDate(we.getDate()+1); we.setHours(0,0,0,0); }
      if(!days.includes((ws.getDay()+6)%7)) continue;
      let t=ws.getTime();
      if(now.getTime()>=t) t=t+(Math.floor((now.getTime()-t)/(ev*60000))+1)*ev*60000;
      if(t<we.getTime()) return fmtSoon(new Date(t));
    }
    return '';
  }
  if(!j.at) return '';
  const [hh,mm]=j.at.split(':').map(Number);
  const days=(j.days&&j.days.length)?j.days:[0,1,2,3,4,5,6];
  const now=new Date();
  for(let i=0;i<8;i++){
    const d=new Date(now); d.setDate(now.getDate()+i); d.setHours(hh,mm,0,0);
    if(d.getTime()<=now.getTime()) continue;
    if(!days.includes((d.getDay()+6)%7)) continue;
    const same=(a,b)=>a.getFullYear()===b.getFullYear()&&a.getMonth()===b.getMonth()&&a.getDate()===b.getDate();
    if(same(d,now)) return '오늘 '+j.at;
    const t=new Date(now); t.setDate(now.getDate()+1);
    if(same(d,t)) return '내일 '+j.at;
    return WD[(d.getDay()+6)%7]+'요일 '+j.at;
  }
  return '';
}
function fmtSoon(d){
  const p=n=>String(n).padStart(2,'0');
  const now=new Date();
  const same=(a,b)=>a.getFullYear()===b.getFullYear()&&a.getMonth()===b.getMonth()&&a.getDate()===b.getDate();
  const t=p(d.getHours())+':'+p(d.getMinutes());
  if(same(d,now)) return '오늘 '+t;
  return (d.getMonth()+1)+'.'+d.getDate()+' '+t;
}
function fmtWhen(v){
  if(v==null || v==='') return '';
  if(typeof v === 'number' || /^\d+(\.\d+)?$/.test(String(v))){
    let n = Number(v);
    if(n < 1e12) n *= 1000;
    const d = new Date(n);
    if(isNaN(d)) return '';
    const p = x => String(x).padStart(2,'0');
    return d.getFullYear()+'-'+p(d.getMonth()+1)+'-'+p(d.getDate())+' '+p(d.getHours())+':'+p(d.getMinutes());
  }
  return String(v).replace('T',' ').slice(0,16);
}
function saveSched(){
  const t=document.getElementById('s-title').value.trim();
  const g=document.getElementById('s-goal').value.trim();
  const at=document.getElementById('s-at').value;
  const once=document.getElementById('s-once').value;
  const every=(document.getElementById('s-every')||{}).value||'';
  const from=(document.getElementById('s-from')||{}).value||'';
  const until=(document.getElementById('s-until')||{}).value||'';
  if(!g){toast('할 일을 적어 주세요');return;}
  const model=(document.getElementById('s-model')||{}).value||'';
  const body=new URLSearchParams({title:t,goal:g,at,once,days:schedDays.join(','),
    every:every.trim(),from:from.trim(),until:until.trim(),model});
  const isEdit = schedForm && schedForm.id;
  if(isEdit) body.set('id', schedForm.id);
  fetch(isEdit?'/api/schedules/update':'/api/schedules',
        {method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body})
    .then(r=>r.json()).then(j=>{
      if(j.ok===false){toast(j.reason||'저장하지 못했어요');return;}
      schedForm=null; toast(isEdit?'예약을 고쳤어요':'예약을 만들었어요'); loadSched();
    }).catch(()=>toast('저장하지 못했어요'));
}
function runSched(id){
  fetch('/api/schedules/run',{method:'POST',
    headers:{'Content-Type':'application/x-www-form-urlencoded'},
    body:new URLSearchParams({id})})
    .then(r=>r.json()).then(j=>{
      if(j.ok){
        toast('지금 실행할게요. 결과는 대화에 남아요');
        // 대화 맨 아래로 간다. 카드를 화면 위에 고정하면 아래 빈 여백이
        // 화면을 가득 채워 '긴 공백'처럼 보였다.
        wantFocus=false;
        go('chat',{bottom:true});
        // 곧바로 한 번 더 내려가 내 말풍선·진행 카드가 보이게 한다
        setTimeout(()=>{ if(curTab==='chat'){ jumpScroll(log.scrollHeight); } },600);
        setTimeout(()=>{ if(curTab==='chat'){ jumpScroll(log.scrollHeight); } },2000);
      }
      else toast(j.reason||'실행하지 못했어요');
    }).catch(()=>toast('실행하지 못했어요'));
}
function toggleSched(id, wasOn){
  // 끄면 그 예약이 더는 돌지 않는다 → 실수로 눌렀을 때 알아채기 어렵다. 끌 때만 확인.
  if(wasOn && !confirm('이 예약을 끌까요?\n끄면 정해진 때에 더는 실행되지 않아요.')) return;
  fetch('/api/schedules/toggle',{method:'POST',
    headers:{'Content-Type':'application/x-www-form-urlencoded'},
    body:new URLSearchParams({id})}).then(()=>loadSched());}
function delSched(id){if(!confirm('이 예약을 지울까요?'))return;
  fetch('/api/schedules/delete',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
  body:new URLSearchParams({id})}).then(()=>{toast('지웠어요');loadSched();});}

/* ---------- 설정 ---------- */
let ENG={mode:'api',model:'',apiModel:''}, ENG_LOCAL=[], ENG_API=[], ENG_OLLAMA=false;
function loadEngine(){
  fetch('/api/engine').then(r=>r.json()).then(d=>{
    ENG=d.engine||ENG; ENG_LOCAL=d.local||[]; ENG_API=d.api||[]; ENG_OLLAMA=!!d.ollamaOk;
    renderEngine();
  }).catch(()=>{ const t=document.getElementById('engine-tag'); if(t) t.textContent='확인 실패'; });
}
let ENG_TAB='';   // 지금 보고 있는 탭(저장된 mode 와 다를 수 있다)
function engTab(t){ ENG_TAB=t; renderEngine(); }
function renderEngine(){
  const tag=document.getElementById('engine-tag');
  const a=document.getElementById('eng-api'), l=document.getElementById('eng-local');
  const box=document.getElementById('local-box'), abox=document.getElementById('api-box');
  if(!tag||!a||!l) return;
  if(!ENG_TAB) ENG_TAB=(ENG.mode==='local'?'local':'api');
  const savedLocal=ENG.mode==='local';
  const savedAuto=ENG.mode==='auto';
  const view=ENG_TAB;
  tag.className='tag '+(savedLocal?'off':'on');
  tag.textContent=savedAuto?('자동 · 로컬↔API'):
    ((savedLocal?'로컬 · ':('API · '))+(savedLocal?(ENG.model||'모델 없음'):ENG.apiModel));
  const au=document.getElementById('eng-auto');
  const note=document.getElementById('auto-note');
  if(au){ au.className='btn '+(savedAuto?'primary':'ghost'); au.style.cssText='margin-top:0;width:auto;flex:1'; }
  if(note) note.style.display=savedAuto?'block':'none';
  // 탭 표시: 지금 보는 탭을 진하게, 저장된 모드에는 점을 붙인다
  a.className='btn '+(view==='api'?'primary':'ghost');
  a.style.cssText='margin-top:0;width:auto;flex:1';
  a.textContent='API (제미나이)'+(!savedLocal?' ●':'');
  l.className='btn '+(view==='local'?'primary':'ghost');
  l.style.cssText='margin-top:0;width:auto;flex:1';
  l.textContent='로컬 LLM'+(savedLocal?' ●':'');
  if(abox) abox.style.display=view==='local'?'none':'block';
  if(box) box.style.display=view==='local'?'block':'none';
  if(view!=='local'){ renderApiList(); return; }
  loadLocalMemory();
  const list=document.getElementById('local-list');
  if(!list) return;
  if(!ENG_OLLAMA){ list.innerHTML='<div class="card-m dim">이 맥에서 로컬 LLM(ollama)이 응답하지 않아요. 맥에서 <b>ollama serve</b> 가 도는지 확인해 주세요.</div>'; return; }
  if(!ENG_LOCAL.length){ list.innerHTML='<div class="card-m dim">받아 둔 모델이 없어요. 맥에서 <b>ollama pull 모델명</b> 으로 받으면 여기 나타납니다.</div>'; return; }
  const isLocal=savedLocal;
  const sel=PICK_LOCAL||(isLocal?ENG.model:'');
  list.innerHTML=ENG_LOCAL.map(m=>{
    const on=m.name===sel, cur=(isLocal && m.name===ENG.model);
    return '<div onclick="pickModel(\''+esc(m.name)+'\')" style="display:flex;align-items:center;gap:10px;padding:9px 12px;border-radius:11px;cursor:pointer;'+
      'background:'+(on?'var(--accent-soft,rgba(49,130,246,.10))':'transparent')+';'+
      'border:1px solid '+(on?'var(--accent)':'transparent')+'">'+
      '<span style="flex:0 0 auto;width:17px;height:17px;border-radius:50%;'+
        'border:2px solid '+(on?'var(--accent)':'var(--line)')+';'+
        'background:'+(on?'var(--accent)':'transparent')+';box-shadow:inset 0 0 0 3px var(--bg)"></span>'+
      '<span style="flex:1;min-width:0">'+
        '<span style="display:block;font-weight:600;font-size:13px">'+esc(m.name)+'</span>'+
        '<span style="display:block;font-size:11px;color:var(--ink-3);margin-top:2px">'+
          [m.params, m.sizeGb?m.sizeGb+'GB':'', m.tools?'도구 사용 가능':'도구 미지원'].filter(Boolean).join(' · ')+
          (cur?' · <b style="color:var(--ok)">지금 사용 중</b>':'')+'</span></span></div>';
  }).join('')+
  '<div class="btn-row"><button class="btn primary" id="local-apply" style="margin-top:10px" onclick="applyLocalModel()">'+
    ((isLocal&&!PICK_LOCAL)?'적용됨':'적용')+'</button></div>'+
  (PICK_LOCAL
    ?'<div class="card-m dim" style="margin-top:6px">고른 모델: <b>'+esc(PICK_LOCAL)+'</b> — 아직 적용 전</div>'
    :(isLocal
      ?'<div class="card-m dim" style="margin-top:6px">지금 쓰는 모델: <b>'+esc(ENG.model||'')+'</b> · 바꾸려면 고른 뒤 <b>적용</b>을 누르세요.</div>'
      :'<div class="card-m dim" style="margin-top:6px">지금은 <b>API(제미나이)</b>로 돌고 있습니다. 이 모델로 바꾸려면 고른 뒤 <b>적용</b>을 누르세요.</div>'));
}
function loadLocalMemory(){
  fetch('/api/local_memory').then(r=>r.json()).then(d=>{
    const t=document.getElementById('lm-text'), info=document.getElementById('lm-info');
    if(!t||!info) return;
    t.value=d.text||'';
    info.innerHTML=(d.custom?'직접 쓴 기억을 씁니다.':'자동 압축본입니다.')+
      ' <span style="opacity:.6">전체 기억 '+d.fullLen+'자 → 로컬용 '+(d.text||'').length+'자</span>';
  }).catch(()=>{});
}
function lmSave(){
  const t=document.getElementById('lm-text');
  fetch('/api/local_memory',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
    body:new URLSearchParams({text:t.value})})
   .then(r=>r.json()).then(()=>loadLocalMemory()).catch(()=>{});
}
function lmReset(){
  fetch('/api/local_memory',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
    body:new URLSearchParams({reset:'1'})})
   .then(r=>r.json()).then(()=>loadLocalMemory()).catch(()=>{});
}
function setEngine(mode){
  if(mode==='local' && !ENG_OLLAMA){ toast('이 맥에서 로컬 LLM이 응답하지 않아요'); return; }
  if(mode==='auto'){
    fetch('/api/engine',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
      body:new URLSearchParams({mode:'auto'})})
     .then(r=>r.json()).then(d=>{
       if(!d.ok){ toast(d.error||'바꾸지 못했어요'); return; }
       ENG=d.engine||ENG; ENG.mode='auto'; renderEngine(); toast('자동으로 바꿨어요');
     }).catch(()=>toast('바꾸지 못했어요'));
    return;
  }
  fetch('/api/engine',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
    body:new URLSearchParams({mode:mode, model:(mode==='local'?(ENG.model||''):'')})})
   .then(r=>r.json()).then(d=>{
     if(!d.ok){ toast(d.error||'바꾸지 못했어요'); return; }
     ENG=d.engine; ENG_TAB=mode; loadEngine(); toast(mode==='local'?'로컬 LLM 으로 바꿨어요':'API 로 바꿨어요');
   }).catch(()=>toast('바꾸지 못했어요'));
}
let PICK_API='';
// 용도별 분류. 지금 쓰는 모델이 속한 갈래만 펼쳐 둔다.
const API_GROUPS=[
  {id:'fast',  t:'빠른 일상 작업', d:'대화·요약·간단한 검색. 응답이 가장 빠릅니다.'},
  {id:'pro',   t:'복잡한 작업', d:'여러 단계를 이어서 판단할 때. 느리지만 꼼꼼합니다.'},
  {id:'latest',t:'최신 세대 (Gemini 4)', d:'가장 새로운 모델. 문제가 생기면 위의 빠른 모델로 돌아오세요.'},
  {id:'agent', t:'에이전트 특화', d:'Antigravity 계열. 도구를 오래 쓰는 작업에 맞춰진 모델입니다.'},
  {id:'omni',  t:'멀티모달·특수', d:'이미지·오디오를 함께 다루는 계열입니다.'},
  {id:'gemma', t:'오픈 모델 (Gemma)', d:'구글의 공개 모델 계열입니다.'},
  {id:'old',   t:'이전 세대 (2.5)', d:'예전 모델. 특별한 이유가 없으면 위쪽을 쓰세요.'},
];
function apiGroup(n){
  if(/^gemini-4/.test(n)) return 'latest';
  if(/^antigravity/.test(n)) return 'agent';
  if(/^gemini-omni/.test(n)) return 'omni';
  if(/^gemma/.test(n)) return 'gemma';
  if(/^gemini-2\.5/.test(n)) return 'old';
  if(/-pro(-|$)/.test(n) || /pro-latest/.test(n)) return 'pro';
  if(/^gemini-3\.\d.*pro/.test(n)) return 'pro';
  if(/flash|customtools/.test(n)) return 'fast';
  return 'latest';
}
function renderApiList(){
  const list=document.getElementById('api-list');
  if(!list) return;
  if(!ENG_API.length){
    list.innerHTML='<div class="card-m dim">서버에서 API 모델 목록을 받지 못했어요. Gemini 키가 등록돼 있는지 설정에서 확인해 주세요.</div>';
    return;
  }
  if(!PICK_API) PICK_API=ENG.apiModel||ENG_API[0].name;
  const buckets={};
  ENG_API.forEach(m=>{ const g=apiGroup(m.name); (buckets[g]=buckets[g]||[]).push(m); });
  list.innerHTML=API_GROUPS.filter(G=>buckets[G.id]).map(G=>{
    const rows=buckets[G.id];
    const hasPick=rows.some(m=>m.name===PICK_API);
    const open=hasPick||apiGroup(ENG.apiModel||'')===G.id;
    const body=rows.map(m=>{
      const on=m.name===PICK_API, cur=(ENG.mode==='api' && m.name===ENG.apiModel);
      return '<div onclick="pickApiModel(\''+esc(m.name)+'\')" '+
        'style="display:flex;align-items:center;gap:10px;padding:9px 12px;border-radius:11px;cursor:pointer;'+
        'background:'+(on?'var(--accent-soft,rgba(49,130,246,.10))':'transparent')+';'+
        'border:1px solid '+(on?'var(--accent)':'transparent')+'">'+
        '<span style="flex:0 0 auto;width:17px;height:17px;border-radius:50%;'+
          'border:2px solid '+(on?'var(--accent)':'var(--line)')+';'+
          'background:'+(on?'var(--accent)':'transparent')+';'+
          'box-shadow:inset 0 0 0 3px var(--bg)"></span>'+
        '<span style="flex:1;min-width:0">'+
          '<span style="display:block;font-weight:600;font-size:13px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">'+
            esc(m.name)+'</span>'+
          '<span style="display:block;font-size:11px;color:var(--ink-3);margin-top:2px">'+
            [m.label||'', (m.ctx?Math.round(m.ctx/1000)+'K':'')].filter(Boolean).join(' · ')+
            (cur?' · <b style="color:var(--ok)">지금 사용 중</b>':'')+'</span>'+
        '</span></div>';
    }).join('');
    return '<details '+(open?'open ':'')+'style="margin-top:6px;border:1px solid var(--line);border-radius:12px;padding:2px 10px">'+
      '<summary style="cursor:pointer;padding:9px 0;list-style:none;display:flex;align-items:center;gap:8px">'+
        '<span style="font-weight:700;font-size:13px">'+G.t+'</span>'+
        '<span class="tag" style="font-size:10.5px">'+rows.length+'</span>'+
        (hasPick?'<span class="tag on" style="font-size:10.5px">선택됨</span>':'')+
      '</summary>'+
      '<div class="card-m dim" style="margin:0 0 6px;font-size:11.5px">'+G.d+'</div>'+
      body+'<div style="height:6px"></div></details>';
  }).join('');
  syncApiPick();
}
function pickApiModel(name){
  PICK_API=name; renderApiList();
}
function syncApiPick(){
  const info=document.getElementById('api-pick-info');
  const btn=document.getElementById('api-apply');
  const isApi=ENG.mode==='api';
  if(info){
    if(isApi && PICK_API===ENG.apiModel) info.innerHTML='지금 쓰는 모델: <b>'+esc(ENG.apiModel||'')+'</b>';
    else if(PICK_API) info.innerHTML='고른 모델: <b>'+esc(PICK_API)+'</b> — 아직 적용 전';
    else info.innerHTML='';
  }
  if(btn){ btn.textContent=(isApi && PICK_API===ENG.apiModel)?'적용됨':'적용'; }
}
function applyApiModel(){
  if(!PICK_API){ toast('모델을 먼저 고르세요'); return; }
  fetch('/api/engine',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
    body:new URLSearchParams({mode:'api', model:'', apiModel:PICK_API})})
   .then(r=>r.json()).then(d=>{
     if(!d.ok){ toast(d.error||'바꾸지 못했어요'); return; }
     ENG=d.engine; ENG_TAB='api'; loadModelChip(); renderEngine(); syncApiPick();
     toast('API 모델을 '+PICK_API+' 로 바꿨어요');
   }).catch(()=>toast('바꾸지 못했어요'));
}
let PICK_LOCAL='';
function pickModel(name){ PICK_LOCAL=name; renderEngine(); }
function applyLocalModel(){
  const pick=PICK_LOCAL;
  if(!pick){ toast('모델을 먼저 고르세요'); return; }
  fetch('/api/engine',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
    body:new URLSearchParams({mode:'local', model:pick})})
   .then(r=>r.json()).then(d=>{
     if(!d.ok){ toast(d.error||'바꾸지 못했어요'); return; }
     ENG=d.engine; ENG_TAB='local'; PICK_LOCAL=''; loadEngine(); loadModelChip();
     toast(pick+' 로 바꿨어요');
   }).catch(()=>toast('바꾸지 못했어요'));
}
function telegramTest(){
  fetch('/api/telegram_test',{method:'POST'}).then(r=>r.json()).then(j=>{
    toast(j.ok?'텔레그램으로 보냈어요. 폰을 확인해 보세요':'보내지 못했어요 · '+(j.reason||''));
  }).catch(()=>toast('확인하지 못했어요'));
}
function lineTest(){
  fetch('/api/line_test',{method:'POST'}).then(r=>r.json()).then(j=>{
    toast(j.ok?'라인으로 보냈어요. 폰을 확인해 보세요':'보내지 못했어요 · '+(j.reason||''));
  }).catch(()=>toast('확인하지 못했어요'));
}
let UPD=null, UPD_POLL=null;
function updateCheck(force){
  const body=document.getElementById('upd-body'), tag=document.getElementById('upd-tag');
  if(force&&body){ body.textContent='GitHub 에 물어보는 중…'; if(tag){tag.textContent='확인 중…';tag.className='tag';} }
  fetch(force?'/api/update/check':'/api/settings',{method:force?'POST':'GET'}).then(r=>r.json()).then(d=>{
    UPD = force ? d : (d.update||null);
    renderUpdate(UPD);
  }).catch(()=>{ if(body) body.textContent='확인하지 못했어요.'; });
}
function updWhen(v){
  /* 'T13:03:43Z'(UTC) 와 ' 22:05:18'(로컬) 둘 다 받는다. */
  if(!v) return '';
  const s=String(v).trim();
  const d=/Z$|[+-]\d\d:?\d\d$/.test(s) ? new Date(s) : new Date(s.replace(' ','T'));
  if(isNaN(d.getTime())) return '';
  const p=n=>String(n).padStart(2,'0');
  return d.getFullYear()+'.'+p(d.getMonth()+1)+'.'+p(d.getDate())+
         ' '+p(d.getHours())+':'+p(d.getMinutes());
}
const TIER_LABEL = {
  local: ['로컬', '무료 · 날씨·일정·기억 같은 개인 도구'],
  nano:  ['초저가', '계산·번역·짧은 요약'],
  lite:  ['경량', '단순 웹 조회·검색·요약'],
  main:  ['주력', '인증·결제·쇼핑·웹 조작'],
  pro:   ['고난도', '보고서·심층 분석·설계·세무'],
};
let TIERS = null;

function loadTiers(){
  const box = document.getElementById('tier-body');
  if(!box) return;
  fetch('/api/engine').then(r=>r.json()).then(d=>{
    const t = d.tiers || {};
    TIERS = t;
    const order = d.tierOrder || ['local','nano','lite','main','pro'];
    // 고르는 칸에 넣을 모델 후보: API 목록 + 로컬 목록 + 지금 값
    const apiNames = (d.api||[]).map(m=>m.name);
    const localNames = (d.local||[]).map(m=>m.name);
    const prices = d.prices || {};
    const priceOf = (n)=>{
      const p = prices[n];
      if(!p) return '';
      if(!p.in && !p.out) return '무료';
      return '$'+p.in+' / $'+p.out;
    };
    const optLabel = (n)=> n + (priceOf(n) ? '  ('+priceOf(n)+')' : '');
    let html = '';
    order.forEach(k=>{
      const lab = TIER_LABEL[k] || [k, ''];
      const cur = t[k] || {};
      const list = k==='local' ? localNames : apiNames;
      const names = Array.from(new Set([cur.now, cur.default].filter(Boolean).concat(list)));
      const opts = names.map(n=>'<option value="'+esc(n)+'"'+
        (n===(cur.set||cur.now)?' selected':'')+'>'+esc(optLabel(n))+'</option>').join('');
      html += '<div class="tierrow">'+
        '<div class="tierhead"><b>'+esc(lab[0])+'</b>'+
          '<span class="tierhint">'+esc(lab[1])+'</span></div>'+
        '<select class="tiersel" data-tier="'+k+'">'+
          '<option value=""'+(cur.set?'':' selected')+'>기본값 따름 ('+esc(optLabel(cur.default||cur.now||''))+')</option>'+
          opts+'</select>'+
        '<div class="tiernow">지금: <b>'+esc(cur.now||'-')+'</b>'+
          (priceOf(cur.now)?' <span class="tierprice">'+esc(priceOf(cur.now))+' / 1M</span>':'')+'</div>'+
      '</div>';
    });
    html += '<div class="btn-row"><button class="btn primary" style="margin-top:10px;width:auto" onclick="saveTiers()">계층 모델 저장</button></div>';
    box.innerHTML = html;
  }).catch(()=>{ box.innerHTML='<div class="card-m dim">불러오지 못했어요.</div>'; });
}

function saveTiers(){
  const p = new URLSearchParams();
  document.querySelectorAll('.tiersel').forEach(s=>{ p.append(s.dataset.tier, s.value||''); });
  fetch('/api/engine/tiers',{method:'POST',
    headers:{'Content-Type':'application/x-www-form-urlencoded'}, body:p})
  .then(r=>r.json()).then(j=>{
    if(!j.ok){ toast(j.error||'저장하지 못했어요'); return; }
    toast('계층별 모델을 저장했어요');
    loadTiers();
  }).catch(()=>toast('저장하지 못했어요'));
}

function renderUpdate(u){
  const body=document.getElementById('upd-body'), tag=document.getElementById('upd-tag');
  const btn=document.getElementById('upd-btn');
  if(!body||!tag||!btn) return;
  if(!u){ body.textContent='업데이트 정보를 받지 못했어요.'; return; }
  const inst=(u.installed||'모름'), lat=(u.latest||'?');
  /* 날짜는 '그 버전이 GitHub 에 올라온 시각'으로 통일한다.
 예전엔 설치본에만 '이 맥에 들어온 시각'을 붙여, 같은 커밋인데
 22:34 / 22:23 처럼 달라 보였다(지적).
 같은 커밋이면 한 줄로 합쳐 헷갈릴 일을 없앤다. */
  const latWhen=updWhen(u.at);
  const instWhen=updWhen(u.installed_at);
  const depWhen=updWhen(u.deployed_at);
  const same=(inst===lat);
  const row=(k,v,when)=>'<div class="upd-row"><span class="upd-k">'+k+'</span>'+
      '<span class="upd-v"><b>'+esc(v)+'</b>'+
      (when?'<span class="upd-d">'+esc(when)+'</span>':'')+'</span></div>';
  const rows= same
    ? '<div class="upd-rows">'+row('지금 쓰는 버전', inst, instWhen||latWhen)+'</div>'
    : '<div class="upd-rows">'+row('설치된 버전', inst, instWhen)+row('GitHub 최신', lat, latWhen)+'</div>';
  /* 같은 커밋이면 '설치된 시각'은 부가 정보로만 조용히 덧붙인다. */
  const depNote=(same&&depWhen&&depWhen!==(instWhen||latWhen))
    ? '<div class="upd-dep">이 맥에는 '+esc(depWhen)+' 에 들어왔어요.</div>' : '';
  if(u.deploying){
    /* 배포가 도는 동안엔 설치본이 아직 옛 커밋이라 '업데이트 있음'이 뜬다.
       그걸 새 버전이 있다고 오해하지 않게 '업데이트 중'으로 알린다. */
    tag.textContent='업데이트 중'; tag.className='tag';
    body.innerHTML=rows+
      '<div class="upd-note">지금 새 버전을 넣고 있어요. 1~3분쯤 걸리고, 끝나면 자동으로 바뀝니다.</div>';
    btn.disabled=true; btn.textContent='업데이트 중…';
    /* 배포가 끝나면 카드가 스스로 최신으로 바뀌게 한다.
       사용자가 '다시 확인'을 눌러야만 바뀌면, 끝난 줄 모르고 기다린다. */
    if(!UPD_POLL) UPD_POLL=setTimeout(()=>{UPD_POLL=null; updateCheck(true);}, 5000);
    return;
  }
  if(u.state==='current'){
    tag.textContent='최신'; tag.className='tag on';
    /* 이 맥에만 있는 커밋(아직 GitHub 에 안 올림)이면 그렇다고 밝힌다.
       예전엔 해시가 다르다는 이유로 '업데이트 있음'이라며 되돌리라고 권했다. */
    const note = u.ahead
      ? '최신입니다. 이 맥에만 있는 변경이 GitHub 보다 앞서 있어요(아직 안 올린 커밋).'
      : '최신입니다.';
    body.innerHTML=rows+'<div class="upd-note">'+note+'</div>'+depNote;
    btn.disabled=true; btn.textContent='최신';
  }else if(u.state==='behind'){
    const dc=document.getElementById('upd-card'); if(dc && !dc.dataset.seen) dc.open=true;
    tag.textContent='업데이트 있음'; tag.className='tag off';
    body.innerHTML=rows+
      '<div class="upd-note">새 버전이 올라왔어요.'+
        (u.message?'<br>최신 커밋: '+esc(u.message):'')+'</div>'+depNote;
    btn.disabled=false; btn.textContent='최신으로 업데이트';
  }else if(u.state==='diverged'){
    tag.textContent='갈래 나뉨'; tag.className='tag off';
    body.innerHTML=rows+
      '<div class="upd-note">이 맥과 GitHub 이 서로 다른 갈래예요. 업데이트하면 GitHub 쪽으로 맞춥니다.</div>'+depNote;
    btn.disabled=false; btn.textContent='GitHub 에 맞추기';
  }else if(u.state==='unknown'){
    tag.textContent='버전 모름'; tag.className='tag';
    body.innerHTML=rows+
      '<div class="upd-note">설치 기록이 없어 지금 버전을 몰라요. 업데이트를 누르면 최신본으로 맞춥니다.</div>';
    btn.disabled=false; btn.textContent='최신으로 맞추기';
  }else{
    tag.textContent='확인 실패'; tag.className='tag';
    body.textContent='GitHub 에 닿지 못했어요. 인터넷을 확인하고 다시 확인을 눌러 주세요.';
    btn.disabled=true;
  }
}
function updateAsk(){
  const lat=(UPD&&UPD.latest)||'최신';
  if(!confirm('GitHub 최신본('+lat+')으로 업데이트할까요?\n\n지금 도는 코드는 그대로 두고, 검사를 통과한 뒤에만 바뀝니다. 검사에 실패하면 자동으로 되돌아갑니다. 대화·기억·설정은 건드리지 않습니다.\n\n업데이트 중에는 화면이 잠깐 안 열릴 수 있어요.')) return;
  const btn=document.getElementById('upd-btn'), body=document.getElementById('upd-body'), tag=document.getElementById('upd-tag');
  btn.disabled=true; btn.textContent='업데이트 중…';
  if(tag){tag.textContent='업데이트 중';tag.className='tag';}
  if(body) body.textContent='받아서 검사하는 중이에요. 1~3분쯤 걸립니다.';
  fetch('/api/update/apply',{method:'POST'}).then(r=>r.json()).then(j=>{
    if(j.started||j.ok){ watchUpdate(0); }
    else{ toast(j.reason||'업데이트하지 못했어요'); updateCheck(true); }
  }).catch(()=>{ watchUpdate(0); });
}
let UPDWATCH=null;
function watchUpdate(n){
  if(UPDWATCH) clearTimeout(UPDWATCH);
  const body=document.getElementById('upd-body'), btn=document.getElementById('upd-btn'), tag=document.getElementById('upd-tag');
  fetch('/api/update/progress').then(r=>r.json()).then(d=>{
    const st=d.state||{};
    if(body){
      if(d.running){
        const last=(d.tail||'').split('\n').filter(Boolean).slice(-2).join(' · ');
        body.textContent='업데이트 중이에요. '+(last||'준비 중…');
      }else if(st.state==='current'){
        body.innerHTML='지금 <b>'+esc(st.latest||'')+'</b> 로 최신입니다.';
        if(tag){tag.textContent='최신';tag.className='tag on';}
        if(btn){btn.disabled=true;btn.textContent='최신';}
        toast('업데이트 끝났어요');
        setTimeout(()=>location.reload(),1200);
        return;
      }else if(st.state==='behind'){
        body.innerHTML='아직 <b>'+esc(st.installed||'')+'</b> 입니다. 최신은 <b>'+esc(st.latest||'')+'</b>.';
        if(tag){tag.textContent='업데이트 있음';tag.className='tag off';}
        if(btn){btn.disabled=false;btn.textContent='최신으로 업데이트';}
        if(n>2){ toast('업데이트가 끝나지 않았어요. 로그를 확인해 주세요'); return; }
      }
    }
    if(n<120) UPDWATCH=setTimeout(()=>watchUpdate(n+1),3000);
  }).catch(()=>{ if(n<120) UPDWATCH=setTimeout(()=>watchUpdate(n+1),4000); });
}
function setSec(title, sub){
  return '<div class="setsec"><span class="setsec-t">'+esc(title)+'</span>'+
    (sub?'<span class="setsec-s">'+esc(sub)+'</span>':'')+'</div>';
}
function loadSettings(){
  fetch('/api/settings').then(r=>r.json()).then(d=>{
    if(!d || typeof d !== 'object') d = {};
    if(!Array.isArray(d.logins)) d.logins = [];
    const logins = d.logins.length ? d.logins.map(l=>
      '<div class="kv"><span class="k"><b>'+esc(l.service)+'</b>'+
        (l.account?'<br><span style="font-weight:400;color:var(--ink-3)">'+esc(l.account)+'</span>':'')+'</span>'+
        '<span class="v"><button class="btn danger" onclick="delLogin(\''+esc(l.service)+'\',\''+esc(l.account||'')+'\')">지우기</button></span></div>'
      ).join('')
      : '<div class="empty" style="padding:18px 0">저장된 로그인이 없어요.</div>';

    pageview.innerHTML=
      '<h2 class="page-h">설정</h2>'+
      '<p class="page-sub">맥클이 무엇으로 생각하고, 어디로 알려 주고, 무엇을 기억하는지 정합니다.</p>'+

      // ── 한눈에 ──
      setSec('지금 상태','연결과 사용량')+
      // 토큰 사용량: 숫자가 여섯 줄이라 늘 펼쳐 두면 화면을 다 먹는다. 접어 둔다.
      '<details class="card kcard" id="tok-card"><summary class="ksum">'+
        '<span class="card-t">AI 사용량</span>'+
        '<span class="svc-count" id="tok-count">확인 중…</span></summary>'+
        '<div class="card-m">오늘과 최근 7일에 AI 를 얼마나 썼는지입니다. '+
          '이 맥에서 도는 모델은 돈이 안 들고, Gemini API 로 나간 만큼만 요금이 붙습니다.</div>'+
        '<div id="tok-body"><div class="empty" style="padding:14px 0">불러오는 중…</div></div>'+
      '</details>'+
      '<details class="card kcard" id="svc-card"><summary class="ksum">'+
        '<span class="card-t">연결 상태</span>'+
        '<span class="svc-count" id="svc-count">확인 중…</span></summary>'+
        '<div class="svc-grid" id="svc-grid"></div>'+
        '<div id="svc-meta" class="svc-meta"></div>'+
        '<div id="svc-fix"></div>'+
        '<button class="idea-refresh" onclick="loadServices()" style="margin-top:10px">'+
          '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 5v6h-6"/></svg>'+
          '다시 확인</button>'+
      '</details>'+

      // ── 꾸미기: 카드 셋을 하나로 합쳐 세 줄로 ──
      setSec('화면','테마·밝기·탭 위치')+
      '<div class="card" id="look-card">'+
        '<div class="setrow">'+
          '<div class="setrow-l">밝기</div>'+
          '<div class="seg">'+
            '<button class="'+(curTheme()==='auto'?'on':'')+'" onclick="setTheme(\'auto\')">기기</button>'+
            '<button class="'+(curTheme()==='light'?'on':'')+'" onclick="setTheme(\'light\')">밝게</button>'+
            '<button class="'+(curTheme()==='dark'?'on':'')+'" onclick="setTheme(\'dark\')">어둡게</button>'+
          '</div>'+
        '</div>'+
        '<div class="setrow">'+
          '<div class="setrow-l">탭 위치</div>'+
          '<div class="seg">'+
            '<button class="'+(curTabPos()==='auto'?'on':'')+'" onclick="setTabPos(\'auto\')">자동</button>'+
            '<button class="'+(curTabPos()==='bottom'?'on':'')+'" onclick="setTabPos(\'bottom\')">하단</button>'+
            '<button class="'+(curTabPos()==='right'?'on':'')+'" onclick="setTabPos(\'right\')">오른쪽</button>'+
          '</div>'+
        '</div>'+
      '</div>'+

      // ── AI와 알림 ──
      setSec('AI 모델','무엇으로 생각하게 할지')+
      '<details class="card kcard" id="engine-card"><summary class="ksum">'+
        '<span class="card-t">AI 모델</span>'+
        '<span class="tag" id="engine-tag">확인 중…</span></summary>'+
        '<div class="card-m">맥클이 생각할 때 무엇을 쓸지 정합니다. <b>자동</b>이면 가벼운 일은 이 맥에서, '+
          '웹·복잡한 일은 <b>Gemini API</b> 로 알아서 나눕니다. 직접 고정할 수도 있어요.</div>'+
        '<div class="btn-row">'+
          '<button class="btn ghost" style="margin-top:0;width:auto;flex:1" id="eng-auto" onclick="setEngine(\'auto\')">자동</button>'+
          '<button class="btn ghost" style="margin-top:0;width:auto;flex:1" id="eng-api" onclick="engTab(\'api\')">API</button>'+
          '<button class="btn ghost" style="margin-top:0;width:auto;flex:1" id="eng-local" onclick="engTab(\'local\')">로컬</button>'+
        '</div>'+
        '<div class="card-m dim" id="auto-note" style="margin-top:8px;display:none">'+
          '가벼운 대화·짧은 답장·날씨/일정/기억 같은 비브라우저 일은 <b>로컬</b>, '+
          '웹·브라우저·첨부·복잡한 판단은 <b>API</b> 로 자동으로 보냅니다. '+
          '(0ms 규칙, LLM 분류기 없음)</div>'+
        '<div id="api-box" style="display:none">'+
          '<div class="card-m" style="margin-top:12px">모델을 <b>고르기만</b> 하면 아직 안 바뀝니다. 고른 뒤 아래 <b>적용</b>을 눌러야 다음 작업부터 그 모델로 돕니다.</div>'+'<div id="api-pick-info" class="card-m" style="margin-top:6px"></div>'+
          '<div id="api-list" style="max-height:360px;overflow-y:auto;margin-top:6px;-webkit-overflow-scrolling:touch"></div>'+
          '<div class="btn-row"><button class="btn primary" id="api-apply" style="margin-top:10px" onclick="applyApiModel()">적용</button></div>'+
          '<div class="card-m dim" style="margin-top:8px">적용을 눌러야 다음 작업부터 바뀝니다.</div>'+
        '</div>'+
        '<div id="local-box" style="display:none">'+
          '<div class="card-m" style="margin-top:12px">이 맥에 받아 둔 모델입니다. 도구 호출이 되는 모델을 위에 둡니다.</div>'+
          '<div id="local-list"><div class="card-m dim">찾는 중…</div></div>'+
          '<div style="margin-top:16px;padding-top:14px;border-top:1px solid var(--line)">'+
            '<div class="card-t" style="font-size:14px">로컬용 기억 (짧게)</div>'+
            '<div class="card-m" id="lm-info">불러오는 중…</div>'+
            '<textarea id="lm-text" aria-label="로컬 모델 기억" style="width:100%;min-height:120px;margin-top:8px;padding:10px;border-radius:10px;border:1px solid var(--line);background:transparent;color:inherit;font-size:13px;line-height:1.6;font-family:inherit"></textarea>'+
            '<div class="btn-row">'+
              '<button class="btn ghost" style="margin-top:8px;width:auto;flex:1" onclick="lmReset()">자동 압축으로 되돌리기</button>'+
              '<button class="btn primary" style="margin-top:8px;width:auto;flex:1" onclick="lmSave()">저장</button>'+
            '</div>'+
            '<div class="card-m dim" style="margin-top:8px">로컬 모델일 때만 이 내용이 들어갑니다. 짧을수록 빠릅니다. 비워 두면 자동 압축본을 씁니다.</div>'+
          '</div>'+
        '</div>'+
      '</details>'+
      '<details class="card kcard" id="tier-card"><summary class="ksum">'+
        '<span class="card-t">일 종류별 모델</span><span class="tag">고르기</span></summary>'+
        '<div class="card-m">위에서 <b>자동</b>을 고르면, 일을 다섯 가지로 나눠 각각 알맞은 모델에 보냅니다. '+
          '가벼운 대화는 싼 모델, 보고서·세무처럼 어려운 일은 좋은 모델. 여기서 직접 바꿀 수 있고, '+
          '비워 두면 기본값을 따릅니다.</div>'+
        '<div id="tier-body"><div class="card-m dim">불러오는 중…</div></div>'+
      '</details>'+
      (d.keyOk
        ? '<details class="card kcard"><summary class="ksum">'+
            '<span class="card-t">Gemini API 키</span>'+
            '<span class="tag on">등록됨</span></summary>'+
            '<div class="card-m">Gemini API 를 쓰려면 필요한 열쇠입니다. '+
              '키를 바꾸려면 새 값을 넣어 주세요. 맥 안에만 저장되고 채팅에는 남지 않습니다.</div>'+
            '<form method="post" action="/key" class="field">'+
              '<input type="password" name="key" placeholder="AIza...">'+
              '<button class="btn primary">키 바꾸기</button>'+
            '</form></details>'
        : '<details class="card kcard"><summary class="ksum">'+
            '<span class="card-t">Gemini API 키</span>'+
            '<span class="tag off">없음</span></summary>'+
            '<div class="card-m">Gemini API 를 쓰려면 필요한 열쇠입니다. 없으면 이 맥의 로컬 모델로만 돌아갑니다. '+
              '맥 안에만 저장되고 채팅에는 남지 않습니다.</div>'+
            '<form method="post" action="/key" class="field">'+
              '<input type="password" name="key" placeholder="AIza...">'+
              '<button class="btn primary">키 저장</button>'+
            '</form></details>')+
      '</details>'+

      // ── 알림 ──
      setSec('알림 받기','폰으로 알림·지시')+
      '<details class="card kcard" id="tg-card"><summary class="ksum">'+
        '<span class="card-t">텔레그램</span>'+
        '<span class="tag '+((d.telegram&&d.telegram.ready)?'on':'off')+'">'+((d.telegram&&d.telegram.ready)?'연결됨':'없음')+'</span></summary>'+
        '<div class="card-m">폰 텔레그램으로 맥클에게 <b>일을 시키고 답을 받는</b> 창구입니다. '+
          '알림도 여기로 갑니다. BotFather 에서 봇을 만들면 받는 <b>봇 토큰</b>이 나옵니다. '+
          '값은 맥 안에만 저장되고 채팅에는 남지 않아요.</div>'+
        '<form method="post" action="/telegram_key" class="field">'+
          '<input type="password" name="token" placeholder="봇 토큰 (123456:ABC-DEF...)">'+
          '<input type="text" name="chat_id" placeholder="받는 사람 chat id (선택)">'+
          '<button class="btn primary">저장</button>'+
        '</form>'+
        '<div class="card-m dim" id="tg-state">'+
          ((d.telegram&&d.telegram.ready)?'폰과 연결됐어요.'
            :(d.telegram&&d.telegram.token)?'토큰은 있는데 받는 사람이 아직 없어요. 봇에게 <b>/start 접속코드</b> 를 보내거나 위에 chat id 를 넣어 주세요.'
            :'아직 설정 전이에요.')+
        '</div>'+
        '<button class="btn ghost" style="margin-top:8px;width:auto" onclick="telegramTest()">연결 확인</button>'+
      '</details>'+
      '<details class="card kcard" id="line-card"><summary class="ksum">'+
        '<span class="card-t">라인</span>'+
        '<span class="tag '+((d.line&&d.line.ready)?'on':'off')+'">'+((d.line&&d.line.ready)?'연결됨':'없음')+'</span></summary>'+
        '<div class="card-m"><b>알림만</b> 받는 창구입니다. 맥클에게 일을 시킬 수는 없고, '+
          '텔레그램으로 가는 알림을 라인으로도 같이 받습니다. '+
          '공식 계정의 채널 액세스 토큰과 채널 시크릿을 넣고, 그 계정에 말을 걸면 받는 사람이 자동으로 등록됩니다. '+
          '값은 맥 안에만 저장되고 채팅에는 남지 않아요.</div>'+
        '<form method="post" action="/line_key" class="field">'+
          '<input type="password" name="token" placeholder="채널 액세스 토큰">'+
          '<input type="password" name="secret" placeholder="채널 시크릿">'+
          '<button class="btn primary">저장</button>'+
        '</form>'+
        '<div class="card-m dim" id="line-state">'+
          ((d.line&&d.line.ready)?'받는 사람까지 등록됐어요.'
            :(d.line&&d.line.token)?'토큰은 있는데 받는 사람이 아직 없어요. 공식 계정에 말을 걸어 주세요.'
            :'아직 설정 전이에요.')+
        '</div>'+
        '<button class="btn ghost" style="margin-top:8px;width:auto" onclick="lineTest()">연결 확인</button>'+
      '</details>'+

      // ── 대화와 요령 ──
      setSec('대화와 요령','기록·맥클이 배운 것')+
      '<div class="card">'+
        '<div class="card-h"><div class="card-t">대화 기록</div></div>'+
        '<div class="card-m">'+d.msgCount+'개 메시지가 저장돼 있어요. 지워도 기억은 남고, 지운 대화는 사본으로 남겨 둡니다.</div>'+
        '<div class="btn-row"><button class="btn danger" onclick="clearChat()">대화 기록 지우기</button></div>'+
      '</div>'+
      '<details class="card kcard"><summary class="ksum">'+
        '<span class="card-t">맥클이 배운 요령</span><span class="tag">보기</span></summary>'+
        '<div class="card-m">사이트마다 요령을 적어 두면 맥클이 그 일을 할 때 꺼내 봅니다. '+
          '예: “그 사이트는 삭제 확인창이 뜬다”.</div>'+
        '<div id="skills-box"><div class="card-m dim">불러오는 중…</div></div>'+
        '<button class="btn ghost addbtn" style="margin-top:10px" onclick="skillForm()">+ 요령 추가</button>'+
      '</details>'+

      // ── 관리 ──
      setSec('맥클 관리','업데이트·게스트·맥클이 보는 화면')+
      '<details class="card kcard" id="upd-card"><summary class="ksum">'+
        '<span class="card-t">맥클 업데이트</span>'+
        '<span class="tag" id="upd-tag">확인 중…</span></summary>'+
        '<div class="card-m" id="upd-body">GitHub 최신본과 비교하고 있어요.</div>'+
        '<div class="btn-row cardacts" style="margin-top:12px">'+
          '<button class="btn primary" id="upd-btn" style="margin-top:0;width:auto" onclick="updateAsk()" disabled>업데이트</button>'+
          '<button class="btn ghost" onclick="updateCheck(true)">다시 확인</button>'+
        '</div>'+
      '</details>'+
      '<details class="card kcard" id="guest-card"><summary class="ksum">'+
        '<span class="card-t">게스트 체험</span>'+
        '<span class="tag" id="guest-funnel-tag">확인 중…</span></summary>'+
        '<div class="card-m">다른 사람이 잠깐 써 볼 링크를 만듭니다. 별도 폴더·별도 크롬으로 돌아서 '+
          '내 대화·기억·로그인에는 손대지 못해요.</div>'+
        '<div id="guest-body"><div class="card-m dim">불러오는 중…</div></div>'+
      '</details>'+
      '<details class="card kcard" id="shot-card"><summary class="ksum">'+
        '<span class="card-t">맥클이 보는 화면</span><span class="tag">보기</span></summary>'+
        '<div class="card-m">맥클이 일할 때 쓰는 크롬 탭입니다. 직접 열어 둔 탭은 건드리지 않아요.</div>'+
        '<img id="shot-img" alt="맥클 화면 미리보기" src="/shot.png?t='+Date.now()+'" class="shot" style="margin:12px 0 16px">'+
      '</details>'+

      // ── 로그인과 보안 ──
      setSec('로그인과 보안','저장된 비밀번호·접속 잠금')+
      '<details class="card kcard"><summary class="ksum">'+
        '<span class="card-t">저장된 로그인</span><span class="svc-count">'+d.logins.length+'개</span></summary>'+
        '<div class="card-m">맥클이 대신 로그인할 때 쓰는 계정입니다. 맥의 키체인에만 있고 비밀번호는 화면에도 채팅에도 안 보여요.</div>'+
        logins+
      '</details>'+
      '<details class="card kcard" id="sec-card"><summary class="ksum">'+
        '<span class="card-t">접속 잠금</span><span class="tag">보기</span></summary>'+
        '<div class="card-m" id="sec-body">확인 중…</div>'+
      '</details>';

    renderUpdate(d.update||null);   // 화면을 그린 뒤에 불러야 카드가 있다
    loadSkills();
    loadSecurity();
    loadServices();
    loadTokenStats();
    loadGuest();
    loadEngine();
    loadTiers();
    watchShot();
  });
}
/* ---------- 게스트 체험 ---------- */
let guestTimer=null;
function fmtLeft(sec){
  if(sec<=0) return '만료됨';
  const m=Math.floor(sec/60), s=sec%60;
  return m>0 ? (m+'분'+(s?(' '+s+'초'):'')) : (s+'초');
}
function loadGuest(){
  const body=document.getElementById('guest-body');
  const tag=document.getElementById('guest-funnel-tag');
  if(!body) return;
  clearInterval(guestTimer);
  fetch('/api/guest').then(r=>r.json()).then(d=>{
    if(d.error){ body.innerHTML='<div class="card-m dim">'+esc(d.error)+'</div>'; return; }
    if(tag){
      tag.textContent=d.funnelOn?'인터넷에 열림':'인터넷에 닫힘';
      tag.className='tag '+(d.funnelOn?'on':'off');
    }
    const links=(d.links||[]).map(l=>
      '<div class="kv"><span class="k"><b>'+esc(l.label||'게스트')+'</b><br>'+
        '<span style="font-weight:400;color:var(--ink-3)">남은 '+fmtLeft(l.remaining)+'</span></span>'+
        '<span class="v" style="display:flex;gap:6px">'+
          '<button class="btn ghost" style="margin-top:0;width:auto" onclick="copyGuest(\''+esc(l.url)+'\')">복사</button>'+
          '<button class="btn danger" style="margin-top:0;width:auto" onclick="revokeGuest(\''+esc(l.token)+'\')">끊기</button>'+
        '</span></div>'
    ).join('') || '<div class="empty" style="padding:14px 0">지금 열려 있는 게스트 링크가 없어요.</div>';

    body.innerHTML=
      '<div class="btn-row" style="margin-bottom:10px">'+
        '<button class="btn '+(d.funnelOn?'ghost':'primary')+'" style="margin-top:0;width:auto;flex:1" onclick="toggleFunnel('+(d.funnelOn?0:1)+')">'+
          (d.funnelOn?'인터넷에 닫기':'인터넷에 열기')+'</button>'+
      '</div>'+
      '<div class="card-m" style="margin-bottom:6px">오늘 게스트 사용 '+(d.usageToday||0)+' / '+(d.dailyLimit||30)+'건</div>'+
      '<div class="field" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">'+
        '<select id="guest-min" style="flex:1;min-width:100px;padding:12px 14px;border:1px solid var(--line);border-radius:12px;background:var(--panel);color:var(--ink);font-size:15px">'+
          '<option value="5">5분</option><option value="10">10분</option>'+
          '<option value="30">30분</option><option value="60">1시간</option>'+
        '</select>'+
        '<input id="guest-label" placeholder="이름 (선택)" style="flex:1;min-width:120px;padding:12px 14px;border:1px solid var(--line);border-radius:12px;background:var(--panel);color:var(--ink);font-size:15px">'+
        '<button class="btn primary" style="margin-top:0;width:auto" onclick="newGuest()">링크 만들기</button>'+
      '</div>'+
      '<div style="margin-top:12px">'+links+'</div>'+
      '<div class="card-m dim" style="margin-top:10px">게스트는 웹페이지만 다룰 수 있어요. 로그인·기억·예약·맥 앱 조작은 막혀 있습니다.</div>';
    // 남은 시간 갱신
    guestTimer=setInterval(()=>{ if(curTab==='set') loadGuest(); }, 15000);
  }).catch(()=>{ body.innerHTML='<div class="card-m dim">불러오지 못했어요.</div>'; });
}
function newGuest(){
  const min=(document.getElementById('guest-min')||{}).value||5;
  const label=(document.getElementById('guest-label')||{}).value||'';
  fetch('/api/guest/new',{method:'POST',body:new URLSearchParams({minutes:min,label})})
    .then(r=>r.json()).then(d=>{
      if(d.ok){ toast('링크를 만들었어요 ('+d.minutes+'분)'); copyGuest(d.url); loadGuest(); }
      else toast(d.error||'만들지 못했어요');
    }).catch(()=>toast('만들지 못했어요'));
}
function revokeGuest(tok){
  fetch('/api/guest/revoke',{method:'POST',body:new URLSearchParams({token:tok})})
    .then(r=>{ if(!r.ok) throw new Error('HTTP '+r.status); return r.json().catch(()=>({ok:true})); })
    .then(d=>{
      if(d && d.ok===false) throw new Error(d.reason||'거부됨');
      toast('링크를 끊었어요'); loadGuest();
    }).catch(()=>toast('링크를 끊지 못했어요'));
}
function toggleFunnel(on){
  toast(on?'퍼널을 켜는 중…':'퍼널을 끄는 중…');
  fetch('/api/guest/funnel',{method:'POST',body:new URLSearchParams({on:String(on)})})
    .then(r=>r.json()).then(d=>{
      if(d.needEnable){
        toast('테일스케일에서 퍼널 허용이 필요해요');
        if(d.enableUrl) window.open(d.enableUrl,'_blank');
      } else if(d.ok){ toast(d.funnelOn?'인터넷에 열었어요':'인터넷에서 닫았어요'); }
      else toast(d.error||'바꾸지 못했어요');
      loadGuest();
    }).catch(()=>toast('바꾸지 못했어요'));
}
function copyGuest(url){
  const t=document.createElement('textarea');
  t.value=url; t.style.cssText='position:fixed;opacity:.01;top:0;left:0;font-size:16px';
  document.body.appendChild(t); t.focus(); t.select();
  let ok=false; try{ ok=document.execCommand('copy'); }catch(e){}
  document.body.removeChild(t);
  if(ok) toast('링크를 복사했어요');
  else prompt('링크를 복사하세요', url);
}
/* ---------- 토큰 사용량 ---------- */
function fmtTok(n){ n=n||0;
  if(n>=1000000) return (n/1000000).toFixed(n>=10000000?0:1)+'M';
  if(n>=1000) return (n/1000).toFixed(n>=10000?0:1)+'k';
  return String(n);
}
// 모델별 내역 — 어느 모델이 얼마나 쓰였고 얼마 나갔는지.
// 단가(in/out, 1M 토큰당)를 같이 보여 줘야 '왜 이 모델이 비싼지'가 읽힌다.
function modelTable(rows){
  if(!rows || !rows.length) return '';
  const price = (r)=>{
    if(r.in_price==null && r.out_price==null) return '—';
    if(!r.in_price && !r.out_price) return '무료';
    return '$'+r.in_price+' / $'+r.out_price;
  };
  let h = '<div class="tok-models"><div class="tok-mtitle">모델별</div>'+
    '<div class="tok-mhead"><span>모델</span><span>호출</span><span>토큰</span><span>비용</span></div>';
  rows.forEach(r=>{
    const tok = fmtTok((r.prompt||0)+(r.out||0)+(r.thoughts||0));
    h += '<div class="tok-mrow">'+
      '<span class="tok-mname"><b>'+esc(r.model)+'</b>'+
        '<i class="tok-mprice">'+esc(price(r))+'</i></span>'+
      '<span class="tok-mnum">'+fmtTok(r.calls)+'</span>'+
      '<span class="tok-mnum">'+tok+'</span>'+
      '<span class="tok-mnum">$'+(r.cost_usd||0).toFixed(4)+'</span>'+
    '</div>';
  });
  h += '<div class="tok-mnote">단가는 1M 토큰당 입력 / 출력(USD). 출력에는 생각 토큰도 포함됩니다.</div></div>';
  return h;
}

function loadTokenStats(){
  const body=document.getElementById('tok-body');
  const cnt=document.getElementById('tok-count');
  if(!body) return;
  fetch('/api/token_stats',{cache:'no-store'}).then(r=>r.json()).then(d=>{
    const t=d.today||{}, w=d.week||{};
    if(cnt) cnt.textContent=(t.calls||0)+'회 (오늘)';
    const rate=(v)=> v==null?'—':(Math.round(v*100)+'%');
    const row=(label,a,b)=>'<div class="tok-row"><span class="tok-k">'+label+'</span>'+
      '<span class="tok-v">'+a+'</span><span class="tok-v tok-w">'+b+'</span></div>';
    body.innerHTML =
      '<div class="tok-head"><span class="tok-k"></span><span class="tok-v">오늘</span><span class="tok-v tok-w">7일</span></div>'+
      row('호출', fmtTok(t.calls), fmtTok(w.calls))+
      row('API / 로컬', (t.api_calls||0)+' / '+(t.local_calls||0), (w.api_calls||0)+' / '+(w.local_calls||0))+
      row('입력 토큰', fmtTok(t.prompt), fmtTok(w.prompt))+
      row('캐시 토큰', fmtTok(t.cached), fmtTok(w.cached))+
      row('캐시 적중률', rate(t.cache_hit_rate), rate(w.cache_hit_rate))+
      row('출력 토큰', fmtTok(t.out), fmtTok(w.out))+
      '<div class="tok-row tok-cost"><span class="tok-k">추정 비용</span>'+
        '<span class="tok-v">$'+(t.cost_usd||0).toFixed(4)+'</span>'+
        '<span class="tok-v tok-w">$'+(w.cost_usd||0).toFixed(4)+'</span></div>'+
      modelTable(t.models||[]);
  }).catch(()=>{ if(body) body.innerHTML='<div class="empty" style="padding:14px 0">불러오지 못했어요.</div>'; });
}

/* ---------- 연결된 서비스 ---------- */
function loadServices(){
  const grid=document.getElementById('svc-grid');
  const cnt=document.getElementById('svc-count');
  const fix=document.getElementById('svc-fix');
  if(!grid) return;
  if(cnt) cnt.textContent='확인 중…';
  let _done=false;
  const _to=setTimeout(()=>{ if(!_done&&cnt) cnt.textContent='불러오는 중… (다시 확인을 눌러 주세요)'; },6000);
  fetch('/api/services',{cache:'no-store'}).then(r=>r.json()).then(d=>{
    _done=true; clearTimeout(_to);
    const list=d.services||[];
    cnt.textContent=(d.ok_count||0)+' / '+(d.total||0)+' 연결됨';
    grid.innerHTML=list.map(s=>{
      const cls=s.state==='ok'?'ok':(s.state==='off'?'off':'unknown');
      const label=s.state==='ok'?'연결됨':(s.state==='off'?'꺼짐':'확인 필요');
      return '<button class="svc '+cls+'" title="'+esc(s.desc||'')+'" data-i="'+esc(s.id)+'">'+
        '<div class="svc-ico">'+esc(s.emoji||'•')+'<span class="svc-dot"></span></div>'+
        '<div class="svc-name">'+esc(s.name)+'</div>'+
        '<div class="svc-state">'+esc(s.state==='ok'&&s.detail?s.detail:label)+'</div>'+
      '</button>';
    }).join('');
    grid.querySelectorAll('.svc').forEach(btn=>{
      btn.onclick=()=>{
        const s=list.find(x=>x.id===btn.dataset.i); if(!s) return;
        if(s.state==='ok') toast(s.name+' — '+(s.desc||'연결됨'));
        else toast(s.name+' — '+(s.reason||'연결되지 않았어요')+(s.fix?' · '+s.fix:''));
      };
    });
    const meta=document.getElementById('svc-meta');
    if(meta){
      const ll=d.local_llm||{};
      const parts=[];
      if(d.active_slot) parts.push('활성 슬롯: <b>'+esc(d.active_slot)+'</b>');
      if(ll.state) parts.push('로컬 LLM: '+esc(ll.detail||ll.state));
      meta.innerHTML=parts.join(' · ');
    }
    const offs=list.filter(s=>s.state==='off');
    fix.innerHTML=offs.length?offs.map(s=>
      '<div class="svc-fix"><b>'+esc(s.name)+'</b> — '+esc(s.reason||'연결되지 않았어요')+
      (s.fix?'<br>'+esc(s.fix):'')+'</div>').join(''):'';
  }).catch(()=>{
    _done=true; clearTimeout(_to);
    if(cnt) cnt.textContent='확인하지 못했어요 · 다시 확인';
  });
}
/* 미리보기는 펼쳐 놓은 동안에만 3초마다 새로 받는다.
   접어 두면 요청도 멈춘다(안 보는 화면을 계속 받을 이유가 없다). */
let shotTimer=null;
function watchShot(){
  const card=document.getElementById('shot-card');
  const img=document.getElementById('shot-img');
  if(!card||!img) return;
  const tick=()=>{ if(img) img.src='/shot.png?t='+Date.now(); };
  card.addEventListener('toggle',()=>{
    clearInterval(shotTimer); shotTimer=null;
    if(card.open){ tick(); shotTimer=setInterval(tick,3000); }
  });
}
function loadSecurity(){
  fetch('/api/security').then(r=>r.json()).then(d=>{
    const b=document.getElementById('sec-body');
    if(!b) return;
    const code = d.code
      ? '<div class="kv"><span class="k">같은 와이파이 코드</span><span class="v" style="font-family:ui-monospace,monospace;letter-spacing:.1em">'+esc(d.code)+'</span></div>'
      : '';
    const where = d.lanIp
      ? '<div class="kv"><span class="k">집에서 여는 주소</span><span class="v">'+esc(d.lanIp)+':8765</span></div>'
      : '';
    b.innerHTML =
      '<div class="card-m" style="margin-bottom:10px">밖에서는 테일넷 주소로 열립니다. 같은 와이파이에서 열면 아래 코드를 한 번 넣어야 해요.</div>'+
      where+code+
      (d.trusted
        ? '<div class="btn-row" style="margin-top:12px"><button class="btn ghost" onclick="toggleLan('+(d.openLan?'0':'1')+')">'+
          (d.openLan?'같은 와이파이 코드 다시 켜기':'같은 와이파이 코드 끄기')+'</button></div>'
        : '');
  }).catch(()=>{});
}
function toggleLan(on){
  fetch('/api/security/openlan',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
    body:new URLSearchParams({on:String(on)})})
    .then(r=>r.json()).then(j=>{
      if(j.ok===false){toast(j.reason||'바꾸지 못했어요');return;}
      toast(j.openLan?'코드를 껐어요. 같은 와이파이에서는 바로 열려요':'코드를 켰어요');
      loadSecurity();
    }).catch(()=>toast('바꾸지 못했어요'));
}
function loadSkills(){
  const box=document.getElementById('skills-box');
  if(!box) return;
  fetch('/api/skills').then(r=>r.json()).then(d=>{
    if(!d || !Array.isArray(d.items)) d = {items: []};
    box.innerHTML = d.items.length ? d.items.map(s=>
      '<details class="skill"><summary><span>'+esc(s.title||s.name)+'</span>'+
      '<span class="sk-x" onclick="event.preventDefault();event.stopPropagation();delSkill(\''+esc(s.name)+'\')" title="지우기">×</span></summary>'+
      '<pre class="skillbody">'+esc(s.body.slice(0,1600))+'</pre></details>'
    ).join('') : '<div class="card-m dim">아직 없어요. 자주 하는 일의 요령을 적어 두면 맥클이 그 일을 할 때 참고합니다.</div>';
  }).catch(()=>{ box.innerHTML='<div class="card-m dim">불러오지 못했어요.</div>'; });
}
function delSkill(name){
  if(!confirm('이 절차를 지울까요?')) return;
  fetch('/api/skills/delete',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
    body:new URLSearchParams({name})}).then(()=>{toast('지웠어요');loadSkills();});
}
function skillForm(){
  const box=document.getElementById('skills-box');
  if(!box) return;
  box.innerHTML =
    '<div class="field"><label>이름</label><input id="sk-name" placeholder="예: naver_mail_orders"></div>'+
    '<div class="field"><label>내용</label><textarea id="sk-body" style="min-height:140px;line-height:1.6" '+
      'placeholder="이 사이트에서 이 일을 할 때 이렇게 한다&#10;- 메일함 목록에서 …"></textarea></div>'+
    '<div class="btn-row"><button class="btn primary" style="flex:1;margin-top:0" onclick="saveSkill()">저장</button>'+
    '<button class="btn ghost" onclick="loadSkills()">취소</button></div>';
  document.getElementById('sk-name').focus();
}
function saveSkill(){
  const n=document.getElementById('sk-name').value.trim();
  const b=document.getElementById('sk-body').value.trim();
  if(!n||!b){toast('이름과 내용을 적어 주세요');return;}
  fetch('/api/skills',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
    body:new URLSearchParams({name:n,body:'# '+n.replace(/_/g,' ')+'\n\n'+b})})
    .then(()=>{toast('절차를 저장했어요');loadSkills();});
}
function clearChat(){
  if(!confirm('대화 기록을 모두 지울까요?\n기억은 지워지지 않습니다.'))return;
  fetch('/clear',{method:'POST'}).then(r=>{
    if(!r.ok) throw new Error('HTTP '+r.status);
    return r.json().catch(()=>({ok:true}));
  }).then(d=>{
    if(d && d.ok===false) throw new Error(d.reason||'거부됨');
    toast('대화 기록을 지웠어요'); go('chat');
  }).catch(()=>toast('지우지 못했어요'));
}
function delLogin(service,account){
  if(!confirm(service+' 로그인 정보를 키체인에서 지울까요?'))return;
  fetch('/api/cred/delete',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
    body:new URLSearchParams({service,account})}).then(()=>{toast('지웠어요');loadSettings();});
}

/* ---------- 작업 중 상단 진행 알약 ---------- */
let fpJob=null, fpT0=0, fpTimer=null, fpTitleText='';
function fpEl(id){ return document.getElementById(id); }
function fpPlace(){
  // 머리글 바로 아래에 앉힌다(스크롤해도 따라온다)
  const box=fpEl('fp'), hd=document.querySelector('header');
  if(!box||!hd) return;
  const r=hd.getBoundingClientRect();
  box.style.top=Math.round(Math.max(0,r.bottom)+6)+'px';
  // 알약이 대화를 가리지 않게 그만큼 스크롤 영역을 아래로 줄인다.
  // padding 은 스크롤 내용 안쪽 여백이라 바닥에서 보면 그대로 가린다 → margin 을 쓴다.
  const pad = box.hidden ? 0 : (box.offsetHeight + 8);
  const lg=document.getElementById('log');
  if(lg) lg.style.marginTop = pad ? pad+'px' : '';
}
function fpTick(){
  if(!fpJob) return;
  const s=Math.round((Date.now()-fpT0)/1000);
  const mm=Math.floor(s/60), ss=s%60;
  const sub=fpEl('fp-sub');
  if(sub && !sub.dataset.step){
    sub.textContent='생각하는 중… '+(mm?mm+'분 ':'')+ss+'초';
  }
}
function fpStart(job, title){
  const box=fpEl('fp'); if(!box) return;
  // 같은 작업으로 다시 불리면 지나간 시간·단계를 그대로 둔다
  if(fpJob===job && !box.hidden && !box.classList.contains('done')){
    if(title) fpEl('fp-title').textContent=String(title).trim();
    fpPlace(); return;
  }
  fpJob=job; fpT0=Date.now(); fpTitleText=(title||'').trim();
  box.hidden=false; box.classList.remove('done','open');
  fpEl('fp-title').textContent=fpTitleText||'일하는 중';
  const sub=fpEl('fp-sub'); sub.dataset.step=''; sub.textContent='생각하는 중… 0초';
  fpEl('fp-steps').innerHTML='';
  fpPlace();
  if(fpTimer) clearInterval(fpTimer);
  fpTimer=setInterval(fpTick,1000);
  if(typeof syncJumpBtn==='function'){ requestAnimationFrame(syncJumpBtn); }
}
function fpStep(txt){
  if(!fpJob||!txt) return;
  const list=fpEl('fp-steps'); if(!list) return;
  list.querySelectorAll('.fp-st.run').forEach(n=>n.classList.remove('run'));
  const d=document.createElement('div');
  d.className='fp-st run'; d.textContent=txt;
  list.appendChild(d);
  list.scrollTop=list.scrollHeight;
  const sub=fpEl('fp-sub');
  sub.dataset.step='1'; sub.textContent=txt;
}
function fpSub(txt){
  if(!fpJob) return;
  const sub=fpEl('fp-sub'); if(sub && txt){ sub.dataset.step='1'; sub.textContent=txt; }
}
function fpDone(ok){
  const box=fpEl('fp'); if(!box) return;
  fpJob=null;
  if(fpTimer){ clearInterval(fpTimer); fpTimer=null; }
  if(ok===false){
    const sub=fpEl('fp-sub'); if(sub){ sub.dataset.step='1'; sub.textContent='멈췄어요'; }
    box.classList.add('done');
    setTimeout(()=>{ if(!fpJob){ box.hidden=true; box.classList.remove('done','open'); fpPlace(); } },1800);
    return;
  }
  box.classList.add('done');
  const sub=fpEl('fp-sub'); if(sub){ sub.dataset.step='1'; sub.textContent='끝났어요'; }
  setTimeout(()=>{ if(!fpJob){ box.hidden=true; box.classList.remove('done','open'); fpPlace(); } },1800);
}
if(fpEl('fp-top')){
  fpEl('fp-top').onclick=()=>{ fpEl('fp').classList.toggle('open'); fpPlace(); };
}
if(fpEl('fp-goto')){
  fpEl('fp-goto').onclick=()=>{
    fpEl('fp').classList.remove('open');
    if(curThread!=='main'){ setThread('main','기본 채팅'); }
    go('chat'); jumpScroll(log.scrollHeight);
  };
}
/* 멈추기는 되돌릴 수 없고, 손이 미끄러져 눌리기 쉬운 자리다.
   한 번 누르면 3초 동안 '한 번 더 누르면 멈춰요' 로 바뀌고,
   그 안에 다시 눌러야 실제로 취소한다. 3초가 지나면 저절로 풀린다. */
let fpStopArm=0;
if(fpEl('fp-stop')){
  fpEl('fp-stop').onclick=(ev)=>{
    if(ev){ ev.stopPropagation(); }
    const b=fpEl('fp-stop');
    if(b.disabled) return;
    const now=Date.now();
    if(!fpStopArm || now-fpStopArm>3000){
      fpStopArm=now;
      b.classList.add('arm');
      b.textContent='한 번 더 누르면 멈춰요';
      clearTimeout(window.__fpStopT);
      window.__fpStopT=setTimeout(()=>{
        fpStopArm=0;
        if(b){ b.classList.remove('arm'); b.textContent='멈추기'; }
      },3000);
      return;
    }
    clearTimeout(window.__fpStopT); fpStopArm=0;
    b.classList.remove('arm');
    b.disabled=true; b.textContent='멈추는 중…';
    const back=()=>{ b.disabled=false; b.textContent='멈추기'; };
    fetch('/api/cancel',{method:'POST'}).then(r=>r.json()).then(j=>{
      if(!j.ok){ toast(j.reason||'진행 중인 작업이 없어요'); back(); return; }
      toast('멈추라고 했어요');
      const s=fpEl('fp-sub'); if(s){ s.dataset.step='1'; s.textContent='멈추는 중…'; }
      setTimeout(back,3000);
    }).catch(()=>{ toast('취소 요청을 보내지 못했어요'); back(); });
  };
}
window.addEventListener('resize',fpPlace);
window.addEventListener('scroll',()=>{ if(fpJob||!fpEl('fp').hidden) fpPlace(); },{passive:true});

/* ---------- 작업 중 화면 미리보기 + 직접 조작 (Open browser / Take control) ---------- */
let peekTimer=null, peekTake=false;
window.__shotmeta={w:null,h:null};
function setPeek(on){
  const box=document.getElementById('livepeek');
  const img=document.getElementById('livepeek-img');
  if(!box||!img) return;
  if(on){
    if(box.hidden){ box.hidden=false; }
    if(!peekTimer){
      const tick=()=>{
        img.src='/shot.png?t='+Date.now();
        if(peekTake) fetch('/api/shotmeta').then(r=>r.json()).then(m=>{window.__shotmeta=m||{};}).catch(()=>{});
      };
      tick(); peekTimer=setInterval(tick,2500);
    }
  } else {
    box.hidden=true; box.classList.remove('big','take');
    peekTake=false;
    if(peekTimer){ clearInterval(peekTimer); peekTimer=null; }
    const tk=document.getElementById('peek-take'), rs=document.getElementById('peek-resume');
    if(tk) tk.hidden=false; if(rs) rs.hidden=true;
  }
  if(typeof syncJumpBtn==='function'){
    syncJumpBtn();
    requestAnimationFrame(syncJumpBtn);
    setTimeout(syncJumpBtn,220);
  }
}
function setPeekTake(on){
  const box=document.getElementById('livepeek');
  const tk=document.getElementById('peek-take'), rs=document.getElementById('peek-resume');
  const lb=document.getElementById('livepeek-label');
  if(!box) return;
  if(peekTake===!!on) return;
  peekTake=!!on;
  box.classList.toggle('take', peekTake);
  if(tk) tk.hidden=peekTake; if(rs) rs.hidden=!peekTake;
  if(lb) lb.textContent = peekTake ? '직접 조작 중 — 화면을 누르면 눌려요' : '지금 화면';
  if(peekTake) fetch('/api/shotmeta').then(r=>r.json()).then(m=>{window.__shotmeta=m||{};}).catch(()=>{});
  syncJumpBtn();
}
if(document.getElementById('livepeek-toggle')){
  document.getElementById('livepeek-toggle').onclick=()=>{
    document.getElementById('livepeek').classList.toggle('big');
    syncJumpBtn();
  };
}
if(document.getElementById('livepeek-img')){
  // 직접 조작 중 + 크게 본 상태에서는 그림을 누르면 그 좌표를 브라우저에 전달한다
  const lp=document.getElementById('livepeek-img');
  lp.addEventListener('click', (ev)=>{
    const box=document.getElementById('livepeek'), img=ev.currentTarget;
    if(!peekTake || !box.classList.contains('big')) return;
    if(lp._dragSent && Date.now()-lp._dragSent<900) return;
    ev.preventDefault(); ev.stopPropagation();
    const rect=img.getBoundingClientRect();
    const m=window.__shotmeta||{};
    const w=m.w||img.naturalWidth, h=m.h||img.naturalHeight;
    if(!w||!h) return;
    const x=(ev.clientX-rect.left)/rect.width*w;
    const y=(ev.clientY-rect.top)/rect.height*h;
    img.style.opacity='.6';
    interact({kind:'click',x:Math.round(x),y:Math.round(y)}).then(()=>{
      setTimeout(()=>{ img.style.opacity='1'; img.src='/shot.png?t='+Date.now(); }, 300);
    });
  });
  // 끌기(드래그)도 전달한다 
  {
    let d0=null, moved=false;
    const toXY=(ev)=>{const img=lp; const r=img.getBoundingClientRect(); const m=window.__shotmeta||{};
      const w=m.w||img.naturalWidth, h=m.h||img.naturalHeight;
      return [Math.round((ev.clientX-r.left)/r.width*w), Math.round((ev.clientY-r.top)/r.height*h)];};
    lp.style.touchAction='none';
    lp.addEventListener('pointerdown', (ev)=>{
      const box=document.getElementById('livepeek');
      if(!peekTake || !box.classList.contains('big') || ev.button!==0) return;
      ev.preventDefault(); moved=false; d0=toXY(ev);
      try{ lp.setPointerCapture(ev.pointerId); }catch(e){}
    });
    lp.addEventListener('pointermove', (ev)=>{ if(!d0) return; const p=toXY(ev);
      if(Math.abs(p[0]-d0[0])+Math.abs(p[1]-d0[1])>6) moved=true; });
    lp.addEventListener('pointerup', (ev)=>{
      if(!d0) return; const a=d0; d0=null;
      if(!moved) return;
      const b=toXY(ev);
      lp._dragSent=Date.now();
      lp.style.opacity='.6';
      interact({kind:'drag', x1:a[0], y1:a[1], x2:b[0], y2:b[1]}).then(()=>{
        setTimeout(()=>{ lp.style.opacity='1'; lp.src='/shot.png?t='+Date.now(); }, 300);
      });
    });
    lp.addEventListener('pointercancel', ()=>{ d0=null; });
  }
}
if(document.getElementById('peek-take')){
  document.getElementById('peek-take').onclick=async ()=>{
    const r=await fetch('/api/takeover',{method:'POST'});
    const j=await r.json().catch(()=>({}));
    if(j.ok){ setPeekTake(true); toast('브라우저를 넘겼어요. 화면을 눌러 직접 조작하세요'); }
    else toast(j.reason||'지금은 넘길 수 없어요');
  };
}
if(document.getElementById('peek-resume')){
  document.getElementById('peek-resume').onclick=async ()=>{
    const r=await fetch('/api/takeover/resume',{method:'POST'});
    const j=await r.json().catch(()=>({}));
    if(j.ok){ setPeekTake(false); toast('다시 맡겼어요'); loadHistory(); }
    else toast(j.reason||'되돌릴 작업이 없어요');
  };
}

/* ---------- 주기 확인 ---------- */
let netDown=false;
function setNet(ok){
  if(ok===netDown) return;
  netDown=ok;
  const b=document.getElementById('offline');
  if(b) b.classList.toggle('on', ok);
}
let lastMsgKey='';
let lastServerFp='';
/* ★글자 수는 '코드 포인트'로 센다.
 서버(/api/state)는 파이썬 len 으로 세는데, JS 의.length 는 이모지를 2로 센다.
 둘이 1자만 달라도 지문이 영영 안 맞아 7초마다 대화를 통째로 다시 그렸고,
 그때마다 화면이 바닥으로 튀었다(신고). */
function charLen(t){ return t ? Array.from(t).length : 0; }
function msgKey(items){
  const n=items.length;
  const l=items[n-1]||{};
  return n+':'+(l.ts||0)+':'+charLen(l.text)+':'+(l.done?'1':'0');
}
function pollState(){
  // 7초마다 대화 411KB 를 통째로 받으면 하루 5GB 다(실측).
  // 폴링은 '바뀌었나'만 알면 되므로 /api/state 의 지문만 받는다.
  fetch('/api/state?thread='+encodeURIComponent(curThread)).then(r=>{ setNet(false); return r.json(); }).then(h=>{
    updateBadge(h.unread||0, h.unreadTitles);
    // 대화 탭을 보고 있는 동안 예약 결과가 도착하면 화면에 바로 그린다.
    // (보고 있으니 배지도 안 뜨고, 새로고침 전까지 안 보이던 문제)
    const k=h.fp||'';
    if(k && k===lastServerFp) { /* 바뀐 것 없음 — 아무것도 하지 않는다 */ }
    else if(k!==lastMsgKey){
      lastMsgKey=k;
      if(!h.active && !curJob && chatview.style.display!=='none'){
        // 위로 올려 읽는 중이면 화면을 끌어내리지 않는다. 바닥 근처였을 때만 따라간다.
        const wasBottom=nearBottom();
        loadHistory().then(()=>{
          if(wasBottom) setTimeout(()=>{ jumpScroll(log.scrollHeight); },350);
        });
      }
    }
    // 다른 탭을 보고 있어도 새 자동 결과를 알 수 있게
    // (예약·선제 작업은 진행 카드를 만들지 않는다. 결과만 남는다)
    // 화면 미리보기는 '작업이 도는 동안' 켠다(카드 상태와 무관하게)
    // 화면 미리보기는 '브라우저를 실제로 쓰는 작업'에만 띄운다.
    setPeek((!!h.active && !!h.browser || !!h.takeover) && chatview.style.display!=='none');
    setPeekTake(!!h.takeover);
    // 우상단 모델 배지: 도는 작업이 있으면 그 작업의 모델, 없으면 설정값
    setRunModel(h.active ? (h.runModel||'') : '');
    // 로컬→API 에스컬레이션처럼 작업 id 가 도중에 바뀌면 옛 카드에 묶여
    // 새 작업이 붙지 않는다(신고: 1단계만 보이고 결과가 안 뜸).
    if(h.active && (!curJob || curJob!==h.active) && !h.auto && chatview.style.display!=='none'){
      attachJob(h.active, h.progress||[], h.runTitle||'');
    }
    // 알약은 화면 상태와 무관하게 '지금 서버에서 도는 작업'을 따라간다.
    // 다른 탭에 있어도, 방금 작업이 바뀌었어도 여기서 맞춘다.
    if(h.active && !h.auto){
      if(fpJob!==h.active) fpStart(h.active, h.runTitle||'');
      else if(h.runTitle){ const tt=fpEl('fp-title'); if(tt) tt.textContent=h.runTitle; }
    } else if(!h.active && fpJob){
      // 서버에 도는 작업이 없는데 알약이 떠 있으면 닫는다
      fpDone(true);
    }
    if(!h.active && curJob){
      // 작업이 끝났는데 화면이 못 받았으면 다시 그린다
      setRunModel('');          // 배지는 곧바로 설정값으로 되돌린다
      // ★pollState 가 방금 lastMsgKey 를 새 fp 로 바꿔 둔 뒤라, loadHistory 가
      // '바뀐 것 없다'며 그리기를 건너뛰었다(신고: 새로고침해야 결과가 보임).
      lastMsgKey=''; lastServerFp='';
      setTimeout(()=>{ if(chatview.style.display!=='none') loadHistory(); }, 800);
    }
    /* ★서버에 대기 작업이 없는데 사람 차례 카드가 남아 있으면 지운다.
 취소·재개 뒤 새로고침 전까지 카드와 입력칸이 계속 떠 있던 원인. */
    if(!h.pausedJob && document.getElementById('ho-card')){
      const _hc=document.getElementById('ho-card');
      const _r=_hc.closest('.row'); if(_r) _r.remove(); else _hc.remove(); stopLive();
      if(hstat.classList.contains('wait')) setStat(curJob?'run':'', curJob?'작업 중':'준비됨');
    }
  }).catch(()=>{ setNet(true); });
}
setInterval(pollState, 7000);
/* ---------- 맨 아래로 버튼 ---------- */
function syncJumpBtn(){
  const btn=document.getElementById('jumpbottom');
  if(!btn) return;
  const show = !nearBottom() && chatview.style.display!=='none';
  btn.hidden=!show;
  /* 입력창(과 미리보기 패널) 바로 위 오른쪽에 앉힌다.
     오른쪽 탭 레일과 겹치지 않게 입력창의 오른쪽 끝을 기준으로 삼는다. */
  const peek=document.getElementById('livepeek');
  const comp=document.getElementById('composer');
  const peekOn = peek && !peek.hasAttribute('hidden');
  const cr = comp ? comp.getBoundingClientRect() : null;
  let bottom = cr ? (window.innerHeight - cr.top + 10) : 96;
  if(peekOn && peek) bottom += peek.offsetHeight + 4;
  bottom = Math.min(bottom, window.innerHeight - 96);
  btn.style.bottom=Math.round(Math.max(12,bottom))+'px';
  if(cr){
    const right = Math.max(12, window.innerWidth - cr.right + 10);
    btn.style.right=Math.round(right)+'px';
  }
}
if(document.getElementById('jumpbottom')){
  document.getElementById('jumpbottom').onclick=()=>{
    jumpScroll(log.scrollHeight);
    setTimeout(()=>{ jumpScroll(log.scrollHeight); syncJumpBtn(); },180);
  };
}

/* ★사용자가 직접 손대면 복원을 즉시 양보한다.
   안 그러면 몇 초 동안 내 손짓을 무시하고 제자리로 되돌린다. */
['touchstart','pointerdown','wheel','keydown'].forEach(ev=>{
  document.addEventListener(ev,()=>{ if(logRestoreTimer) cancelRestore(); },{passive:true,capture:true});
});

/* 스크롤할 때마다 읽던 자리를 남긴다(앱을 다녀와도 그 자리로) */
if(log){
  log.addEventListener('scroll',()=>{
    lastScrollTs=Date.now();
    saveLogTop(false); syncJumpBtn();
    // 맨 위에 닿으면 예전 대화를 한 묶음 더 붙인다
    if(log.scrollTop<90 && HIST_TOP && HIST_TOP.isConnected && !HIST_LOADING) loadOlder();
  },{passive:true});
}
window.addEventListener('pagehide',()=>saveLogTop(true));
window.addEventListener('beforeunload',()=>saveLogTop(true));
/* bfcache 에서 되살아난 경우(폰에서 앱 다녀올 때 흔하다) */
window.addEventListener('pageshow',()=>{
  if(curTab!=='chat') return;
  if(chatview.style.display==='none') return;
  // 돌아오면 마지막 대화가 먼저다. 일부러 올려 읽던 자리만 복원한다.
  restoreLogTop(1200);
});

/* 화면을 떠날 때 위치를 남기고, 돌아오면 그 자리로 되돌린다. */
let resumeTop=null;
document.addEventListener('visibilitychange',()=>{
  if(document.visibilityState==='hidden'){
    try{ resumeTop={top:log.scrollTop, bottom:nearBottom()}; }catch(e){ resumeTop=null; }
    saveLogTop(true);
    return;
  }
  pollState();
  if(!resumeTop) return;
  const was=resumeTop; resumeTop=null;
  const restore=()=>{
    if(chatview.style.display==='none') return;
    // 바닥을 보고 있었다면 바닥으로. 위에서 읽던 중이었고 그게 방금이면 그 자리로.
    if(was.bottom || (Date.now()-lastScrollTs) > RESTORE_MAX_AGE) jumpScroll(log.scrollHeight);
    else jumpScroll(was.top);
  };
  requestAnimationFrame(()=>{ restore(); requestAnimationFrame(restore); });
  setTimeout(restore,350);
});


/* ---------- 서랍(메뉴·사이드 채팅·미니앱) ---------- */
const drawer=document.getElementById('drawer');
function openDrawer(){
  drawer.classList.add('on');
  drawer.setAttribute('aria-hidden','false');
  loadDrawer();
}
function closeDrawer(){
  drawer.classList.remove('on');
  drawer.setAttribute('aria-hidden','true');
}
document.getElementById('menu-btn').onclick=openDrawer;
document.getElementById('drawer-close').onclick=closeDrawer;
document.getElementById('drawer-bg').onclick=closeDrawer;
/* 서랍을 왼쪽으로 밀면 닫힌다. 배경 여백이 좁아 손가락으로 닫기 어려웠다. */
(function(){
  const pn=document.getElementById('drawer-panel');
  if(!pn) return;
  let sx=0, sy=0, dx=0, dragging=false;
  pn.addEventListener('touchstart',e=>{
    if(!drawer.classList.contains('on')||e.touches.length!==1) return;
    sx=e.touches[0].clientX; sy=e.touches[0].clientY; dx=0; dragging=true;
    pn.style.transition='none';
  },{passive:true});
  pn.addEventListener('touchmove',e=>{
    if(!dragging||e.touches.length!==1) return;
    dx=e.touches[0].clientX-sx;
    const dy=Math.abs(e.touches[0].clientY-sy);
    if(dy>Math.abs(dx)+18){ dragging=false; pn.style.transition=''; pn.style.transform=''; return; }
    if(dx<0) pn.style.transform='translateX('+dx+'px)';
  },{passive:true});
  pn.addEventListener('touchend',()=>{
    if(!dragging) return; dragging=false;
    pn.style.transition='';
    if(dx<-60){ closeDrawer(); }
    pn.style.transform='';
  });
})();
/* 키보드로도 닫힌다. 예전엔 배경을 눌러야만 닫혀서, 키보드만 쓰는
 사람에게는 서랍이 화면을 덮은 채로 남았다(점검). */
document.addEventListener('keydown',e=>{
  if(e.key==='Escape' && drawer.classList.contains('on')){ e.preventDefault(); closeDrawer(); }
});
document.getElementById('dw-main').onclick=()=>{
  closeDrawer(); go('chat'); setThread('main','기본 채팅');
};
document.getElementById('dw-appmake').onclick=()=>{
  closeDrawer(); go('app');
  setTimeout(()=>{ const r=document.getElementById('appreq'); if(r) r.focus(); },240);
};
document.getElementById('dw-newthread').onclick=()=>newThread();

function loadDrawer(){
  // 미니앱 목록
  fetch('/api/apps').then(r=>r.json()).then(d=>{
    const host=document.getElementById('dw-apps');
    if(!host) return;
    const apps=d.apps||[];
    if(!apps.length){ host.innerHTML=''; return; }
    host.innerHTML='';
    apps.forEach(a=>{
      const b=el('button','dw-item');
      b.innerHTML='<span class="dw-ico">'+esc(a.icon||'🧩')+'</span>'+
        '<span class="dw-t">'+esc(a.title||a.slug)+'</span>';
      b.onclick=()=>{ closeDrawer(); openApp(a); };
      host.appendChild(b);
    });
  }).catch(()=>{});
  // 사이드 채팅 목록
  fetch('/api/threads').then(r=>r.json()).then(d=>{
    const host=document.getElementById('dw-threads');
    if(!host) return;
    const ts=d.threads||[];
    if(!ts.length){ host.innerHTML='<div class="dw-empty">아직 사이드 채팅이 없어요.</div>'; return; }
    host.innerHTML='';
    ts.forEach(t=>{
      const row=el('div','dw-item'+(t.slug===curThread?' on':''));
      row.setAttribute('role','button');
      row.innerHTML='<span class="dw-ico">🗂</span>'+
        '<span class="dw-t">'+esc(t.title||'사이드 채팅')+
        '<small>'+esc(dayLabel(t.updated))+' · '+t.count+'개</small></span>';
      row.onclick=()=>{ closeDrawer(); go('chat'); setThread(t.slug,t.title); };
      const rn=el('button','dw-x dw-ren');
      rn.setAttribute('aria-label','이름 바꾸기');
      rn.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 20h4l10-10a2.5 2.5 0 0 0-3.5-3.5L4.5 16.5V20z"/></svg>';
      rn.onclick=(e)=>{ e.stopPropagation();
        const v=prompt('대화 이름', t.title||'사이드 채팅');
        if(v===null) return;
        fetch('/api/threads/rename',{method:'POST',
          headers:{'Content-Type':'application/x-www-form-urlencoded'},
          body:new URLSearchParams({slug:t.slug,title:v.trim()||t.title})})
        .then(r=>r.json()).then(()=>{
          if(curThread===t.slug){ curThreadTitle=v.trim()||t.title; renderThreadBar(); }
          loadDrawer();
        }).catch(()=>toast('바꾸지 못했어요'));
      };
      row.appendChild(rn);
      const x=el('button','dw-x');
      x.setAttribute('aria-label','이 대화 지우기');
      x.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"/></svg>';
      x.onclick=(e)=>{ e.stopPropagation();
        if(!confirm('「'+(t.title||'사이드 채팅')+'」 대화를 지울까요?')) return;
        fetch('/api/threads/delete',{method:'POST',
          headers:{'Content-Type':'application/x-www-form-urlencoded'},
          body:new URLSearchParams({slug:t.slug})})
        .then(r=>{ if(!r.ok) throw new Error('HTTP '+r.status); return r.json().catch(()=>({ok:true})); })
        .then(d=>{
          if(d && d.ok===false) throw new Error(d.reason||'거부됨');
          if(curThread===t.slug) setThread('main','기본 채팅');
          loadDrawer(); toast('지웠어요');
        }).catch(()=>toast('지우지 못했어요'));
      };
      row.appendChild(x);
      host.appendChild(row);
    });
  }).catch(()=>{});
}

function newThread(){
  const title='새 대화';
  fetch('/api/threads/new',{method:'POST',
    headers:{'Content-Type':'application/x-www-form-urlencoded'},
    body:new URLSearchParams({title})})
  .then(r=>r.json()).then(j=>{
    if(!j.ok){ toast('만들지 못했어요'); return; }
    closeDrawer(); go('chat'); setThread(j.thread.slug, j.thread.title);
    setTimeout(()=>{ if(goalEl) goalEl.focus(); },260);
  }).catch(()=>toast('맥클에 닿지 못했어요'));
}

/* ---------- 테마 ---------- */
function applyTheme(v){
  if(v==='dark'||v==='light') document.documentElement.setAttribute('data-theme',v);
  else document.documentElement.removeAttribute('data-theme');
  try{localStorage.setItem('theme',v||'auto');}catch(e){}
  syncThemeColor();
}
function syncThemeColor(){
  const m=document.querySelector('meta[name=theme-color]');
  if(!m) return;
  const dark = document.documentElement.getAttribute('data-theme')==='dark'
    || (!document.documentElement.getAttribute('data-theme')
        && window.matchMedia('(prefers-color-scheme: dark)').matches);
  m.setAttribute('content', dark ? '#121110' : '#f5f3ef');
}
function curTheme(){try{return localStorage.getItem('theme')||'auto';}catch(e){return 'auto';}}
const MACCLE_MARK='<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="3.4" fill="var(--bg)"/><circle cx="12" cy="12" r="7.2" fill="none" stroke="var(--bg)" stroke-width="1.6" opacity=".55"/></svg>';
/* 탭 위치: auto(기기 폭 보고) · bottom(하단) · right(오른쪽 레일) */
function curTabPos(){try{return localStorage.getItem('tabpos')||'auto';}catch(e){return 'auto';}}
function applyTabPos(v){
  const pos=(v==='bottom'||v==='right')?v:'auto';
  const root=document.documentElement;
  if(pos==='auto') root.removeAttribute('data-tabpos');
  else root.setAttribute('data-tabpos',pos);
  try{localStorage.setItem('tabpos',pos);}catch(e){}
}
function setTabPos(v){
  applyTabPos(v);
  toast(v==='bottom'?'탭을 아래에 둡니다':(v==='right'?'탭을 오른쪽에 둡니다':'기기 폭에 맞춥니다'));
  loadSettings();
}
function setTheme(v){applyTheme(v);toast(v==='auto'?'기기 설정을 따릅니다':(v==='dark'?'어두운 화면':'밝은 화면'));loadSettings();}

/* ---------- 시작 ---------- */
loadModelChip();
try{applyTheme(localStorage.getItem('theme')||'auto');applyTabPos(localStorage.getItem('tabpos')||'auto');}catch(e){}
if(window.matchMedia) window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change',syncThemeColor);
/* 새로고침 뒤에는 보던 탭으로 돌아간다 */
go(curTab||'chat');
setThread(curThread, curThread==='main'?'기본 채팅':'');
window.addEventListener('beforeunload',()=>{if(stream)stream.close();});
</script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
def index():
    return PAGE


@app.get("/api/history")
def api_history(thread: str = "main", limit: int = 300, offset: int = 0):
    thread = thread or "main"
    # limit/offset 으로 옛 대화를 거꾸로 더 받아 갈 수 있다.
    # (예전엔 300개에서 잘려 그 앞 대화는 화면에 닿지도 않았다)
    limit = max(1, min(int(limit or 300), 500))
    offset = max(0, int(offset or 0))
    msgs = store.read_messages(limit, thread=thread, offset=offset)
    act = active_job()
    wait = waiting_job()
    # 사람 차례를 기다리는 작업은 '진행 중'이 아니다.
    # 진행 카드를 띄우면 사용자가 계속 돌고 있는 줄 알고 기다린다.
    paused = bool(wait) and wait.get("id") == act
    prog = []
    if act:
        prog = [e for e in job_events(act) if e.get("kind") == "step"]
        if offset == 0 and not paused and not any(m.get("job") == act for m in msgs):
            msgs.append({"role": "assistant", "text": "생각 중…", "job": act,
                         "done": False,
                         "thread": thread, "ts": time.time()})
    run = running_info()
    # 로그인 카드는 "지금 그 작업이 실제로 기다리고 있을 때"만 띄운다.
    # 대기 작업이 사라졌는데 카드만 남으면 화면이 영원히 '입력 필요'가 된다.
    need_cred = None
    wait_svc = (wait or {}).get("service") or ""
    for f in sorted(HANDOFF.glob("cred-*.json")):
        try:
            d = json.loads(f.read_text())
        except Exception:
            continue
        svc = d.get("service") or f.stem.replace("cred-", "")
        if wait and (svc == wait_svc or not wait_svc):
            need_cred = d
            break
        # 짧은 유예(2분) 안의 요청만 살려 둔다. 그 뒤엔 대기 작업이 없으면 정리.
        try:
            if time.time() - f.stat().st_mtime > 120:
                f.unlink()
        except Exception:
            pass
    if paused:
        # 대기 중인 작업의 말풍선이 "생각 중…"으로 남아 있으면 오해를 준다
        for m in msgs:
            if m.get("job") == act and not m.get("done") and \
                    (m.get("text") or "").strip() in ("생각 중…", "생각 중..."):
                m["text"] = "사람의 입력을 기다리고 있어요."
    unread = [m for m in msgs if m.get("unread")]
    return {"items": msgs, "thread": thread,
            "active": None if paused else act,
            "pausedJob": act if paused else None,
            "progress": [] if paused else prog,
            "unread": len(unread),
            "unreadTitles": [{"title": m.get("title") or "",
                              "origin": m.get("origin") or ""} for m in unread[-5:]],
            "handoff": pending_handoff(), "needCred": need_cred,
            "waiting": wait, "keyOk": has_key(),
            "running": bool(run and run.get("alive")),
            "auto": bool((run or {}).get("auto")),
            # 지금 도는 작업의 모델(예약별로 다를 수 있다). 없으면 화면이 설정값을 쓴다.
            "runModel": (run or {}).get("model") or "",
            "runTitle": (run or {}).get("title") or "",
            "step": (run or {}).get("step"), "note": (run or {}).get("note"),
            # 화면 미리보기는 브라우저를 실제로 건드린 작업에만 띄운다
            "browser": bool((run or {}).get("browser"))}


@app.get("/api/state")
def api_state(thread: str = "main"):
    """폴링용 가벼운 상태. 대화 목록(items)은 빼고 지문만 준다.

    7초마다 411KB 를 받으면 하루 5GB 다(실측).
    지문이 바뀌었을 때만 화면이 /api/history 로 전체를 받아 간다.
    """
    thread = thread or "main"
    # 지문은 파일이 바뀔 때만 다시 센다. 7초마다 638줄을 다시 파싱하면
    # 대화가 길어질수록 낭비가 커진다.
    try:
        stt = store.MSG.stat()
        key = (thread, stt.st_mtime_ns, stt.st_size)
    except Exception:
        stt, key = None, (thread, 0, 0)
    global _STATE_FP_CACHE
    try:
        _STATE_FP_CACHE
    except NameError:
        _STATE_FP_CACHE = {}
    cached = _STATE_FP_CACHE.get(key)
    if cached is None:
        msgs = store.read_messages(300, thread=thread, offset=0)
        last = msgs[-1] if msgs else {}
        cached = {
            "count": len(msgs),
            "last_ts": last.get("ts") or 0,
            "last_len": len(last.get("text") or ""),
            "last_done": "1" if last.get("done") else "0",
            "unread": [{"title": m.get("title") or "",
                        "origin": m.get("origin") or ""}
                       for m in msgs if m.get("unread")][-5:],
            "unread_n": sum(1 for m in msgs if m.get("unread")),
        }
        _STATE_FP_CACHE = {key: cached}   # 한 개만 들고 있는다
    act = active_job()
    wait = waiting_job()
    paused = bool(wait) and wait.get("id") == act
    run = running_info()
    count = cached["count"]
    fp = "%d:%s:%d:%s" % (count, cached["last_ts"], cached["last_len"],
                          cached["last_done"])
    # /api/history 는 작업 중일 때 '생각 중…' 말풍선을 덧붙인다.
    # 지문도 같은 모양이어야 화면이 7초마다 전체를 다시 받지 않는다.
    if act and not paused:
        fp = "%d:busy:%s:0" % (count + 1, act)
    return {"thread": thread, "fp": fp, "count": count,
            "active": None if paused else act,
            "pausedJob": act if paused else None,
            "unread": cached["unread_n"],
            "unreadTitles": cached["unread"],
            "running": bool(run and run.get("alive")),
            "auto": bool((run or {}).get("auto")),
            "runModel": (run or {}).get("model") or "",
            "runTitle": (run or {}).get("title") or "",
            "step": (run or {}).get("step"), "note": (run or {}).get("note"),
            "browser": bool((run or {}).get("browser")) or bool(wait and (wait.get("kind") or "") == "takeover"),
            "takeover": bool(wait and (wait.get("kind") or "") == "takeover"),
            "keyOk": has_key()}


@app.get("/api/local_memory")
def api_local_memory():
    """로컬 모델에 들어가는 짧은 기억. 직접 고칠 수 있게 보여 준다."""
    return {"text": store.read_local_memory(),
            "custom": store.has_local_memory(),
            "auto": store.auto_compact_memory(),
            "fullLen": len(store.read_memory())}


@app.post("/api/local_memory")
def api_local_memory_save(text: str = Form(default=""), reset: str = Form(default="")):
    if reset:
        try:
            store.LOCALMEM.unlink(missing_ok=True)
        except Exception:
            pass
        return {"ok": True, "text": store.read_local_memory(), "custom": False}
    store.write_local_memory(text)
    return {"ok": True, "text": store.read_local_memory(), "custom": True}


@app.get("/api/memory")
def api_memory():
    return {"memory": store.read_memory(), "persona": store.read_persona()}


@app.post("/api/memory")
def api_memory_save(memory: str = Form(...)):
    store.write_memory(memory)
    return JSONResponse({"ok": True})


@app.post("/api/persona")
def api_persona_save(persona: str = Form(...)):
    store.write_persona(persona)
    return JSONResponse({"ok": True})


PROACTIVE = AGENT / "proactive.json"


@app.get("/api/goals")
def api_goals():
    items = store.read_goals()
    pro = []
    if PROACTIVE.exists():
        try:
            pro = json.loads(PROACTIVE.read_text()).get("rules", [])
        except Exception:
            pro = []
    return {"items": items, "proactive": pro}


@app.get("/api/goals/one")
def api_goal_one(id: str):
    body = store.read_goal(id)
    title, state, active = id, "", True
    for ln in body.splitlines():
        low = ln.strip().lower()
        if low.startswith("title:"):
            title = ln.split(":", 1)[1].strip()
        elif low.startswith("state:"):
            state = ln.split(":", 1)[1].strip()
        elif low.startswith("active:"):
            active = ln.split(":", 1)[1].strip().lower() not in ("false", "0", "no")
    return {"id": id, "title": title, "state": state, "active": active}


@app.post("/api/goals")
def api_goal_add(title: str = Form(...), state: str = Form(default="")):
    gid = "g-" + time.strftime("%m%d%H%M%S")
    store.write_goal(gid, title, state, True)
    return JSONResponse({"ok": True, "id": gid})


@app.post("/api/goals/update")
def api_goal_update(id: str = Form(...), title: str = Form(default=""),
                    state: str = Form(default=""), active: str = Form(default="1")):
    store.write_goal(id, title or id, state, active not in ("0", "false"))
    return JSONResponse({"ok": True})


@app.post("/api/goals/note")
def api_goal_note(id: str = Form(...), text: str = Form(...)):
    ok = store.add_goal_note(id, text)
    return JSONResponse({"ok": ok})


@app.post("/api/goals/toggle")
def api_goal_toggle(id: str = Form(...)):
    if not store.read_goal(id):
        return JSONResponse({"ok": False, "reason": "없는 목표예요"},
                            status_code=404)
    d = api_goal_one(id)
    store.write_goal(id, d["title"], d["state"], not d["active"])
    return JSONResponse({"ok": True})


@app.post("/api/goals/delete")
def api_goal_delete(id: str = Form(...)):
    if not store.delete_goal(id):
        return JSONResponse({"ok": False, "reason": "없는 목표예요"},
                            status_code=404)
    return JSONResponse({"ok": True})


def _pro_load():
    if PROACTIVE.exists():
        try:
            return json.loads(PROACTIVE.read_text())
        except Exception:
            pass
    return {"rules": []}


@app.post("/api/proactive")
def api_proactive_add(type: str = Form(...), title: str = Form(default=""),
                      url: str = Form(default=""), every: str = Form(default="30"),
                      goal: str = Form(default=""), at: str = Form(default="08:00")):
    d = _pro_load()
    rid = ("w-" if type == "watch" else "d-") + time.strftime("%m%d%H%M%S")
    rule = {"id": rid, "type": type, "title": title or rid, "enabled": True,
            "last_run": None}
    if type == "watch":
        rule.update({"url": url, "every_minutes": int(every or 30),
                     "goal": goal or f"{url} 에서 바뀐 내용을 확인해서 알려줘",
                     "selector": "body", "last_hash": None})
    else:
        rule.update({"at": at or "08:00"})
    d.setdefault("rules", []).append(rule)
    PROACTIVE.write_text(json.dumps(d, ensure_ascii=False, indent=2))
    return JSONResponse({"ok": True, "id": rid})


@app.post("/api/proactive/delete")
def api_proactive_delete(id: str = Form(...)):
    d = _pro_load()
    before = len(d.get("rules", []))
    d["rules"] = [r for r in d.get("rules", []) if r.get("id") != id]
    PROACTIVE.write_text(json.dumps(d, ensure_ascii=False, indent=2))
    return JSONResponse({"ok": len(d["rules"]) < before})


@app.get("/api/schedules")
def api_schedules():
    items = []
    for f in sorted(SCHED.glob("*.json")):
        try:
            d = json.loads(f.read_text())
            d["id"] = d.get("id") or f.stem
            items.append(d)
        except Exception:
            pass
    return {"items": items}


def sched_summary(goal, limit=70):
    """예약 카드에 보일 짧은 요약. 주소·줄바꿈을 걷어내고 첫 문장만."""
    import re as _re
    t = _re.sub(r"\s+", " ", str(goal or "")).strip()
    if not t:
        return ""
    t = _re.sub(r"\(?https?://[^\s)]+\)?", "", t)
    t = _re.sub(r"\s{2,}", " ", t).strip()
    # 주소를 걷어낸 자리에 남은 조사로 시작하면 어색하다("에서 새 공고가…").
    t = _re.sub(r"^(?:에서|으로|로|에|은|는|이|가|를|을|의)\s*", "", t)
    t = t[:1].upper() + t[1:] if t else t
    m = _re.match(r"^(.+?[.。!?])\s", t)
    s = m.group(1) if m else t
    if len(s) > limit:
        s = s[:limit - 2].rstrip(" ,·") + "…"
    return s or str(goal or "")[:limit]


@app.post("/api/schedules")
def api_schedule_add(title: str = Form(default=""), goal: str = Form(...),
                     at: str = Form(default=""), once: str = Form(default=""),
                     days: str = Form(default=""), every: str = Form(default=""),
                     from_: str = Form(default="", alias="from"),
                     until: str = Form(default=""), model: str = Form(default="")):
    sid = "sch-" + time.strftime("%m%d%H%M%S")
    data = {"id": sid, "title": title or goal[:20], "goal": goal,
            "summary": sched_summary(goal),
            "model": (model or "").strip(), "enabled": True, "last_run": None}
    if once.strip():
        data["once"] = once.strip()
    elif every.strip().isdigit() and int(every) > 0:
        data["every"] = int(every)
        data["from"] = from_.strip() or at.strip() or "08:00"
        if until.strip():
            data["until"] = until.strip()
        dl = [int(x) for x in days.split(",") if x.strip().isdigit()]
        if dl and len(dl) < 7:
            data["days"] = sorted(dl)
    else:
        data["at"] = at.strip() or "08:00"
        dl = [int(x) for x in days.split(",") if x.strip().isdigit()]
        if dl and len(dl) < 7:
            data["days"] = sorted(dl)
    (SCHED / f"{sid}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2))
    return JSONResponse({"ok": True, "id": sid})


@app.post("/api/schedules/run")
def api_schedule_run(id: str = Form(...)):
    """예약을 기다리지 않고 지금 한 번 실행한다(설정은 그대로)."""
    f = SCHED / f"{id}.json"
    if not f.exists():
        return JSONResponse({"ok": False, "reason": "없는 예약이에요"}, status_code=404)
    d = json.loads(f.read_text())
    jid = f"{id}-now-{time.strftime('%H%M%S')}"
    # 큐가 잡기까지 몇 초 걸린다. 그동안 화면이 비어 보이지 않도록
    # 누른 즉시 내 말풍선과 '생각 중' 말풍선을 남긴다.
    _title = d.get("title", "")
    try:
        store.append_message(
            "user", "「%s」 예약을 지금 실행해 주세요." % (_title or d["goal"][:20]))
        store.ensure_progress_message(jid, "생각 중…", _title)
    except Exception:
        pass
    (QUEUE / f"{jid}.json").write_text(json.dumps({
        "id": jid, "goal": d["goal"], "model": d.get("model", DEFAULT_MODEL),
        "max_steps": int(d.get("max_steps", 22)), "created": time.time(),
        "scheduled": id, "title": d.get("title", ""),
        # 예약 탭에서 '지금 실행'을 누른 것은 사람이 시킨 일이다.
        # 자동 실행과 똑같이 다루면 내 말풍선이 없고 결과가 '안 읽음'으로만 남는다.
        "manual": True,
    }, ensure_ascii=False))
    return JSONResponse({"ok": True, "id": jid})


@app.post("/api/schedules/update")
def api_schedule_update(id: str = Form(...), title: str = Form(default=""),
                        goal: str = Form(default=""), at: str = Form(default=""),
                        once: str = Form(default=""), days: str = Form(default=""),
                        every: str = Form(default=""),
                        from_: str = Form(default="", alias="from"),
                        until: str = Form(default=""), model: str = Form(default=None)):
    f = SCHED / f"{id}.json"
    if not f.exists():
        return JSONResponse({"ok": False, "reason": "없는 예약이에요"}, status_code=404)
    d = json.loads(f.read_text())
    if title.strip():
        d["title"] = title.strip()
    goal_changed = False
    if goal.strip() and goal.strip() != d.get("goal"):
        d["goal"] = goal.strip()
        goal_changed = True
    # model 이 폼에서 왔으면(빈 문자열 포함) 그대로 반영한다. None 이면 손대지 않는다.
    if model is not None:
        d["model"] = model.strip()
    # 할 일을 바꿨으면 요약도 그 말에 맞춰 다시 만든다.
    # 안 그러면 카드에는 옛 지시문의 요약이 그대로 남는다.
    if goal_changed or not (d.get("summary") or "").strip():
        d["summary"] = sched_summary(d.get("goal"))
    d.pop("once", None)
    d.pop("days", None)
    if once.strip():
        d["once"] = once.strip()
        d.pop("at", None)
        for k in ("every", "from", "until"):
            d.pop(k, None)
    elif every.strip().isdigit() and int(every) > 0:
        # 반복 예약은 반복 설정을 그대로 유지한다(말없이 지우지 않는다).
        d["every"] = int(every)
        d["from"] = from_.strip() or at.strip() or d.get("from") or "08:00"
        if until.strip():
            d["until"] = until.strip()
        d.pop("at", None)
        dl = [int(x) for x in days.split(",") if x.strip().isdigit()]
        if dl and len(dl) < 7:
            d["days"] = sorted(dl)
        else:
            d.pop("days", None)
    else:
        for k in ("every", "from", "until"):
            d.pop(k, None)
        d["at"] = at.strip() or d.get("at") or "08:00"
        dl = [int(x) for x in days.split(",") if x.strip().isdigit()]
        if dl and len(dl) < 7:
            d["days"] = sorted(dl)
    f.write_text(json.dumps(d, ensure_ascii=False, indent=2))
    return JSONResponse({"ok": True})


@app.post("/api/schedules/toggle")
def api_schedule_toggle(id: str = Form(...)):
    f = SCHED / f"{id}.json"
    if f.exists():
        d = json.loads(f.read_text())
        d["enabled"] = not d.get("enabled", True)
        f.write_text(json.dumps(d, ensure_ascii=False, indent=2))
    return JSONResponse({"ok": True})


@app.post("/api/schedules/delete")
def api_schedule_delete(id: str = Form(...)):
    f = SCHED / f"{id}.json"
    if not f.exists():
        return JSONResponse({"ok": False, "reason": "없는 예약이에요"},
                            status_code=404)
    f.unlink()
    return JSONResponse({"ok": True})


@app.get("/api/skills")
def api_skills():
    items = []
    for f in sorted(SKILLS.glob("*.md")):
        body = f.read_text()
        title = ""
        for ln in body.splitlines():
            if ln.startswith("# "):
                title = ln[2:].strip()
                break
        items.append({"name": f.stem, "title": title or f.stem.replace("_", " "),
                      "body": body[:4000]})
    return {"items": items}


@app.post("/api/skills/delete")
def api_skill_delete(name: str = Form(...)):
    safe = "".join(ch for ch in name if ch.isalnum() or ch in "-_")
    f = SKILLS / f"{safe}.md"
    if f.exists():
        f.unlink()
    return JSONResponse({"ok": True})


@app.post("/api/skills")
def api_skill_save(name: str = Form(...), body: str = Form(...)):
    safe = "".join(ch for ch in name if ch.isalnum() or ch in "-_") or "skill"
    (SKILLS / f"{safe}.md").write_text(body)
    return JSONResponse({"ok": True, "name": safe})


@app.get("/api/token_stats")
def api_token_stats():
    """토큰 사용량 — 오늘/7일, API vs 로컬, 캐시 적중률(API 호출 기준), 추정 비용.

    cached 가 null 인 기록은 0 으로 센다(로컬 호출은 캐시 개념이 없다).
    적중률은 '프롬프트 토큰 중 캐시로 처리된 비율'을 API 호출만 모아 계산한다.
    """
    import telemetry
    log = telemetry.LOG
    now = time.time()
    day0 = time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1))
    week0 = now - 7 * 86400

    def empty():
        return {"calls": 0, "api_calls": 0, "local_calls": 0,
                "prompt": 0, "cached": 0, "out": 0, "cost_usd": 0.0,
                "api_prompt": 0, "api_cached": 0,
                # 모델별 내역. {모델명: {calls, prompt, cached, out, thoughts, cost_usd}}
                "by_model": {}}

    def bump_model(bucket, name, prompt, cached, out, thoughts, cost):
        m = bucket["by_model"].setdefault(name, {
            "calls": 0, "prompt": 0, "cached": 0, "out": 0,
            "thoughts": 0, "cost_usd": 0.0})
        m["calls"] += 1
        m["prompt"] += prompt
        m["cached"] += cached
        m["out"] += out
        m["thoughts"] += thoughts
        m["cost_usd"] += cost

    today, week = empty(), empty()
    try:
        with log.open("r", encoding="utf-8") as fh:
            for ln in fh:
                try:
                    d = json.loads(ln)
                except Exception:
                    continue
                ts = d.get("ts") or 0
                if ts < week0:
                    continue
                local = bool(d.get("is_local"))
                prompt = d.get("prompt") or 0
                cached = d.get("cached") or 0
                out = d.get("out") or 0
                thoughts = d.get("thoughts") or 0
                cost = d.get("cost_usd") or 0.0
                name = d.get("model") or ("로컬" if local else "?")
                for bucket, ok in ((today, ts >= day0), (week, True)):
                    if not ok:
                        continue
                    bucket["calls"] += 1
                    bucket["prompt"] += prompt
                    bucket["cached"] += cached
                    bucket["out"] += out
                    bucket["cost_usd"] += cost
                    bump_model(bucket, name, prompt, cached, out, thoughts, cost)
                    if local:
                        bucket["local_calls"] += 1
                    else:
                        bucket["api_calls"] += 1
                        bucket["api_prompt"] += prompt
                        bucket["api_cached"] += cached
    except FileNotFoundError:
        pass

    def finish(b):
        ap = b.pop("api_prompt")
        ac = b.pop("api_cached")
        b["cache_hit_rate"] = round(ac / ap, 4) if ap else None
        b["cost_usd"] = round(b["cost_usd"], 5)
        # 모델별: 비용 큰 순으로. 각 모델의 단가(1M당)도 함께 준다.
        rows = []
        for name, m in (b.pop("by_model", {}) or {}).items():
            pr = telemetry.PRICE.get(name)
            if pr is None:
                for k in sorted(telemetry.PRICE, key=len, reverse=True):
                    if name.startswith(k):
                        pr = telemetry.PRICE[k]
                        break
            rows.append({
                "model": name,
                "calls": m["calls"],
                "prompt": m["prompt"],
                "cached": m["cached"],
                "out": m["out"],
                "thoughts": m["thoughts"],
                "cost_usd": round(m["cost_usd"], 6),
                "in_price": (pr or {}).get("in"),
                "out_price": (pr or {}).get("out"),
            })
        rows.sort(key=lambda r: (-r["cost_usd"], -r["calls"]))
        b["models"] = rows
        return b

    return JSONResponse({"today": finish(today), "week": finish(week),
                         "ts": now})


@app.get("/api/audit")
def api_audit(day: str = "", n: int = 100):
    """도구 호출 감사 로그 — 오늘(또는 지정한 날) 도구별 허용/차단 내역."""
    import audit as _audit
    import re as _re
    if day and not _re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        return JSONResponse({"error": "day 형식은 YYYY-MM-DD"}, status_code=400)
    n = max(1, min(int(n or 100), 500))
    rows = _audit.tail(n, day or None)
    c = _audit.counts(day or None)
    by_tool = {}
    for r in rows:
        k = r.get("tool") or "?"
        b = by_tool.setdefault(k, {"allow": 0, "deny": 0})
        if r.get("decision") in b:
            b[r.get("decision")] += 1
    days = sorted([p.stem.replace("tools-", "") for p in _audit.AUDIT.glob("tools-*.jsonl")], reverse=True)[:14]
    return JSONResponse({"day": day or time.strftime("%Y-%m-%d"), "counts": c,
                         "kinds": _audit.kind_counts(day or None) if hasattr(_audit, "kind_counts") else {},
                         "by_tool": by_tool, "rows": rows, "days": days,
                         "ts": time.time()})


@app.get("/api/activity")
def api_activity(day: str = "", n: int = 100):
    """작업 활동 기록 — 최근 작업이 어떻게 끝났는지(완료·실패·취소·대기)."""
    import activity as _act
    import re as _re
    if day and not _re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        return JSONResponse({"error": "day 형식은 YYYY-MM-DD"}, status_code=400)
    n = max(1, min(int(n or 100), 500))
    rows = _act.tail(n, day or None)
    c = _act.counts(day or None)
    days = sorted([p.stem.replace("activity-", "") for p in _act.ACT.glob("activity-*.jsonl")], reverse=True)[:14]
    return JSONResponse({"day": day or time.strftime("%Y-%m-%d"), "counts": c,
                         "rows": list(reversed(rows)), "days": days, "ts": time.time()})


@app.get("/api/route")
def api_route(q: str = ""):
    """이 말이 auto 모드에서 로컬/API 어디로 가는지 미리 보여 준다."""
    try:
        import router as _router
        mode, reason = _router.decide(q, engine=read_engine())
        return JSONResponse({"ok": True, "mode": mode, "reason": reason,
                             "engine": read_engine()})
    except Exception as e:
        return JSONResponse({"ok": False, "reason": str(e)[:120]}, status_code=500)


@app.get("/api/services")
def api_services():
    """연결된 서비스 — 지금 실제로 통하는지 확인한 결과."""
    try:
        return JSONResponse(services.list_services())
    except Exception as e:
        return JSONResponse({"services": [], "ok_count": 0, "total": 0,
                             "reason": str(e)[:120]}, status_code=500)


def read_engine():
    """지금 어느 엔진으로 도는지. 없으면 API(제미나이)가 기본이다."""
    try:
        d = json.loads(ENGINE.read_text())
    except Exception:
        d = {}
    mode = d.get("mode") or "auto"
    if mode not in ("api", "local", "auto"):
        mode = "auto"
    return {"mode": mode, "model": d.get("model") or "",
            "apiModel": d.get("apiModel") or DEFAULT_MODEL}


def save_engine(mode, model, api_model=None):
    ENGINE.parent.mkdir(parents=True, exist_ok=True)
    # 기존 파일을 통째로 읽어 나머지 키(tiers 등)를 보존한다.
    # 예전엔 mode/model/apiModel 만 새로 써서, 두뇌를 바꾸면 계층별 모델
    # 설정이 조용히 사라졌다(발견).
    try:
        cur = json.loads(ENGINE.read_text())
        if not isinstance(cur, dict):
            cur = {}
    except Exception:
        cur = {}
    cur["mode"] = mode
    cur["model"] = model
    if api_model is not None:
        cur["apiModel"] = api_model
    cur.setdefault("apiModel", DEFAULT_MODEL)
    ENGINE.write_text(json.dumps(cur, ensure_ascii=False))


def _save_api_model(name):
    cur = read_engine()
    save_engine(cur["mode"], cur["model"], api_model=name)


# 제미나이 API 로 실제 쓸 수 있는 글자 모델을 받아 온다.
# 그림·음성·검색 전용 모델은 맥클 일에 못 쓰므로 뺀다.
_API_SKIP = ("image", "tts", "lyria", "transcribe", "robotics",
             "computer-use", "deep-research", "nano-banana")
# 실호출 확인: 아래 모델들은 generateContent 로 못 쓴다.
#   antigravity-* , gemini-omni-1.1-flash → 400 "only supports Interactions API"
#   gemini-4-argon , gemini-2.5-flash-lite → 404 "no longer available to new users"
# 목록에 남겨 두면 사용자가 고르고 나서 실패한다. 다만 지금 쓰는 모델이면 남긴다.
_API_BROKEN = (
    "antigravity-preview-05-2026", "antigravity-preview-09-2026",
    "antigravity-preview-latest", "gemini-omni-1.1-flash",
    "gemini-4-argon", "gemini-2.5-flash-lite",
)
_API_CACHE = {"ts": 0, "models": []}


def api_models():
    """키로 조회한 제미나이 모델 목록. 10분 캐시."""
    import re as _re
    import time as _time
    if _API_CACHE["models"] and _time.time() - _API_CACHE["ts"] < 600:
        return _API_CACHE["models"]
    if not has_key():
        return []
    try:
        import httpx
        key = (SECRETS / "gemini.key").read_text().strip()
        r = httpx.get("https://generativelanguage.googleapis.com/v1beta/models",
                      params={"key": key, "pageSize": 200}, timeout=12)
        r.raise_for_status()
        out = []
        for m in (r.json().get("models") or []):
            name = (m.get("name") or "").replace("models/", "")
            if "generateContent" not in (m.get("supportedGenerationMethods") or []):
                continue
            if any(k in name for k in _API_SKIP):
                continue
            if name in _API_BROKEN:
                continue
            out.append({"name": name,
                        "label": m.get("displayName") or name,
                        "ctx": m.get("inputTokenLimit") or 0})
        # 지금 설정된 모델이 목록에서 빠지면 사용자가 '내 모델이 사라졌다'고 본다.
        # 쓰고 있는 것만은 예외로 되살린다.
        try:
            _eng = read_engine()
            _cur = {_eng.get("apiModel") or "", (_eng.get("tiers") or {}).get("main") or ""}
            for _c in [c for c in _cur if c]:
                if _c in _API_BROKEN and not any(m["name"] == _c for m in out):
                    out.append({"name": _c, "label": _c + " (사용 중)", "ctx": 0})
        except Exception:
            pass
        # 이름이 길수록 새 모델인 경우가 많다. 최신을 위에 두고 2.5 같은 구형은 뒤로.
        out.sort(key=lambda x: (x["name"].startswith("gemini-2"), x["name"]))
        _API_CACHE.update({"ts": _time.time(), "models": out})
        return out
    except Exception:
        return _API_CACHE["models"]


def local_models():
    """이 맥에 실제로 받아 둔 ollama 모델. 없으면 빈 목록."""
    try:
        import httpx
        r = httpx.get(f"{OLLAMA}/api/tags", timeout=6)
        r.raise_for_status()
        out = []
        for m in (r.json().get("models") or []):
            det = m.get("details") or {}
            caps = m.get("capabilities") or []
            out.append({
                "name": m.get("name"),
                "params": det.get("parameter_size") or "",
                "sizeGb": round((m.get("size") or 0) / 1e9, 1),
                # 도구(함수 호출)를 쓸 수 있어야 맥클 일을 맡길 수 있다
                "tools": ("tools" in caps) if caps else True,
            })
        out.sort(key=lambda x: (not x["tools"], x["name"] or ""))
        return out
    except Exception:
        return []


@app.get("/api/engine")
def api_engine():
    eng = read_engine()
    models = local_models()
    apis = api_models()
    # 저장된 모델이 지워졌으면 첫 번째 쓸 만한 것으로 보여 준다
    if eng["mode"] == "local" and models:
        if not any(m["name"] == eng["model"] for m in models):
            eng["model"] = models[0]["name"]
    if eng["mode"] == "api" and apis:
        if not eng["apiModel"]:
            eng["apiModel"] = DEFAULT_MODEL
    # 5계층: 지금 값과 기본값을 함께 준다. 화면은 이걸로 고르는 칸을 그린다.
    tiers_now = dict(eng.get("tiers") or {})
    tiers = {}
    for _t in ("local", "nano", "lite", "main", "pro"):
        cur = tiers_now.get(_t) or ""
        if not cur:
            try:
                cur = {"local": config.model_local, "nano": config.model_nano,
                       "lite": config.model_lite, "main": config.model_main,
                       "pro": config.model_pro}[_t]()
            except Exception:
                cur = ""
        tiers[_t] = {"now": cur, "set": tiers_now.get(_t) or "",
                     "default": config.TIER_DEFAULTS.get(_t, "")}
    # 모델별 단가(1M 토큰당) — 드롭다운 옆에 띄운다.
    import telemetry as _tel
    prices = {}
    for name, pr in _tel.PRICE.items():
        prices[name] = {"in": pr.get("in"), "out": pr.get("out")}
    return {"engine": eng, "local": models, "api": apis,
            "ollamaOk": bool(models), "tiers": tiers, "prices": prices,
            "tierOrder": ["local", "nano", "lite", "main", "pro"]}


@app.post("/api/engine/tiers")
def api_engine_tiers(local: str = Form(default=""), nano: str = Form(default=""),
                     lite: str = Form(default=""), main: str = Form(default=""),
                     pro: str = Form(default="")):
    """계층별 모델을 저장한다. 빈 값은 '기본값 따름'이다."""
    eng = read_engine()
    tiers = dict(eng.get("tiers") or {})
    for k, v in (("local", local), ("nano", nano), ("lite", lite),
                 ("main", main), ("pro", pro)):
        v = (v or "").strip()
        if v:
            tiers[k] = v
        else:
            tiers.pop(k, None)
    eng["tiers"] = tiers
    try:
        (STATE / "engine.json").write_text(json.dumps(eng, ensure_ascii=False, indent=1))
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)[:120]}, status_code=500)
    return {"ok": True, "tiers": tiers}


@app.post("/api/engine")
def api_engine_set(mode: str = Form(...), model: str = Form(default=""),
                   apiModel: str = Form(default="")):
    """고른 엔진을 저장한다. 화면에서 '적용'을 눌렀을 때만 불린다."""
    if mode not in ("api", "local", "auto"):
        return JSONResponse({"ok": False, "error": "mode"}, status_code=400)

    cur = read_engine()
    pick_api = apiModel or cur.get("apiModel") or DEFAULT_MODEL
    if pick_api:
        names = [m["name"] for m in api_models()]
        if names and pick_api not in names:
            return JSONResponse({"ok": False, "error": "없는 API 모델이에요."},
                                status_code=400)

    pick_local = model or cur.get("model") or ""
    if mode == "local":
        names = [m["name"] for m in local_models()]
        if not names:
            return JSONResponse({"ok": False,
                                 "error": "이 맥에 설치된 로컬 모델이 없어요."},
                                status_code=400)
        if pick_local and pick_local not in names:
            return JSONResponse({"ok": False, "error": "없는 모델이에요."},
                                status_code=400)
        if not pick_local:
            pick_local = names[0]

    save_engine(mode, pick_local, api_model=pick_api)
    if mode == "local":
        # 첫 작업이 모델 올리는 시간에 걸려 죽지 않게 미리 메모리에 올려 둔다
        threading.Thread(target=warm_model, args=(pick_local,), daemon=True).start()
    return {"ok": True, "engine": read_engine()}


def warm_model(model):
    """모델을 미리 올려 둔다. 실패해도 조용히 넘어간다(다음 호출이 다시 시도)."""
    try:
        import httpx
        with httpx.Client(timeout=httpx.Timeout(900.0, connect=10.0)) as c:
            c.post(f"{OLLAMA}/api/generate",
                   json={"model": model, "prompt": "", "keep_alive": "15m"})
    except Exception:
        pass


_UPDATE_CACHE = {"at": 0.0, "val": None}


def _deploying_now():
    """지금 배포가 도는 중인가. 락 파일과 status.json 의 phase 로 본다.

    캐시하지 않는다 — 배포는 1~3분이면 끝나는데, 캐시에 굳으면
    끝난 뒤에도 '업데이트 중'으로 남아 사용자를 헷갈리게 한다.
    """
    try:
        if (AGENT / "deploy" / "deploy.lock").exists():
            return True
        st = json.loads((AGENT / "deploy" / "status.json").read_text())
        return str(st.get("phase") or "") not in ("done", "failed", "")
    except Exception:
        return False


def _update_state(force=False):
    """지금 설치된 커밋과 GitHub 최신 커밋을 비교한다.

    파일·네트워크만 본다. 아무것도 바꾸지 않는다. 10분 캐시.
    """
    import json as _json
    import subprocess
    import time as _t
    now = _t.time()
    # 설치 커밋 파일이 바뀌면(업데이트가 다른 프로세스에서 끝났을 때) 캐시를 버린다.
    stampf = AGENT / "state" / "installed_commit"
    try:
        stamp_m = stampf.stat().st_mtime
    except Exception:
        stamp_m = 0.0
    if (not force and _UPDATE_CACHE["val"] and now - _UPDATE_CACHE["at"] < 600
            and _UPDATE_CACHE.get("stamp") == stamp_m):
        # 배포 진행 여부는 10분 캐시에 담으면 안 된다. 배포는 1~3분이면
        # 끝나는데, 캐시에 굳으면 끝난 뒤에도 '업데이트 중'으로 남는다.
        v = dict(_UPDATE_CACHE["val"])
        v["deploying"] = _deploying_now()
        v["can_update"] = bool(v.get("state") == "behind" and not v["deploying"])
        return v
    script = ROOT / "scripts" / "update_check.sh"
    val = {"ok": False, "state": "unknown", "installed": "", "latest": "",
           "message": "", "at": ""}
    if script.exists():
        try:
            p = subprocess.run(["/bin/bash", str(script), "--json"],
                               capture_output=True, text=True, timeout=20)
            d = _json.loads((p.stdout or "{}").strip() or "{}")
            if isinstance(d, dict):
                val.update(d)
        except Exception as e:
            val["reason"] = "%s: %s" % (type(e).__name__, str(e)[:80])
    # 설치본이 언제 만들어졌는지 — 활성 슬롯의 version.json 에 적혀 있다.
    #   "지금 X · 최신 Y" 만 보이면 둘 중 뭐가 언제 것인지 알 수 없다는 요청
    # 으로 날짜를 함께 내려보낸다.
    # 설치본이 언제 올라온 커밋인지는 update_check.sh 가 GitHub 에서 가져온다
    # (installed_at). version.json 의 at 은 '이 맥에 들어온 시각'이라 뜻이
    # 달라서, 같은 커밋인데 두 날짜가 어긋나 보였다(지적).
    # 스크립트가 못 채웠을 때만 version.json 의 커밋으로 보완한다.
    if not val.get("installed_at"):
        val["installed_at"] = ""
    try:
        vp = ROOT / "current" / "app" / "version.json"
        vd = _json.loads(vp.read_text())
        if not val.get("installed"):
            val["installed"] = str(vd.get("commit") or "")
        val["deployed_at"] = str(vd.get("at") or "")
    except Exception:
        val["deployed_at"] = ""
    # 배포가 도는 중인지 — 그 사이엔 '설치본'이 아직 옛 커밋이라
    # '업데이트 있음'이 정상적으로 보인다. 사용자는 자기가 최신인데 왜?
    # 라고 느끼므로(지적), 카드가 '지금 업데이트 중'이라고
    # 말할 수 있게 상태를 함께 내려보낸다.
    val["deploying"] = _deploying_now()
    val["can_update"] = (script.exists() and val.get("state") == "behind"
                         and not val["deploying"])
    _UPDATE_CACHE.update({"at": now, "val": val, "stamp": stamp_m})
    return val


@app.post("/api/update/check")
def api_update_check():
    """'다시 확인' — 캐시를 버리고 GitHub 를 새로 본다."""
    return _update_state(force=True)


_UPDATE_JOB = {"pid": None, "at": 0.0}


@app.post("/api/update/apply")
def api_update_apply():
    """원클릭 업데이트.

    배포가 슬롯을 바꾸면 이 웹 서버가 재시작되므로, 요청 안에서 기다리면
    응답이 끊긴다(실제). 그래서 **서버와 분리된 프로세스**로
    띄우고 곧바로 돌려준다. 진행 상태는 /api/update/check 로 따라간다.
    """
    script = ROOT / "scripts" / "update_apply.sh"
    if not script.exists():
        return JSONResponse({"ok": False, "reason": "업데이트 스크립트가 없어요"})
    st = _update_state(force=True)
    if st.get("state") == "current":
        return JSONResponse({"ok": True, "state": "current",
                             "reason": "이미 최신이에요"})
    logf = AGENT / "logs" / "update.log"
    logf.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(logf, "a") as fh:
            # setsid 로 새 세션에 띄운다 — 웹 서버가 재시작돼도 계속 돈다.
            proc = subprocess.Popen(
                ["/bin/bash", "-lc",
                 f"exec /bin/bash {str(script)} >> {str(logf)} 2>&1"],
                stdout=fh, stderr=fh, stdin=subprocess.DEVNULL,
                start_new_session=True, close_fds=True)
        _UPDATE_JOB.update({"pid": proc.pid, "at": time.time()})
        return JSONResponse({"ok": True, "started": True, "pid": proc.pid,
                             "reason": "업데이트를 시작했어요"})
    except Exception as e:
        return JSONResponse({"ok": False,
                             "reason": "%s: %s" % (type(e).__name__, str(e)[:100])})


@app.get("/api/update/progress")
def api_update_progress():
    """업데이트가 도는 중인지, 어디까지 갔는지 짧게 알려 준다."""
    logf = AGENT / "logs" / "update.log"
    tail = ""
    try:
        lines = logf.read_text(errors="ignore").splitlines()[-8:]
        tail = "\n".join(lines)
    except Exception:
        pass
    pid = _UPDATE_JOB.get("pid")
    running = False
    if pid:
        try:
            os.kill(pid, 0)
            running = True
        except Exception:
            running = False
    return JSONResponse({"running": running, "tail": tail,
                         "state": _update_state(force=True)})


# 키체인 조회는 0.16초씩 걸린다. 설정 탭을 열 때마다 그러면 체감이 느리다.
# 로그인 목록은 자주 바뀌지 않으므로 60초 캐시한다(저장·삭제 때 비운다).
_LOGINS_CACHE = {"at": 0.0, "val": None}


def _logins_cached():
    import time as _t
    now = _t.time()
    if _LOGINS_CACHE["val"] is not None and now - _LOGINS_CACHE["at"] < 60:
        return _LOGINS_CACHE["val"]
    val = []
    try:
        for it in secure_store.list_services():
            if it.get("service"):
                val.append({"service": it["service"], "account": it.get("account", "")})
    except Exception:
        val = []
    _LOGINS_CACHE.update({"at": now, "val": val})
    return val


def _msg_count():
    """메시지 수만 센다. read_messages(99999)는 전체를 파싱해 느려진다."""
    try:
        f = store.MSG
        n = 0
        with open(f, "rb") as fh:
            for ln in fh:
                if ln.strip():
                    n += 1
        return n
    except Exception:
        return 0


@app.get("/api/settings")
def api_settings():
    logins = _logins_cached()
    try:
        import notify as _nf
        _lt = bool(_nf.line_token())
        _lu = bool(_nf.line_user_id())
    except Exception:
        _lt = _lu = False
    try:
        import notify as _nf2
        _tt = bool(_nf2.tg_token())
        _tc = bool(_nf2.tg_chat_id())
    except Exception:
        _tt = _tc = False
    return {"keyOk": has_key(), "msgCount": _msg_count(),
            "logins": logins,
            "line": {"token": _lt, "user": _lu, "ready": _lt and _lu},
            "telegram": {"token": _tt, "chat": _tc, "ready": _tt and _tc},
            "update": _update_state()}


@app.post("/api/cred")
def api_cred(service: str = Form(...), username: str = Form(default=""),
             password: str = Form(...)):
    svc = "".join(c for c in service.strip().lower() if c.isalnum() or c in "-_.")
    ok = secure_store.save(svc, username.strip(), password)
    _LOGINS_CACHE.update({"at": 0.0, "val": None})
    mail_info = None
    try:
        import mailclient
        if ok and svc in mailclient.PROVIDERS and "@" in (username or ""):
            mail_info = mailclient.add_account(svc, username.strip(), password)
    except Exception as e:
        mail_info = {"error": "%s: %s" % (type(e).__name__, str(e)[:120])}
    del password
    # 대기 중인 요청 파일 정리 + 그 서비스 작업 재개
    for f in HANDOFF.glob(f"cred-{svc}.json"):
        try:
            f.unlink()
        except Exception:
            pass
    resumed = resume_waiting(("cred",), service=svc)
    # 다른 메일 서비스 카드를 자동으로 띄우지 않는다.
    # 예전엔 지메일을 넣자마자 네이버 카드가 같은 모양으로 떠서
    # "방금 넣었는데 또 입력하라고 한다"로 보였다(신고).
    # 이제는 이름만 알려 주고, 원하면 사용자가 시킨다.
    next_cred = None
    suggest = None
    try:
        import mailclient
        if ok and mail_info and not mail_info.get("error"):
            have = {a["service"] for a in mailclient.accounts()}
            for nxt in ("naver", "gmail"):
                if nxt != svc and nxt not in have:
                    suggest = nxt
                    break
    except Exception:
        pass
    return JSONResponse({"ok": bool(ok), "resumed": resumed, "mail": mail_info,
                         "next_cred": next_cred, "suggest": suggest})


@app.post("/api/cred/skip")
def api_cred_skip(service: str = Form(...)):
    """로그인 요청을 나중으로 미룬다(카드만 닫고 대기 작업은 정리)."""
    svc = "".join(c for c in service.strip().lower() if c.isalnum() or c in "-_.")
    for f in HANDOFF.glob(f"cred-{svc}.json"):
        try:
            f.unlink()
        except Exception:
            pass
    for f in WAITING.glob("*.json"):
        try:
            d = json.loads(f.read_text())
            if d.get("kind") == "need_login" and (d.get("service") or "") == svc:
                # 미룬 작업이 "생각 중…"으로 남아 계속 도는 것처럼 보이면 안 된다
                store.update_message(
                    f.stem, "로그인을 넣지 않아 여기서 멈췄어요. 다시 시키면 이어서 할게요.")
                f.unlink()
        except Exception:
            pass
    return JSONResponse({"ok": True})


@app.post("/api/cred/delete")
def api_cred_delete(service: str = Form(...), account: str = Form(default="")):
    okd = secure_store.delete(service, account or None)
    _LOGINS_CACHE.update({"at": 0.0, "val": None})
    return JSONResponse({"ok": okd})


@app.post("/api/upload")
async def api_upload(files: list[UploadFile] = File(default=[])):
    """웹 콘솔에서 사진·PDF·문서를 올린다. 저장한 경로만 돌려준다."""
    if not files:
        return JSONResponse({"paths": [], "error": "파일이 없습니다"}, status_code=400)
    bid, bdir = inbox.new_batch()
    saved = []
    for f in files:
        try:
            data = await f.read()
        except Exception:
            continue
        if not data:
            continue
        if len(data) > 25 * 1024 * 1024:
            continue
        p = inbox.save_bytes(bdir, f.filename or "file", data)
        saved.append(str(p))
    if not saved:
        try:
            bdir.rmdir()
        except Exception:
            pass
        return JSONResponse({"paths": [], "error": "저장된 파일이 없습니다"}, status_code=400)
    return JSONResponse({"paths": saved, "batch": bid})


@app.get("/api/library")
def api_library():
    """만든 파일 목록. 최근 것부터."""
    rows = []
    libdir = AGENT / "library"
    libdir.mkdir(parents=True, exist_ok=True)
    try:
        for f in libdir.iterdir():
            if not f.is_file() or f.name.startswith("."):
                continue
            st = f.stat()
            rows.append({"name": f.name, "size": st.st_size,
                         "ts": st.st_mtime,
                         "ext": f.suffix.lower().lstrip(".")})
    except Exception:
        pass
    rows.sort(key=lambda r: -r["ts"])
    return JSONResponse({"items": rows[:200]})


@app.post("/api/library/delete")
def api_library_delete(name: str = Form(...)):
    """보관함에서 파일 하나를 지운다(휴지통으로 옮긴다 — 되돌릴 수 있게)."""
    import shutil as _sh
    cand = (AGENT / "library" / name).resolve()
    try:
        cand.relative_to((AGENT / "library").resolve())
    except Exception:
        return JSONResponse({"ok": False, "reason": "잘못된 이름"}, status_code=400)
    if not cand.is_file():
        return JSONResponse({"ok": False, "reason": "없는 파일"}, status_code=404)
    trash = AGENT / "trash" / time.strftime("%Y%m%d-%H%M%S")
    try:
        trash.mkdir(parents=True, exist_ok=True)
        _sh.move(str(cand), str(trash / cand.name))
        return JSONResponse({"ok": True, "moved": str(trash / cand.name)})
    except Exception as e:
        return JSONResponse({"ok": False, "reason": str(e)[:120]}, status_code=500)


def _xlsx_preview_html(p, name):
    """엑셀 파일을 브라우저에서 표로 보여 준다(다운로드가 아니라 화면으로)."""
    from html import escape as _esc
    parts = []
    try:
        import openpyxl
        wb = openpyxl.load_workbook(str(p), data_only=True, read_only=True)
        for ws in wb.worksheets[:6]:
            rows = []
            for r in ws.iter_rows(values_only=True):
                rows.append(list(r))
                if len(rows) >= 300:
                    break
            while rows and all(c is None or str(c).strip() == "" for c in rows[-1]):
                rows.pop()
            if not rows:
                continue
            ncol = max(len(r) for r in rows)

            def cell(c):
                if c is None:
                    return ""
                if isinstance(c, float) and c == int(c):
                    return str(int(c))
                return _esc(str(c))

            head = rows[0]
            body = rows[1:]
            h = ['<h2>%s</h2>' % _esc(str(ws.title or "시트"))]
            h.append('<div class="xwrap"><table class="xtab">')
            h.append('<thead><tr>' + "".join(
                '<th>%s</th>' % cell(head[i] if i < len(head) else None)
                for i in range(ncol)) + '</tr></thead>')
            h.append('<tbody>')
            for r in body:
                h.append('<tr>' + "".join(
                    '<td>%s</td>' % cell(r[i] if i < len(r) else None)
                    for i in range(ncol)) + '</tr>')
            h.append('</tbody></table></div>')
            parts.append("".join(h))
        try:
            wb.close()
        except Exception:
            pass
    except Exception as e:
        parts.append('<p class="xerr">표를 읽지 못했어요: %s</p>' % _esc(str(e)[:200]))
    body_html = "".join(parts) or "<p>비어 있는 파일이에요.</p>"
    from urllib.parse import quote as _q
    dl = "/out/" + _q(name) + "?raw=1"
    return (
        "<!doctype html><html lang=ko><head><meta charset=utf-8>"
        "<meta name=viewport content='width=device-width,initial-scale=1'>"
        "<title>" + _esc(name) + "</title><style>"
        "body{margin:0;padding:16px;font-family:-apple-system,BlinkMacSystemFont,'Apple SD Gothic Neo',sans-serif;"
        "background:#fff;color:#1c1c1e}"
        ".xh{display:flex;align-items:center;gap:10px;margin:0 0 14px}"
        ".xh h1{font-size:17px;margin:0;flex:1 1 auto;word-break:break-all}"
        ".xh a{flex:0 0 auto;font-size:13px;text-decoration:none;border:1px solid #d0d0d5;"
        "border-radius:8px;padding:6px 10px;color:#1c1c1e}"
        "h2{font-size:14px;margin:16px 0 8px;color:#555}"
        ".xwrap{overflow-x:auto;-webkit-overflow-scrolling:touch;border:1px solid #e2e2e6;border-radius:10px}"
        ".xtab{border-collapse:collapse;font-size:13.5px;min-width:100%}"
        ".xtab th,.xtab td{border-bottom:1px solid #ececf0;border-right:1px solid #ececf0;"
        "padding:7px 10px;text-align:left;white-space:nowrap}"
        ".xtab th{background:#f5f5f7;font-weight:700}"
        ".xtab tr:last-child td{border-bottom:0}"
        ".xerr{color:#b3261e}"
        "@media(prefers-color-scheme:dark){body{background:#111;color:#eee}"
        ".xh a{color:#eee;border-color:#444}.xwrap{border-color:#333}"
        ".xtab th{background:#1c1c1e}.xtab th,.xtab td{border-color:#2c2c2e}}"
        "</style></head><body>"
        "<div class=xh><h1>" + _esc(name) + "</h1>"
        "<a href=\"" + dl + "\" download>내려받기</a></div>"
        + body_html + "</body></html>"
    )


@app.get("/out/{name}")
def out_file(name: str, request: Request):
    """만든 문서를 내려받는다. /out 폴더 안의 파일만, 상위 경로로 못 나간다."""
    from urllib.parse import quote
    found = None
    for base in (AGENT / "library", OUT):
        cand = (base / name).resolve()
        try:
            cand.relative_to(base.resolve())
        except Exception:
            continue
        if cand.is_file():
            found = cand
            break
    if not found:
        return JSONResponse({"error": "파일이 없어요"}, status_code=404)
    p = found
    # 엑셀은 브라우저로 열면 표로 보여 준다(신고 "보관함에서 열어도 안 보임").
    # ?raw=1 이면 파일 그대로 내려받는다.
    _accept = request.headers.get("accept", "")
    if (p.suffix.lower() in (".xlsx", ".xlsm") and "text/html" in _accept
            and request.query_params.get("raw") != "1"):
        return HTMLResponse(_xlsx_preview_html(p, p.name))
    media = {".pdf": "application/pdf",
             ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
             ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
             ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
             ".md": "text/markdown; charset=utf-8",
             ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
             ".ics": "text/calendar; charset=utf-8",
             }.get(p.suffix.lower(), "application/octet-stream")
    return FileResponse(str(p), media_type=media, filename=p.name)


@app.get("/api/focus/{name}")
def api_focus(name: str):
    """사람이 읽어야 하는 부분(QR·캡차)을 잘라 낸 그림을 그대로 보여 준다."""
    cand = (OUT / name).resolve()
    try:
        cand.relative_to(OUT.resolve())
    except Exception:
        return JSONResponse({"error": "잘못된 경로"}, status_code=400)
    if not cand.is_file():
        return JSONResponse({"error": "없음"}, status_code=404)
    return FileResponse(str(cand), media_type="image/png",
                        headers={"Cache-Control": "no-store"})


@app.get("/api/threads")
def api_threads():
    try:
        return JSONResponse({"ok": True, "threads": store.read_threads()})
    except Exception as e:
        return JSONResponse({"ok": False, "threads": [], "reason": str(e)[:120]})


@app.post("/api/threads/new")
def api_thread_new(title: str = Form(default="")):
    t = store.new_thread(title or "새 대화")
    return JSONResponse({"ok": True, "thread": t, "threads": store.read_threads()})


@app.post("/api/threads/rename")
def api_thread_rename(slug: str = Form(...), title: str = Form(...)):
    ok = store.rename_thread(slug, title)
    return JSONResponse({"ok": ok, "threads": store.read_threads()})


@app.post("/api/threads/delete")
def api_thread_delete(slug: str = Form(...)):
    known = {r.get("slug") for r in store.read_threads_raw()}
    if slug not in known:
        return JSONResponse({"ok": False, "reason": "없는 대화예요",
                             "threads": store.read_threads()}, status_code=404)
    ok = store.delete_thread(slug)
    return JSONResponse({"ok": ok, "threads": store.read_threads()})


@app.get("/api/apps")
def api_apps():
    """내가 만든 미니앱 목록."""
    try:
        return JSONResponse({"ok": True, "apps": miniapps.list_apps()})
    except Exception as e:
        return JSONResponse({"ok": False, "apps": [], "reason": str(e)[:120]},
                            status_code=500)


@app.post("/api/apps")
def api_apps_create(req: str = Form(...), title: str = Form(default="")):
    """말로 시키면 미니앱을 만들어 저장한다."""
    try:
        r = miniapps.generate(req)
    except Exception as e:
        return JSONResponse({"ok": False, "reason": str(e)[:160]}, status_code=500)
    if not r.get("ok"):
        return JSONResponse(r, status_code=400)
    return JSONResponse(r)


@app.post("/api/apps/delete")
def api_apps_delete(slug: str = Form(...)):
    ok = miniapps.delete_app(slug)
    return JSONResponse({"ok": ok, "apps": miniapps.list_apps()})


@app.get("/app/{slug}", response_class=HTMLResponse)
def mini_app(slug: str):
    meta = miniapps.get_app(slug)
    if not meta:
        return HTMLResponse("<h1>앱을 찾지 못했어요</h1>", status_code=404)
    return HTMLResponse(miniapps.app_html(slug))


@app.get("/api/apps/{slug}/data")
def api_app_data(slug: str):
    if not miniapps.get_app(slug):
        return JSONResponse({"error": "없는 앱"}, status_code=404)
    return JSONResponse({"data": miniapps.get_data(slug)})


@app.post("/api/apps/{slug}/data")
async def api_app_save(slug: str, request: Request):
    if not miniapps.get_app(slug):
        return JSONResponse({"error": "없는 앱"}, status_code=404)
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "잘못된 요청"}, status_code=400)
    data = body.get("data") if isinstance(body, dict) else None
    if data is None:
        return JSONResponse({"error": "저장할 내용이 없어요"}, status_code=400)
    # 너무 큰 기록은 막는다(폰에서 열어야 하니까)
    if len(json.dumps(data, ensure_ascii=False)) > 2_000_000:
        return JSONResponse({"error": "기록이 너무 커요"}, status_code=413)
    return JSONResponse({"ok": miniapps.set_data(slug, data)})


@app.get("/api/ideas")
def api_ideas(refresh: int = 0):
    """오늘 맡겨 볼 일 — 준비된 제안 목록.

    새로 만들기(refresh=1)도 여기서 기다리지 않는다. 제미나이 응답이 늦으면
    화면이 몇 분씩 '불러오는 중'에 묶였기 때문(신고).
    지금 있는 목록을 바로 주고, 없으면 뒤에서 만들며 generating=true 로 알린다.
    """
    try:
        d = ideas.load()
        has = bool(d.get("ideas"))
        if refresh:
            ideas.generate_async()
        elif not has:
            ideas.generate_async()
        # 최근 것이 위로 오게 뒤집어 준다. 예전엔 만든 순서대로라
        # 60개가 쌓이면 맨 위에 낡은 카드가 앉았다.
        items = list(reversed(d.get("ideas") or []))
        return JSONResponse({"ok": True, "ideas": items,
                             "total": len(items),
                             "generated_at": d.get("generated_at", 0),
                             "categories": ideas.CATEGORIES,
                             "generating": ideas.is_generating()})
    except Exception as e:
        return JSONResponse({"ok": False, "ideas": [], "reason": str(e)[:120]},
                            status_code=500)


@app.post("/api/ideas/pin")
def api_ideas_pin(id: str = Form(...), on: int = Form(default=1)):
    try:
        d = ideas.pin(id, bool(on))
        return JSONResponse({"ok": True, "ideas": list(reversed(d.get("ideas") or []))})
    except Exception as e:
        return JSONResponse({"ok": False, "reason": str(e)[:120]}, status_code=500)


@app.post("/api/ideas/dismiss")
def api_ideas_dismiss(id: str = Form(...)):
    try:
        d = ideas.dismiss(id)
        return JSONResponse({"ok": True, "ideas": d.get("ideas") or []})
    except Exception as e:
        return JSONResponse({"ok": False, "reason": str(e)[:120]}, status_code=500)


@app.post("/task")
def task(goal: str = Form(...), model: str = Form(default=""), files: str = Form(default=""),
         thread: str = Form(default="main"), shown: str = Form(default=""),
         followup: str = Form(default="")):
    # 작업이 도는 중에 보낸 말은 큐에 쌓지 않고 그 작업에 바로 전한다.
    # (사람이 방금 말한 것을 5분 뒤에 처리하면 대화가 끊긴 것처럼 느껴진다)
    if followup:
        act = active_job()
        # ★'도는 작업'이 있을 때만 메모로 전한다. 대기(handoff/cred) 중에는
        #   running.json 이 이미 지워졌는데도 active_job() 이 waiting 의 id 를
        #   돌려줘서, '보내고 이어서'로 보낸 사용자 답이 notes 파일로만 들어가고
        # 아무 일도 일어나지 않았다(실제 사고).
        ri = running_info() or {}
        if act and ri.get("alive") and ri.get("job") == act and not ri.get("auto"):
            nf = AGENT / "state" / f"notes-{act}.jsonl"
            try:
                with nf.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"text": goal, "ts": time.time()},
                                        ensure_ascii=False) + "\n")
                store.append_message("user", shown.strip() or goal, thread=thread or "main")
                # 진행 말풍선을 맨 끝으로 옮겨 '내 말 → 답' 순서를 지킨다
                try:
                    store.move_progress_to_end(act, thread or "main")
                except Exception:
                    pass
                return JSONResponse({"id": act, "note": True})
            except Exception:
                pass
    # 사람 차례(캡차·보안문자·인증)로 멈춰 있을 때 채팅에 답을 적으면
    # 그 답을 기다리는 작업에 넣고 바로 이어서 진행한다.
    # (새 작업으로 보내면 멈춰 있던 일이 사라진다 — 사용자는 답을 준 것뿐이다)
    wait = waiting_job()
    if wait and (wait.get("kind") or "") == "handoff" and not files:
        _t = (goal or "").strip()
        _cancel_words = ("그만", "취소", "중지", "멈춰", "멈춰줘", "스탑", "stop")
        if _t and _t.lower() not in _cancel_words:
            HANDOFF.mkdir(parents=True, exist_ok=True)
            (HANDOFF / "choice.txt").write_text(_t, encoding="utf-8")
            (HANDOFF / "done").write_text("1")
            for ff in HANDOFF.glob("req-*.json"):
                try:
                    ff.unlink()
                except Exception:
                    pass
            store.append_message("user", shown.strip() or _t, thread=thread or "main")
            resumed = resume_waiting(("handoff",))
            return JSONResponse({"ok": True, "resumed": resumed, "answered": True,
                                 "id": resumed[0] if resumed else None})

    drop_stale_handoff()
    job_id = time.strftime("%H%M%S") + "-" + str(int(time.time() * 1000) % 10000)
    paths = []
    if files:
        try:
            paths = [str(x) for x in json.loads(files) if x]
        except Exception:
            paths = []
    # 화면에 남길 문구(shown)와 실제 지시문(goal)을 따로 둔다.
    # 제안 버튼처럼 보이는 글과 보내는 글이 다른 경우 새로고침하면
    # 저장해 둔 지시문이 그대로 말풍선에 드러나던 문제를 막는다.
    display = (shown.strip() or goal) + ("\n📎 " + ", ".join(Path(p).name for p in paths) if paths else "")
    thread = thread or "main"
    store.append_message("user", display, thread=thread)
    eng = read_engine()
    if model:
        use_model = model
    elif eng["mode"] == "auto":
        # auto 는 목표 문장을 봐야 정해진다. 여기서 정하지 않고 비워 보내면
        # 큐 실행기(runqueue)가 router.decide() 로 로컬/API 를 고른다.
        use_model = ""
    elif eng["mode"] == "local" and eng["model"]:
        use_model = eng["model"]
    else:
        use_model = eng.get("apiModel") or DEFAULT_MODEL
    payload = {"id": job_id, "goal": goal, "model": use_model,
               "max_steps": 22, "thread": thread,
               # 답 말풍선에 '몇 초 걸렸는지'를 적으려면 접수 시각이 필요하다
               "created": time.time()}
    if paths:
        payload["images"] = paths
        payload["goal"] = goal + inbox.describe(paths)
    (QUEUE / f"{job_id}.json").write_text(json.dumps(payload, ensure_ascii=False))
    # 이미 돌고 있는 작업이 있으면 큐에 쌓여 순서대로 실행된다
    queued = bool(active_job()) and active_job() != job_id
    return JSONResponse({"id": job_id, "queued": queued})


@app.get("/events/{job_id}")
async def events(job_id: str, request: Request):
    async def gen():
        sent = 0
        idle = 0
        while True:
            if await request.is_disconnected():
                break
            evs = job_events(job_id)
            while sent < len(evs):
                yield f"data: {json.dumps(evs[sent], ensure_ascii=False)}\n\n"
                if evs[sent].get("kind") == "done":
                    return
                sent += 1
                idle = 0
            idle += 1
            if idle > 1200:
                return
            await asyncio.sleep(1)
    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/cancel")
def api_cancel():
    job = active_job()
    if not job:
        return JSONResponse({"ok": False, "reason": "진행 중인 작업이 없어요"})
    STATE.mkdir(parents=True, exist_ok=True)
    CANCEL.write_text(json.dumps({"job": job, "ts": time.time()}))
    # 대기 중이던 작업이면 바로 끝낸다
    w = WAITING / f"{job}.json"
    if w.exists():
        try:
            w.unlink()
        except Exception:
            pass
        store.update_message(job, "요청하신 대로 작업을 멈췄어요.")
        for f in HANDOFF.glob("req-*.json"):
            try:
                f.unlink()
            except Exception:
                pass
        for _n in ("done", "choice.txt"):
            try:
                (HANDOFF / _n).unlink()
            except Exception:
                pass
        try:
            CANCEL.unlink()
        except Exception:
            pass
        return JSONResponse({"ok": True, "job": job, "instant": True})
    return JSONResponse({"ok": True, "job": job})


@app.post("/done")
def done():
    (HANDOFF / "done").write_text("1")
    for f in HANDOFF.glob("req-*.json"):
        f.unlink()
    resumed = resume_waiting(("handoff",))
    return JSONResponse({"ok": True, "resumed": resumed})


# ---------- 앱 안에서 브라우저를 직접 조작 (Open browser / Take control) ----------
@app.post("/api/takeover")
def api_takeover():
    """지금 브라우저를 쓰는 작업을 잠깐 멈추고 사용자에게 조작을 넘긴다.
    표시만 남기고, 에이전트가 다음 단계 첫머리에서 스스로 멈춘다."""
    r = running_info()
    if not r or not r.get("alive"):
        return JSONResponse({"ok": False, "reason": "지금 도는 작업이 없어요"}, status_code=409)
    if not r.get("browser"):
        return JSONResponse({"ok": False, "reason": "이 작업은 브라우저를 쓰지 않아요"}, status_code=409)
    (STATE / "takeover.json").write_text(json.dumps({"job": r.get("job"), "ts": time.time()}))
    return JSONResponse({"ok": True, "job": r.get("job")})


@app.post("/api/takeover/resume")
def api_takeover_resume():
    """직접 조작을 마치고 작업에 다시 맡긴다."""
    w = waiting_job()
    if not w or (w.get("kind") or "") != "takeover":
        return JSONResponse({"ok": False, "reason": "직접 조작 중인 작업이 없어요"}, status_code=409)
    f = WAITING / f"{w['id']}.json"
    d = dict(w)
    d["resume"] = True
    d["resume_note"] = ("사용자가 브라우저를 잠깐 직접 조작한 뒤 다시 맡겼다. "
                        "지금 화면을 다시 확인하고 목표를 이어서 진행해라. "
                        "사용자가 화면에서 한 일이 있으면 그 결과를 확인해라.")
    (QUEUE / f"{w['id']}.json").write_text(json.dumps(d, ensure_ascii=False))
    try:
        f.unlink()
    except Exception:
        pass
    return JSONResponse({"ok": True, "resumed": [w["id"]]})


@app.post("/choose")
def choose(text: str = Form(default="")):
    """사람 차례 카드에서 보기를 눌렀을 때.

    고른 글을 choice.txt 에 남기고 이어서 진행한다. 에이전트가 재개할 때
    이 글을 '사용자가 고른 것'으로 읽는다.
    """
    t = (text or "").strip()
    if not t:
        return JSONResponse({"ok": False, "error": "empty"}, status_code=400)
    # 기다리는 작업이 없으면 받지 않는다. choice.txt 만 남으면 다음 작업이
    # 엉뚱한 글을 '사용자가 고른 것'으로 읽는다(엣지 점검).
    wait = waiting_job()
    if not wait or (wait.get("kind") or "") != "handoff":
        return JSONResponse({"ok": False, "error": "no_waiting",
                             "reason": "지금 고를 카드가 없어요"}, status_code=409)
    HANDOFF.mkdir(parents=True, exist_ok=True)
    (HANDOFF / "choice.txt").write_text(t, encoding="utf-8")
    (HANDOFF / "done").write_text("1")
    for f in HANDOFF.glob("req-*.json"):
        f.unlink()
    resumed = resume_waiting(("handoff",))
    return JSONResponse({"ok": True, "resumed": resumed, "choice": t})


@app.post("/api/read")
def api_read():
    store.mark_read()
    return JSONResponse({"ok": True})


@app.post("/clear")
def clear(thread: str = Form(default="main")):
    store.clear_messages(thread or "main")
    for f in OUT.glob("events-*.jsonl"):
        f.unlink()
    return JSONResponse({"ok": True})


ICONS = {"icon-180.png": "image/png", "icon-192.png": "image/png",
         "icon-512.png": "image/png"}


@app.get("/manifest.webmanifest")
def manifest():
    data = {
        "name": "맥클", "short_name": "맥클",
        "start_url": "/", "display": "standalone",
        "background_color": "#f5f3ef", "theme_color": "#f5f3ef",
        "icons": [
            {"src": "/icon-192.png?v=2", "sizes": "192x192", "type": "image/png"},
            {"src": "/icon-512.png?v=2", "sizes": "512x512", "type": "image/png", "purpose": "any"},
        ],
    }
    return JSONResponse(data, media_type="application/manifest+json")


@app.get("/icon-{name}")
def icon(name: str):
    fn = f"icon-{name}"
    p = Path(__file__).parent / fn
    if fn not in ICONS or not p.exists():
        return JSONResponse({"error": "no icon"}, status_code=404)
    return HTMLResponse(content=p.read_bytes(), media_type=ICONS[fn],
                        headers={"Cache-Control": "public, max-age=86400"})


@app.post("/api/line_test")
def api_line_test():
    """라인 설정이 실제로 동작하는지 확인한다(설정 화면의 '확인' 단추)."""
    try:
        import notify as _nf
        if not _nf.line_ready():
            return JSONResponse({"ok": False,
                                 "reason": "토큰 또는 받는 사람이 없어요"})
        ok = _nf.line("맥클 라인 연결 확인 — 이 글이 보이면 설정이 끝났어요.")
        return JSONResponse({"ok": bool(ok),
                             "reason": "" if ok else "라인이 보내기를 거부했어요"})
    except Exception as e:
        return JSONResponse({"ok": False, "reason": type(e).__name__})


@app.get("/favicon.ico")
def favicon():
    """브라우저가 늘 자동으로 부른다. 없으면 콘솔에 404 가 남아
    uicheck 같은 점검이 '오류 있음'으로 읽는다()."""
    p = Path(__file__).parent / "icon-180.png"
    if not p.exists():
        return JSONResponse({"error": "no icon"}, status_code=404)
    return HTMLResponse(content=p.read_bytes(), media_type="image/png",
                        headers={"Cache-Control": "public, max-age=86400"})


@app.get("/shot.png")
def shot():
    live = OUT / "live.jpg"
    if not live.exists():
        return JSONResponse({"error": "no shot"}, status_code=503)
    return HTMLResponse(content=live.read_bytes(), media_type="image/jpeg",
                        headers={"Cache-Control": "no-store"})


# ---------- 화면 직접 조작 (사람 차례) ----------
# 사람이 로그인·인증을 해야 할 때, 맥 앞에 앉을 필요 없이
# 맥클 화면의 그림을 눌러 그대로 크롬을 조작할 수 있게 한다.

# Playwright 의 sync API 는 asyncio 루프 안에서 부를 수 없다(uvicorn).
# 그래서 이 일만 전담하는 스레드 하나를 두고, 요청을 큐로 넘겨 처리한다.
import queue as _queue
import threading as _threading

_ACT_Q = _queue.Queue()
_ACT_READY = _threading.Event()


def _actor_loop():
    """에이전트 탭을 잡고, 들어온 조작을 순서대로 실행하는 전담 스레드."""
    from playwright.sync_api import sync_playwright
    import browser_page
    pw = browser = None
    _ACT_READY.set()
    while True:
        job = _ACT_Q.get()
        if job is None:
            break
        kind, payload, box, done = job
        try:
            if pw is None:
                pw = sync_playwright().start()
            if browser is None or not browser.is_connected():
                browser_page.ensure_tab()
                browser = pw.chromium.connect_over_cdp(browser_page.CDP)
            page = browser_page.get_page(browser)
            if kind == "click":
                page.mouse.click(float(payload.get("x", 0)), float(payload.get("y", 0)))
            elif kind == "drag":
                # 누른 채 끌기 (캡차 퍼즐·정렬 등)
                _x1 = float(payload.get("x1", 0)); _y1 = float(payload.get("y1", 0))
                _x2 = float(payload.get("x2", _x1)); _y2 = float(payload.get("y2", _y1))
                page.mouse.move(_x1, _y1)
                page.mouse.down()
                page.mouse.move(_x2, _y2, steps=14)
                page.wait_for_timeout(120)
                page.mouse.up()
            elif kind == "type":
                page.keyboard.type(str(payload.get("text") or ""))
            elif kind == "key":
                page.keyboard.press(str(payload.get("key") or "Enter"))
            elif kind == "scroll":
                page.mouse.wheel(0, int(payload.get("dy", 500)))
            elif kind == "goto":
                page.goto(str(payload.get("url") or ""), wait_until="domcontentloaded",
                          timeout=45000)
            elif kind == "url":
                box["url"] = page.url
            elif kind == "eval":
                box["result"] = page.evaluate(str(payload.get("js") or "() => null"))
            box["ok"] = True
        except Exception as e:
            box["ok"] = False
            box["error"] = f"{type(e).__name__}: {e}"[:300]
        finally:
            done.set()


_ACTOR = _threading.Thread(target=_actor_loop, daemon=True)
_ACTOR.start()

# 제안을 사용자가 누르지 않아도 조용히 채워 둔다(최근 대화가 바뀌면).
try:
    ideas.start_auto()
except Exception:
    pass


def _act(kind, payload=None, timeout=60):
    """전담 스레드에 조작 하나를 맡기고 결과를 기다린다."""
    box, done = {}, _threading.Event()
    _ACT_Q.put((kind, payload or {}, box, done))
    if not done.wait(timeout):
        return {"ok": False, "error": "timeout"}
    return box


@app.post("/api/interact")
async def api_interact(request: Request):
    """화면 좌표를 눌러 크롬을 조작한다. 사람 차례일 때만 허용."""
    if not (any(HANDOFF.glob("req-*.json")) or any(HANDOFF.glob("cred-*.json"))
            or any(WAITING.glob("*.json"))):
        return JSONResponse({"ok": False, "error": "not_waiting"}, status_code=409)
    try:
        body = await request.json()
    except Exception:
        body = {}
    kind = (body.get("kind") or "click").lower()
    if kind not in ("click", "type", "key", "scroll", "goto", "drag"):
        return JSONResponse({"ok": False, "error": "unknown kind"}, status_code=400)
    if kind == "goto" and not str(body.get("url") or "").strip():
        return JSONResponse({"ok": False, "error": "empty"}, status_code=400)
    r = await run_in_threadpool(_act, kind, body)
    if not r.get("ok"):
        return JSONResponse({"ok": False, "error": r.get("error")}, status_code=500)
    return {"ok": True}


# ---------- 본인인증 자동 입력 ----------
# 간편인증 창은 매번 같은 값을 묻는다(이름·생년월일·휴대폰·전체동의).
# 사람이 매번 타이핑하지 않도록, 화면에 보이는 칸을 찾아 채운다.
# 값은 사용자 본인 것만 쓰고, 채팅·기록에는 남기지 않는다.

VERIFY_JS = r"""
async (p) => {
  const log = [];
  const sleep = (ms) => new Promise(r => setTimeout(r, ms));
  const vis = (e) => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
    return r.width > 2 && r.height > 2 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const norm = (t) => (t || '').replace(/\s+/g, '');
  const byText = (words, maxLen) => {
    const cand = [...document.querySelectorAll(
        'button,a,li,div[role=button],span[role=button],input[type=button],input[type=submit]')]
      .filter(vis).filter(e => {
        const l = e.closest('label');
        return !(l && l.querySelector('input[type=checkbox],input[type=radio]'));
      });
    for (const w of words) {
      const nw = norm(w);
      // 정확히 같은 글자 → 가장 짧은 것 순으로 고른다.
      // 카드 전체를 먼저 집으면 안쪽 아이콘을 못 누른다(실제).
      let exact = null, exactLen = 1e9;
      let part = null, partLen = 1e9;
      for (const e of cand) {
        const t = norm(e.innerText || e.value || '');
        if (!t || t.length > (maxLen || 30)) continue;
        if (t === nw && t.length < exactLen) { exact = e; exactLen = t.length; }
        else if (t.includes(nw) && t.length < partLen) { part = e; partLen = t.length; }
      }
      if (exact) return exact;
      if (part) return part;
    }
    return null;
  };
  const setVal = (el, v) => {
    if (!el) return false;
    const proto = el.tagName === 'TEXTAREA'
      ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, v);
    ['input', 'change', 'blur'].forEach(t => el.dispatchEvent(new Event(t, {bubbles: true})));
    return true;
  };

  const fill = () => {
    const got = [];
    const nameEl = document.getElementById('oacx_name');
    if (nameEl && setVal(nameEl, p.name)) got.push('이름');
    const bEl = document.getElementById('oacx_birth');
    if (bEl && setVal(bEl, p.birth)) got.push('생년월일');
    const sels = [...document.querySelectorAll('select')].filter(vis);
    const pfx = sels.find(s => [...s.options].some(o => /^0\d\d$/.test(o.value)));
    if (pfx) {
      const t = [...pfx.options].find(o => o.value === p.phone1);
      if (t) { pfx.value = t.value; pfx.dispatchEvent(new Event('change', {bubbles: true}));
               got.push('앞자리'); }
    }
    const phEl = document.getElementById('oacx_phone2');
    if (phEl && setVal(phEl, p.phone2)) got.push('휴대폰');
    // 동의: 전체동의 → 없으면 필수 항목
    let agreed = false;
    const ta = document.getElementById('totalAgree');
    if (ta && !ta.checked) { ta.click(); agreed = ta.checked; }
    if (!agreed) {
      ['privacy', 'policy3', 'policy4'].forEach(id => {
        const c = document.getElementById(id);
        if (c && !c.checked) { c.click(); agreed = true; }
      });
    }
    if (agreed) got.push('동의');
    return got;
  };

  const consentOk = () => {
    const ids = ['privacy', 'policy3', 'policy4'];
    const found = ids.map(i => document.getElementById(i)).filter(Boolean);
    if (!found.length) return true;
    return found.every(e => e.checked);
  };

  // 0) 로그인 방식 선택 화면이면 간편인증으로 들어간다
  const hasForm = () => !!document.getElementById('oacx_name');
  if (!hasForm()) {
    const gp = byText(['간편인증'], 12);
    if (gp) { gp.click(); log.push('간편인증 열기'); await sleep(1500); }
  }

  // 1) 인증수단 선택 (카카오톡 등)
  if (p.method) {
    for (let i = 0; i < 3 && !hasForm(); i++) {
      const m = byText([p.method], 20) ||
        [...document.querySelectorAll('img,div,a,li,button')].filter(vis)
          .find(e => ((e.alt || e.title || e.innerText || '').indexOf(p.method) >= 0));
      if (!m) { await sleep(900); continue; }
      m.click(); log.push('수단:' + p.method);
      await sleep(1800);
      if (hasForm()) break;
    }
    if (!hasForm()) log.push('인증 폼이 안 열림');
  }

  // 2) 채우고 요청 — 동의가 풀리면 다시 (최대 4회)
  //    '인증서비스를 선택하라'는 알림이 뜨면 카카오톡 등 인증서를 눌러 준다.
  const pickCert = () => {
    const card = [...document.querySelectorAll('li,div,a,button,span')].filter(vis)
      .find(e => norm(e.innerText) === norm(p.method || '카카오톡'));
    if (card) { card.click(); return true; }
    const img = [...document.querySelectorAll('img')].filter(vis)
      .find(e => ((e.alt || '') + (e.title || '')).indexOf(p.method || '카카오톡') >= 0);
    if (img) { img.click(); return true; }
    return false;
  };
  for (let i = 0; i < 4; i++) {
    const got = fill();
    log.push('채움' + (i + 1) + ':' + got.join('/'));
    await sleep(400);
    if (!p.request) break;
    if (!consentOk()) { log.push('동의 미완'); await sleep(400); continue; }
    const btn = byText(['인증 요청', '인증요청'], 20);
    if (!btn) { log.push('요청버튼 없음'); break; }
    btn.click();
    log.push('요청 누름' + (i + 1));
    await sleep(1400);
    const body = document.body.innerText || '';
    const needCert = /인증서비스를\s*선택|인증기관을\s*선택/.test(body);
    const needAgree = /동의.{0,12}하여야|동의해\s*주|필수항목.{0,10}동의/.test(body);
    if (needCert) {
      log.push('인증서비스 선택 요청 → ' + (p.method || '카카오톡'));
      const ok = byText(['확인'], 10);
      if (ok) ok.click();
      await sleep(700);
      if (pickCert()) { log.push('인증서 선택함'); await sleep(1500); }
      else log.push('인증서 못 누름');
      continue;
    }
    if (!needAgree) { log.push('요청 완료'); break; }
    log.push('동의 알림 → 확인 후 재시도');
    const ok = byText(['확인'], 10);
    if (ok) ok.click();
    await sleep(900);
  }
  return {log: log, url: location.href};
}
"""


IDENTITY_FILE = STATE / "identity.json"   # 이름·생년월일·휴대폰 (본인 것)


def _identity():
    """채울 본인 정보. state/identity.json 이 있으면 그것을, 없으면 프로필에서."""
    if IDENTITY_FILE.exists():
        try:
            d = json.loads(IDENTITY_FILE.read_text())
            if d.get("name") and d.get("birth") and d.get("phone"):
                return d
        except Exception:
            pass
    return {}


AUTOFILL_JS = r"""
(p) => {
  const log = [];
  const vis = (e) => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
    return r.width > 2 && r.height > 2 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const setVal = (el, v) => {
    if (!el) return false;
    const proto = el.tagName === 'TEXTAREA'
      ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
    setter.call(el, v);
    el.dispatchEvent(new Event('input', {bubbles: true}));
    el.dispatchEvent(new Event('change', {bubbles: true}));
    el.dispatchEvent(new Event('blur', {bubbles: true}));
    return true;
  };
  const pick = (id) => document.getElementById(id);

  // 1) 이름
  let nameEl = pick('oacx_name') || pick('name') || null;
  if (!nameEl) {
    nameEl = [...document.querySelectorAll('input[type=text],input:not([type])')]
      .filter(vis).find(e => /이름|성명/.test(
        (e.labels && e.labels[0] ? e.labels[0].innerText : '') + (e.placeholder||'') +
        (e.getAttribute('aria-label')||'')));
  }
  if (nameEl && setVal(nameEl, p.name)) log.push('이름');

  // 2) 생년월일 (8자리)
  let bEl = pick('oacx_birth') || pick('birth') || null;
  if (!bEl) {
    bEl = [...document.querySelectorAll('input[type=text],input:not([type])')]
      .filter(vis).find(e => /생년월일|주민/.test(
        (e.labels && e.labels[0] ? e.labels[0].innerText : '') + (e.placeholder||'') +
        (e.getAttribute('aria-label')||'')));
  }
  if (bEl && setVal(bEl, p.birth)) log.push('생년월일');

  // 3) 휴대폰 앞자리 select + 뒷번호
  const sels = [...document.querySelectorAll('select')].filter(vis);
  const pfx = sels.find(s => [...s.options].some(o => /^0\d\d$/.test(o.value)));
  if (pfx) {
    const target = [...pfx.options].find(o => o.value === p.phone1);
    if (target) {
      pfx.value = target.value;
      pfx.dispatchEvent(new Event('change', {bubbles: true}));
      log.push('통신사 앞자리 ' + target.value);
    }
  }
  let phEl = pick('oacx_phone2') || pick('phone2') || null;
  if (!phEl) {
    phEl = [...document.querySelectorAll('input[type=text],input[type=tel],input:not([type])')]
      .filter(vis).find(e => /휴대폰|전화번호|phone/.test(
        (e.labels && e.labels[0] ? e.labels[0].innerText : '') + (e.placeholder||'') +
        (e.getAttribute('aria-label')||'') + (e.name||'') + (e.id||'')));
  }
  if (phEl && setVal(phEl, p.phone2)) log.push('휴대폰 뒷번호');

  // 4) 전체동의(선택제외) — 있으면 누른다
  let agreed = false;
  const ta = pick('totalAgree');
  if (ta && !ta.checked) { ta.click(); agreed = true; }
  if (!agreed) {
    const lbl = [...document.querySelectorAll('label,span,button,a')].filter(vis)
      .find(e => /전체\s*동의/.test(e.innerText || ''));
    if (lbl) { lbl.click(); agreed = true; }
  }
  // 전체동의가 없으면 필수 항목을 하나씩
  if (!agreed) {
    ['privacy', 'policy3', 'policy4'].forEach(id => {
      const c = pick(id);
      if (c && !c.checked) { c.click(); agreed = true; }
    });
  }
  if (agreed) log.push('전체동의');

  return {filled: log, url: location.href};
}
"""


@app.post("/api/autofill")
async def api_autofill():
    """본인인증 화면에 이름·생년월일·휴대폰·전체동의를 채운다."""
    if not (any(HANDOFF.glob("req-*.json")) or any(HANDOFF.glob("cred-*.json"))
            or any(WAITING.glob("*.json"))):
        return JSONResponse({"ok": False, "error": "not_waiting"}, status_code=409)
    ident = _identity()
    if not ident:
        return JSONResponse({"ok": False, "error": "no_identity",
                             "message": "본인 정보가 없어요. 설정에서 한 번만 넣어 주세요."},
                            status_code=400)
    phone = str(ident["phone"]).replace("-", "").replace(" ", "")
    payload = {
        "name": ident["name"],
        "birth": str(ident["birth"]).replace("-", "").replace(".", "")[:8],
        "phone1": phone[:3] if phone.startswith("0") else phone[:3],
        "phone2": phone[3:],
    }
    r = await run_in_threadpool(_act, "eval", {"js": f"({AUTOFILL_JS})({json.dumps(payload, ensure_ascii=False)})"})
    if not r.get("ok"):
        return JSONResponse({"ok": False, "error": r.get("error")}, status_code=500)
    return {"ok": True, "result": r.get("result")}


CLICKTEXT_JS = r"""
(words) => {
  const vis = (e) => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
    return r.width > 2 && r.height > 2 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const norm = (t) => (t || '').replace(/\s+/g, '');
  // 체크박스·라디오 줄에 딸린 요소는 누르지 않는다(동의가 풀린다).
  const inCheckRow = (e) => !!e.closest('label') &&
    !!e.closest('label').querySelector('input[type=checkbox],input[type=radio]');
  const cand = [...document.querySelectorAll(
      'button,a,li,div[role=button],span[role=button],input[type=button],input[type=submit]')]
    .filter(vis).filter(e => !inCheckRow(e));
  for (const w of words) {
    const nw = norm(w);
    let best = null, bestLen = 1e9;
    for (const e of cand) {
      const t = norm(e.innerText || e.value || '');
      if (!t || t.length > 30) continue;
      if (t === nw && t.length < bestLen) { best = e; bestLen = t.length; }
      else if (!best && t.includes(nw) && t.length < bestLen) { best = e; bestLen = t.length; }
    }
    if (best) { best.click(); return {ok: true, clicked: w}; }
  }
  return {ok: false, error: 'not_found'};
}
"""


@app.post("/api/clicktext")
async def api_clicktext(request: Request):
    """화면에서 글자로 버튼을 찾아 누른다(인증 요청·카카오톡 선택 등)."""
    if not (any(HANDOFF.glob("req-*.json")) or any(HANDOFF.glob("cred-*.json"))
            or any(WAITING.glob("*.json"))):
        return JSONResponse({"ok": False, "error": "not_waiting"}, status_code=409)
    try:
        body = await request.json()
    except Exception:
        body = {}
    words = body.get("words") or []
    if not isinstance(words, list) or not words:
        return JSONResponse({"ok": False, "error": "empty"}, status_code=400)
    r = await run_in_threadpool(
        _act, "eval", {"js": f"({CLICKTEXT_JS})({json.dumps(words, ensure_ascii=False)})"})
    if not r.get("ok"):
        return JSONResponse({"ok": False, "error": r.get("error")}, status_code=500)
    return r.get("result") or {"ok": False}


@app.post("/api/verify")
async def api_verify(request: Request):
    """간편인증 자동: 수단 선택 → 정보 채우기 → 동의 → 인증 요청.

    사이트가 수단을 고른 직후 폼을 다시 그리며 동의를 풀어버린다.
    단계를 나눠 오가면 그 사이에 화면이 바뀌어 헛돈다. 그래서 브라우저 안에서
    한 번에(await 로 쉬어 가며) 처리한다.
    """
    if not (any(HANDOFF.glob("req-*.json")) or any(HANDOFF.glob("cred-*.json"))
            or any(WAITING.glob("*.json"))):
        return JSONResponse({"ok": False, "error": "not_waiting"}, status_code=409)
    ident = _identity()
    if not ident:
        return JSONResponse({"ok": False, "error": "no_identity",
                             "message": "본인 정보가 먼저 필요해요."}, status_code=400)
    try:
        body = await request.json()
    except Exception:
        body = {}
    phone = str(ident["phone"]).replace("-", "").replace(" ", "")
    payload = {"name": ident["name"],
               "birth": str(ident["birth"]).replace("-", "").replace(".", "")[:8],
               "phone1": phone[:3], "phone2": phone[3:],
               "method": str(body.get("method") or "").strip(),
               "request": bool(body.get("request", True))}
    js = f"({VERIFY_JS})({json.dumps(payload, ensure_ascii=False)})"
    r = await run_in_threadpool(_act, "eval", {"js": js}, 120)
    if not r.get("ok"):
        return JSONResponse({"ok": False, "error": r.get("error")}, status_code=500)
    return {"ok": True, "result": r.get("result")}


@app.post("/api/dismiss")
async def api_dismiss():
    """화면에 뜬 알림창의 확인을 누른다."""
    js = f"({CLICKTEXT_JS})({json.dumps(['확인', '닫기'], ensure_ascii=False)})"
    r = await run_in_threadpool(_act, "eval", {"js": js})
    return r.get("result") or {"ok": False}


@app.post("/api/identity")
async def api_identity(request: Request):
    """본인 정보를 한 번 저장해 둔다(이름·생년월일·휴대폰)."""
    try:
        body = await request.json()
    except Exception:
        body = {}
    name = str(body.get("name") or "").strip()
    birth = str(body.get("birth") or "").strip()
    phone = str(body.get("phone") or "").strip()
    if not (name and birth and phone):
        return JSONResponse({"ok": False, "error": "empty"}, status_code=400)
    STATE.mkdir(parents=True, exist_ok=True)
    IDENTITY_FILE.write_text(json.dumps(
        {"name": name, "birth": birth, "phone": phone}, ensure_ascii=False))
    try:
        IDENTITY_FILE.chmod(0o600)
    except Exception:
        pass
    return {"ok": True, "has": True}


@app.get("/api/identity")
def api_identity_get():
    d = _identity()
    if not d:
        return {"has": False}
    # 값을 그대로 돌려주지 않는다. 무엇이 있는지만.
    return {"has": True, "name": d.get("name", "")[:1] + "**",
            "birth": "****-**-**", "phone": "***-****-" + str(d.get("phone", ""))[-4:]}


@app.get("/api/shotmeta")
def api_shotmeta():
    p = STATE / "shotmeta.json"
    try:
        return json.loads(p.read_text())
    except Exception:
        return {"w": None, "h": None, "url": None}


@app.get("/api/pageurl")
def api_pageurl():
    r = _act("url", timeout=15)
    return {"url": r.get("url")}


@app.post("/line_key")
def line_key_save(token: str = Form(""), secret: str = Form("")):
    """라인 채널 토큰·시크릿을 맥 안에 저장한다(채팅·로그에 남기지 않는다)."""
    SECRETS.mkdir(parents=True, exist_ok=True)
    if token.strip():
        p = SECRETS / "line.key"
        p.write_text(token.strip())
        p.chmod(0o600)
    if secret.strip():
        p2 = SECRETS / "line_secret.key"
        p2.write_text(secret.strip())
        p2.chmod(0o600)
    return RedirectResponse("/", status_code=303)


@app.post("/telegram_key")
def telegram_key_save(token: str = Form(""), chat_id: str = Form("")):
    """텔레그램 봇 토큰·받는 사람(chat id)을 맥 안에 저장한다.

    채팅·로그에 값을 남기지 않는다. 받는 사람은 봇에게 말을 걸면
    /start <접속코드> 로 자동 등록되는 것이 정석이고, 여기서는 직접
    chat id 를 넣고 싶을 때만 쓴다.
    """
    SECRETS.mkdir(parents=True, exist_ok=True)
    if token.strip():
        p = SECRETS / "telegram.key"
        p.write_text(token.strip())
        p.chmod(0o600)
    if chat_id.strip():
        cid = chat_id.strip()
        try:
            cid = int(cid)
        except Exception:
            pass
        (STATE / "telegram_chat.json").write_text(json.dumps({"chat_id": cid}))
        # 다리(bridge)도 같은 대화를 보게 맞춘다.
        try:
            bp = STATE / "telegram_bridge.json"
            d = json.loads(bp.read_text()) if bp.exists() else {}
            d["chat_id"] = cid
            bp.write_text(json.dumps(d))
        except Exception:
            pass
    return RedirectResponse("/", status_code=303)


@app.post("/api/telegram_test")
def api_telegram_test():
    """텔레그램 설정이 실제로 동작하는지 확인한다(설정 화면의 '연결 확인')."""
    try:
        import notify as _nf
        if not _nf.tg_token():
            return JSONResponse({"ok": False, "reason": "봇 토큰이 없어요"})
        if not _nf.tg_chat_id():
            return JSONResponse({"ok": False, "reason": "받는 사람(chat id)이 없어요"})
        ok = _nf.telegram("맥클 텔레그램 연결 확인 — 이 글이 보이면 설정이 끝났어요.")
        return JSONResponse({"ok": bool(ok),
                             "reason": "" if ok else "텔레그램이 보내기를 거부했어요"})
    except Exception as e:
        return JSONResponse({"ok": False, "reason": type(e).__name__})


@app.post("/key")
def key_save(key: str = Form(...)):
    p = SECRETS / "gemini.key"
    p.write_text(key.strip())
    p.chmod(0o600)
    return RedirectResponse("/", status_code=303)


# ---------- 게스트 체험 관리 ----------
# 게스트 링크·퍼널을 앱 안에서 다룬다. 게스트 데이터는 ~/agent-guest 에 따로 있고,
# 여기서는 토큰(메인 state)과 퍼널 상태만 본다.
GUEST_TOKENS = STATE / "guests.json"
GUEST_HOME = Path.home() / "agent-guest"
GUEST_USAGE = GUEST_HOME / "usage.json"
GUEST_BASE_FILE = STATE / "guest_base_url.txt"
TS_CLI = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"


def _owner_only(request: Request) -> bool:
    """게스트 관리 API 는 주인만 쓸 수 있다(로컬·테일넷)."""
    ip = request.client.host if request.client else ""
    return ip in ("127.0.0.1", "::1") or _is_tailnet(ip)


def _guest_tokens_load():
    if not GUEST_TOKENS.exists():
        return {}
    try:
        return json.loads(GUEST_TOKENS.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _guest_tokens_save(d):
    GUEST_TOKENS.parent.mkdir(parents=True, exist_ok=True)
    GUEST_TOKENS.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        GUEST_TOKENS.chmod(0o600)
    except Exception:
        pass


def _guest_purge(d):
    now = time.time()
    for t in [t for t, v in d.items() if v.get("expires", 0) <= now]:
        d.pop(t, None)


def _ts(*args, timeout=12):
    """tailscale CLI 를 부른다. launchd 세션에서는 GUI 세션의 tailscaled 에 붙지
    못해 출력이 비므로, GUI 브리지 안에서 실행한다(실측: 그쪽은 정상)."""
    import subprocess
    cmd = " ".join([f"'{TS_CLI}'"] + [f"'{a}'" for a in args])
    try:
        import macgui
        r = macgui.shell(cmd, timeout=timeout)
        if isinstance(r, dict):
            return r.get("stdout") or r.get("out") or ""
        return r or ""
    except Exception:
        pass
    try:
        r = subprocess.run([TS_CLI] + list(args), capture_output=True,
                           text=True, timeout=timeout)
        return r.stdout or ""
    except Exception:
        return ""


def _guest_funnel_state():
    """퍼널 상태를 JSON 으로 읽는다. (켜짐 여부, 테일스케일 DNS 이름)"""
    on, dn = False, ""
    raw = _ts("funnel", "status", "--json")
    try:
        j = json.loads(raw) if raw.strip() else {}
    except Exception:
        j = {}
    allow = j.get("AllowFunnel") or {}
    web = j.get("Web") or {}
    for k, v in allow.items():
        if v:
            on = True
            dn = k.split(":")[0]
            break
    if not dn:
        for k in web:
            dn = k.split(":")[0]
            break
    if not dn:
        raw2 = _ts("status", "--json")
        try:
            d = json.loads(raw2) if raw2.strip() else {}
            dn = ((d.get("Self") or {}).get("DNSName") or "").rstrip(".")
        except Exception:
            pass
    return on, dn


def _guest_base_url() -> str:
    """게스트 링크 앞부분. 퍼널이 켜져 있으면 테일스케일 주소, 아니면 저장값/로컬."""
    on, dn = _guest_funnel_state()
    if on and dn:
        return "https://" + dn
    try:
        u = GUEST_BASE_FILE.read_text().strip()
        if u:
            return u.rstrip("/")
    except Exception:
        pass
    return "http://127.0.0.1:8766"


def _guest_funnel_on() -> bool:
    return _guest_funnel_state()[0]


def _guest_usage_today() -> int:
    try:
        d = json.loads(GUEST_USAGE.read_text(encoding="utf-8"))
        return int(d.get(time.strftime("%Y-%m-%d"), 0))
    except Exception:
        return 0


@app.get("/api/guest")
def api_guest(request: Request):
    if not _owner_only(request):
        return JSONResponse({"error": "주인만 볼 수 있어요"}, status_code=403)
    d = _guest_tokens_load()
    _guest_purge(d)
    _guest_tokens_save(d)
    base = _guest_base_url()
    now = time.time()
    links = []
    for t, v in sorted(d.items(), key=lambda kv: kv[1].get("created", 0), reverse=True):
        left = max(0, int(v.get("expires", 0) - now))
        links.append({"token": t, "url": f"{base}/g/{t}",
                      "label": v.get("label", ""), "minutes": v.get("minutes", 0),
                      "remaining": left})
    return {"base": base, "funnelOn": _guest_funnel_on(),
            "links": links, "usageToday": _guest_usage_today(),
            "dailyLimit": 30}


@app.post("/api/guest/new")
def api_guest_new(request: Request, minutes: int = Form(default=5),
                  label: str = Form(default="")):
    if not _owner_only(request):
        return JSONResponse({"error": "주인만 만들 수 있어요"}, status_code=403)
    import secrets as _s
    minutes = max(1, min(24 * 60, int(minutes or 5)))
    d = _guest_tokens_load()
    _guest_purge(d)
    tok = _s.token_urlsafe(16)
    now = time.time()
    d[tok] = {"created": now, "expires": now + minutes * 60,
              "label": label.strip(), "minutes": minutes}
    _guest_tokens_save(d)
    base = _guest_base_url()
    return {"ok": True, "token": tok, "url": f"{base}/g/{tok}",
            "minutes": minutes, "expires": int(d[tok]["expires"])}


@app.post("/api/guest/revoke")
def api_guest_revoke(request: Request, token: str = Form(...)):
    if not _owner_only(request):
        return JSONResponse({"error": "주인만 지울 수 있어요"}, status_code=403)
    d = _guest_tokens_load()
    ok = token in d
    d.pop(token, None)
    _guest_tokens_save(d)
    return {"ok": ok}


@app.post("/api/guest/funnel")
def api_guest_funnel(request: Request, on: str = Form(default="0")):
    """퍼널 켜고 끄기. 테일스케일 관리 화면에서 퍼널이 허용돼 있어야 켜진다."""
    if not _owner_only(request):
        return JSONResponse({"error": "주인만 바꿀 수 있어요"}, status_code=403)
    import subprocess
    try:
        if on == "1":
            r = subprocess.run([TS_CLI, "funnel", "--bg", "8766"],
                               capture_output=True, text=True, timeout=25)
            out = (r.stdout or "") + (r.stderr or "")
            if "not enabled" in out.lower():
                # 허용 링크를 뽑아 준다
                link = ""
                for line in out.splitlines():
                    if "login.tailscale.com/f/funnel" in line:
                        link = line.strip()
                        break
                return {"ok": False, "needEnable": True, "enableUrl": link,
                        "message": "테일스케일 관리 화면에서 퍼널을 한 번 허용해 주세요."}
            ok = _guest_funnel_on()
            if ok:
                base = _guest_base_url()
                GUEST_BASE_FILE.write_text(base + "\n")
            return {"ok": ok, "funnelOn": ok, "base": _guest_base_url()}
        else:
            subprocess.run([TS_CLI, "funnel", "--https=443", "off"],
                           capture_output=True, text=True, timeout=20)
            return {"ok": True, "funnelOn": _guest_funnel_on()}
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)[:200]}, status_code=500)


