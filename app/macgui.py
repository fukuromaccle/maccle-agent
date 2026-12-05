#!/usr/bin/env python3
"""웹 콘솔·에이전트에서 GUI 브리지를 부르는 클라이언트."""
import json, os, urllib.request

HOME = os.path.expanduser("~")
URL = "http://127.0.0.1:8770"


def _token():
    try:
        return open(os.path.join(HOME, "agent", "secrets", "guibridge.key")).read().strip()
    except Exception:
        return ""


def call(path, payload, timeout=60):
    payload = dict(payload or {})
    payload["token"] = _token()
    req = urllib.request.Request(URL + path, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except Exception as e:
        return {"ok": False, "err": "브리지 연결 실패: %s" % e, "bridge_down": True}


def alive():
    try:
        with urllib.request.urlopen(URL + "/ping", timeout=3) as r:
            return json.loads(r.read().decode())
    except Exception as e:
        return {"ok": False, "err": str(e)}


def applescript(code, timeout=45):
    return call("/run", {"lang": "applescript", "code": code, "timeout": timeout}, timeout + 10)


def jxa(code, timeout=45):
    return call("/run", {"lang": "jxa", "code": code, "timeout": timeout}, timeout + 10)


def shell(cmd, timeout=60):
    return call("/run", {"lang": "shell", "code": cmd, "timeout": timeout}, timeout + 10)


def shot(path=None):
    return call("/shot", {"path": path} if path else {}, 40)
