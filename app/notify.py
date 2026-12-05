#!/usr/bin/env python3
"""알림 — 맥 알림 센터 + 텔레그램.

예약·선제 작업 결과처럼 사용자가 화면을 안 보고 있을 때 알려야 하는 것에 쓴다.
맥을 안 보고 있어도 폰으로 받아야 하므로 텔레그램으로도 보낸다.
실패해도 작업에는 영향이 없어야 하므로 예외를 삼킨다.

텔레그램 토큰: ~/agent/secrets/telegram.key (한 줄)
받는 사람(chat id): ~/agent/state/telegram_chat.json  {"chat_id": 123}
"""
import json
import subprocess
import os as _os
from pathlib import Path

import httpx

import paths as _paths
AGENT = _paths.HOME
TG_KEY = AGENT / "secrets" / "telegram.key"
TG_CHAT = AGENT / "state" / "telegram_chat.json"

# 텔레그램은 4096자까지만 받는다
TG_LIMIT = 3900


def _esc(s: str) -> str:
    return (s or "").replace("\\", "\\\\").replace('"', '\\"')


def mac_notify(title: str, body: str, subtitle: str = "") -> bool:
    t = _esc(title)[:80]
    b = _esc(body)[:180]
    parts = [f'display notification "{b}" with title "{t}"']
    if subtitle:
        parts.append(f'subtitle "{_esc(subtitle)[:60]}"')
    script = " ".join(parts)
    try:
        r = subprocess.run(["osascript", "-e", script], capture_output=True, timeout=8)
        return r.returncode == 0
    except Exception:
        return False


def tg_token() -> str:
    try:
        return TG_KEY.read_text().strip()
    except Exception:
        return ""


def tg_chat_id():
    try:
        return json.loads(TG_CHAT.read_text()).get("chat_id")
    except Exception:
        return None


def set_tg_chat(chat_id) -> bool:
    try:
        TG_CHAT.parent.mkdir(parents=True, exist_ok=True)
        TG_CHAT.write_text(json.dumps({"chat_id": chat_id}, ensure_ascii=False))
        TG_CHAT.chmod(0o600)
        return True
    except Exception:
        return False


def telegram(text: str, chat_id=None, markdown: bool = True) -> bool:
    """텔레그램으로 글을 보낸다. 토큰·받는 사람이 없으면 조용히 False."""
    tok = tg_token()
    cid = chat_id or tg_chat_id()
    if not tok or not cid:
        return False
    ok = True
    # 길면 나눠 보낸다
    chunks = []
    t = (text or "").strip()
    while len(t) > TG_LIMIT:
        cut = t.rfind("\n", 0, TG_LIMIT)
        if cut < TG_LIMIT // 2:
            cut = TG_LIMIT
        chunks.append(t[:cut])
        t = t[cut:].lstrip("\n")
    chunks.append(t)
    try:
        with httpx.Client(timeout=20) as c:
            for ch in chunks:
                payload = {"chat_id": cid, "text": ch, "disable_web_page_preview": True}
                if markdown:
                    payload["parse_mode"] = "Markdown"
                r = c.post(f"https://api.telegram.org/bot{tok}/sendMessage", json=payload)
                if r.status_code != 200 and markdown:
                    # Markdown 해석 실패하면 그냥 글자로 다시
                    payload.pop("parse_mode", None)
                    r = c.post(f"https://api.telegram.org/bot{tok}/sendMessage", json=payload)
                if r.status_code != 200:
                    ok = False
    except Exception:
        return False
    return ok


def telegram_photo(path: str, caption: str = "", chat_id=None) -> bool:
    tok = tg_token()
    cid = chat_id or tg_chat_id()
    if not tok or not cid:
        return False
    try:
        with open(path, "rb") as f, httpx.Client(timeout=60) as c:
            r = c.post(f"https://api.telegram.org/bot{tok}/sendPhoto",
                       data={"chat_id": cid, "caption": (caption or "")[:1000]},
                       files={"photo": f})
        return r.status_code == 200
    except Exception:
        return False


def telegram_document(path: str, caption: str = "", chat_id=None) -> bool:
    tok = tg_token()
    cid = chat_id or tg_chat_id()
    if not tok or not cid:
        return False
    try:
        with open(path, "rb") as f, httpx.Client(timeout=120) as c:
            r = c.post(f"https://api.telegram.org/bot{tok}/sendDocument",
                       data={"chat_id": cid, "caption": (caption or "")[:1000]},
                       files={"document": f})
        return r.status_code == 200
    except Exception:
        return False


def telegram_send_id(text: str, chat_id=None, markdown: bool = False):
    """텔레그램으로 보내고 message_id 를 돌려준다(이어서 고쳐 쓰려고)."""
    tok = tg_token()
    cid = chat_id or tg_chat_id()
    if not tok or not cid:
        return None
    payload = {"chat_id": cid, "text": (text or "")[:4000],
               "disable_web_page_preview": True}
    if markdown:
        payload["parse_mode"] = "Markdown"
    try:
        with httpx.Client(timeout=20) as c:
            r = c.post(f"https://api.telegram.org/bot{tok}/sendMessage", json=payload)
            j = r.json()
            if not j.get("ok") and markdown:
                payload.pop("parse_mode", None)
                r = c.post(f"https://api.telegram.org/bot{tok}/sendMessage", json=payload)
                j = r.json()
            return (j.get("result") or {}).get("message_id")
    except Exception:
        return None


def telegram_edit(message_id, text: str, chat_id=None, markdown: bool = False) -> bool:
    tok = tg_token()
    cid = chat_id or tg_chat_id()
    if not tok or not cid or not message_id:
        return False
    payload = {"chat_id": cid, "message_id": message_id,
               "text": (text or "")[:4000], "disable_web_page_preview": True}
    if markdown:
        payload["parse_mode"] = "Markdown"
    try:
        with httpx.Client(timeout=20) as c:
            r = c.post(f"https://api.telegram.org/bot{tok}/editMessageText", json=payload)
            return r.status_code == 200
    except Exception:
        return False


def notify(title: str, body: str, subtitle: str = "", phone: bool = True) -> bool:
    """맥 알림 + (가능하면) 텔레그램. 하나라도 성공하면 True."""
    mac = mac_notify(title, body, subtitle)
    tg = False
    if phone:
        tg = telegram(f"*{title}*\n{body}" if title else body)
    return mac or tg


if __name__ == "__main__":
    import sys
    print(notify(sys.argv[1] if len(sys.argv) > 1 else "맥클",
                 sys.argv[2] if len(sys.argv) > 2 else "알림 테스트"))

