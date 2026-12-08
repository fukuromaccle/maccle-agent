#!/usr/bin/env python3
"""라인 웹훅 — 공식 계정에 말을 걸면 그 사람의 user id 를 받아 저장한다.

한 번만 쓰는 도구다. user id 를 받으면 `~/agent/state/line_user.json` 에
적어 두고, 이후 알림(notify.line)이 그 id 로 푸시를 보낸다.

보안:
- 라인은 모든 요청에 `X-Line-Signature` 를 붙인다. 채널 시크릿으로
  HMAC-SHA256(본문) 을 계산해 맞을 때만 처리한다. 서명이 없거나 틀리면
  401 로 돌려보내므로, 주소를 아는 남이 user id 를 바꿔치기할 수 없다.
- 채널 시크릿: ~/agent/secrets/line_secret.key (한 줄)

실행: python3 line_webhook.py [--port 8791]
"""
import base64
import hashlib
import hmac
import json
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import paths as _paths

AGENT = _paths.HOME
SECRET = AGENT / "secrets" / "line_secret.key"
USER = AGENT / "state" / "line_user.json"
LOG = AGENT / "logs" / "line_webhook.log"
PORT = 8791


def _secret() -> str:
    try:
        return SECRET.read_text().strip()
    except Exception:
        return ""


def _log(msg: str):
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a") as fh:
            fh.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except Exception:
        pass


def _save_user(uid: str, display: str = ""):
    USER.parent.mkdir(parents=True, exist_ok=True)
    USER.write_text(json.dumps({"user_id": uid, "display": display,
                                "at": time.time()}, ensure_ascii=False))
    try:
        USER.chmod(0o600)
    except Exception:
        pass


def verify(body: bytes, signature: str) -> bool:
    sec = _secret()
    if not sec:
        return False
    mac = hmac.new(sec.encode(), body, hashlib.sha256).digest()
    want = base64.b64encode(mac).decode()
    return hmac.compare_digest(want, signature or "")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass  # 조용히

    def _reply(self, code: int, obj=None):
        data = json.dumps(obj or {"ok": code == 200}).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        # 살아 있는지 확인용. 비밀은 드러내지 않는다.
        self._reply(200, {"ok": True, "ready": bool(_secret()),
                          "user": bool(USER.exists())})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        sig = self.headers.get("X-Line-Signature", "")
        if not verify(body, sig):
            _log("서명 불일치 — 거절")
            self._reply(401, {"ok": False})
            return
        try:
            data = json.loads(body.decode() or "{}")
        except Exception:
            self._reply(400, {"ok": False})
            return
        got = 0
        for ev in data.get("events", []):
            src = ev.get("source") or {}
            uid = src.get("userId")
            if not uid:
                continue
            prof = ""
            try:
                # 프로필 이름은 참고용(없어도 무방)
                import httpx
                import notify as _nf
                r = httpx.get("https://api.line.me/v2/bot/profile/" + uid,
                              headers={"Authorization": "Bearer " + _nf.line_token()},
                              timeout=6)
                if r.status_code == 200:
                    prof = r.json().get("displayName", "")
            except Exception:
                pass
            _save_user(uid, prof)
            got += 1
            _log(f"user id 저장 {uid[:8]}… ({prof})")
        self._reply(200, {"ok": True, "saved": got})


def main():
    port = PORT
    if "--port" in sys.argv:
        try:
            port = int(sys.argv[sys.argv.index("--port") + 1])
        except Exception:
            pass
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    _log(f"웹훅 시작 :{port}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
