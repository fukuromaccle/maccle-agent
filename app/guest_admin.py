#!/usr/bin/env python3
"""게스트 링크를 만들고 관리한다.

    python guest_admin.py new --minutes 5 --label "카톡 친구"
    python guest_admin.py list
    python guest_admin.py revoke <token>

링크 주소는 GUEST_BASE_URL 로 정한다. 없으면 http://127.0.0.1:8766.
외부에 열어 줄 때는 사용자가 정한 주소(터널·퍼널)를 넣는다.
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

TOKEN_FILE = Path(os.environ.get("GUEST_TOKENS")
                  or (Path.home() / "agent" / "state" / "guests.json")).expanduser()
BASE = (os.environ.get("GUEST_BASE_URL") or "http://127.0.0.1:8766").rstrip("/")


def _load():
    if not TOKEN_FILE.exists():
        return {}
    try:
        return json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save(d):
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")


def _purge(d):
    now = time.time()
    for t in [t for t, v in d.items() if v.get("expires", 0) <= now]:
        d.pop(t, None)


def cmd_new(a):
    import secrets
    d = _load()
    _purge(d)
    tok = secrets.token_urlsafe(16)
    now = time.time()
    d[tok] = {"created": now, "expires": now + a.minutes * 60,
              "label": a.label or "", "minutes": a.minutes}
    _save(d)
    url = f"{BASE}/g/{tok}"
    print(url)
    print(f"  만료: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(d[tok]['expires']))}"
          f" ({a.minutes}분)", file=sys.stderr)
    if a.label:
        print(f"  이름: {a.label}", file=sys.stderr)


def cmd_list(a):
    d = _load()
    _purge(d)
    _save(d)
    if not d:
        print("(게스트 링크 없음)")
        return
    now = time.time()
    for t, v in sorted(d.items(), key=lambda kv: kv[1].get("created", 0), reverse=True):
        left = max(0, int(v.get("expires", 0) - now))
        lab = v.get("label") or "-"
        print(f"{t}  남은 {left//60}분{left%60}초  이름={lab}")
        print(f"   {BASE}/g/{t}")


def cmd_revoke(a):
    d = _load()
    ok = a.token in d
    d.pop(a.token, None)
    _save(d)
    print("지웠습니다" if ok else "그 토큰이 없습니다")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("new")
    p.add_argument("--minutes", type=int, default=5)
    p.add_argument("--label", default="")
    p.set_defaults(fn=cmd_new)
    p = sub.add_parser("list")
    p.set_defaults(fn=cmd_list)
    p = sub.add_parser("revoke")
    p.add_argument("token")
    p.set_defaults(fn=cmd_revoke)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
