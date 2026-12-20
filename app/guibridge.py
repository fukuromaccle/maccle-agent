#!/usr/bin/env python3
"""맥클 GUI 브리지.

SSH(백그라운드) 세션에서는 AppleScript 가 자동화 권한을 못 받아 멈춘다.
그래서 **사용자의 로그인 GUI 세션(Aqua)** 안에서 도는 작은 서버를 두고,
다른 프로세스(웹 콘솔·에이전트)는 이 서버에 부탁해 앱을 조작한다.

127.0.0.1:8770 에만 열린다. 토큰은 ~/agent/secrets/guibridge.key.
"""
import json, os, subprocess, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOME = os.path.expanduser("~")
SECRET = os.path.join(HOME, "agent", "secrets", "guibridge.key")
LOG = os.path.join(HOME, "agent", "logs", "guibridge.log")
PORT = 8770


def token():
    try:
        return open(SECRET).read().strip()
    except Exception:
        return ""


def log(msg):
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a") as f:
            f.write(time.strftime("%m-%d %H:%M:%S ") + msg + "\n")
    except Exception:
        pass


def run_code(lang, code, timeout=45):
    """GUI 세션 안에서 실행한다."""
    if lang == "applescript":
        cmd = ["/usr/bin/osascript", "-e", code]
    elif lang == "jxa":
        cmd = ["/usr/bin/osascript", "-l", "JavaScript", "-e", code]
    elif lang == "shell":
        cmd = ["/bin/bash", "-lc", code]
    else:
        return {"ok": False, "err": "unknown lang: %s" % lang}
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        out = (p.stdout or "").strip()
        err = (p.stderr or "").strip()
        return {"ok": p.returncode == 0, "rc": p.returncode, "out": out, "err": err}
    except subprocess.TimeoutExpired:
        return {"ok": False, "err": "timeout (%ss) — 앱이 응답하지 않거나 권한 대화상자가 떠 있을 수 있어요" % timeout}
    except Exception as e:
        return {"ok": False, "err": "%s: %s" % (type(e).__name__, e)}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/ping"):
            return self._send(200, {"ok": True, "gui": True, "pid": os.getpid(),
                                    "session": os.environ.get("XPC_SERVICE_NAME", "")})
        return self._send(404, {"ok": False, "err": "not found"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            data = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return self._send(400, {"ok": False, "err": "bad json"})
        if token() and data.get("token") != token():
            return self._send(403, {"ok": False, "err": "bad token"})
        if self.path.startswith("/run"):
            t = min(int(data.get("timeout") or 45), 180)
            r = run_code(data.get("lang", "applescript"), data.get("code", ""), t)
            log("%s %s -> %s" % (data.get("lang"), (data.get("code") or "")[:80].replace("\n", " "),
                                 "ok" if r.get("ok") else "fail"))
            return self._send(200, r)
        if self.path.startswith("/shot"):
            path = data.get("path") or os.path.join(HOME, "agent", "shots", "gui-%d.png" % int(time.time()))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            r = run_code("shell", "/usr/sbin/screencapture -x %s" % json.dumps(path), 30)
            r["path"] = path
            r["exists"] = os.path.exists(path)
            return self._send(200, r)
        return self._send(404, {"ok": False, "err": "not found"})


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "selftest":
        print(json.dumps(run_code("applescript", 'return "hello"'), ensure_ascii=False))
        sys.exit(0)
    log("start pid=%d" % os.getpid())
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
