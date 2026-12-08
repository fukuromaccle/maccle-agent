#!/usr/bin/env python3
"""알림 — 맥 알림 센터 + 텔레그램.

예약·선제 작업 결과처럼 사용자가 화면을 안 보고 있을 때 알려야 하는 것에 쓴다.
맥을 안 보고 있어도 폰으로 받아야 하므로 텔레그램으로도 보낸다.
실패해도 작업에는 영향이 없어야 하므로 예외를 삼킨다.

텔레그램 토큰: ~/agent/secrets/telegram.key (한 줄)
받는 사람(chat id): ~/agent/state/telegram_chat.json  {"chat_id": 123}

라인(Messaging API) — 설정해 두면 텔레그램과 같은 글을 함께 보낸다.
채널 액세스 토큰: ~/agent/secrets/line.key (한 줄)
받는 사람(user id): ~/agent/state/line_user.json  {"user_id": "U..."}
무료 플랜은 월 200건(일본 기준)이라 푸시가 비싸다. 그래서 라인은
'꼭 알아야 하는 것'(예약 결과·먼저 알림)에만 쓰고, 답장으로 이어지는
대화는 텔레그램이 맡는다. 둘 중 하나라도 성공하면 성공으로 본다.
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
LINE_KEY = AGENT / "secrets" / "line.key"
LINE_USER = AGENT / "state" / "line_user.json"
# 라인 푸시는 한 번에 5000자까지. 넉넉히 잘라 보낸다.
LINE_LIMIT = 4500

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


def line_token() -> str:
    try:
        return LINE_KEY.read_text().strip()
    except Exception:
        return ""


def line_user_id():
    try:
        return json.loads(LINE_USER.read_text()).get("user_id")
    except Exception:
        return None


def set_line_user(user_id: str) -> bool:
    try:
        LINE_USER.parent.mkdir(parents=True, exist_ok=True)
        LINE_USER.write_text(json.dumps({"user_id": user_id}, ensure_ascii=False))
        LINE_USER.chmod(0o600)
        return True
    except Exception:
        return False


def line_ready() -> bool:
    """토큰과 받는 사람이 모두 있어야 보낼 수 있다."""
    return bool(line_token() and line_user_id())


def _disp_width(s: str) -> int:
    """터미널·모바일 고정폭에서 차지하는 폭. 한글·한자·이모지는 2칸."""
    import unicodedata
    w = 0
    for ch in s:
        if unicodedata.combining(ch):
            continue
        w += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return w


def _pad(s: str, width: int) -> str:
    return s + " " * max(0, width - _disp_width(s))


def line_plain(text: str) -> str:
    """라인은 마크다운을 못 그린다. 표·별표·구분선을 읽히는 평문으로 바꾼다.

    2026-12-08 실제 사고: 베베메모 알림이 `| 시간 | 항목 |` 과 `**날짜**` 를
    그대로 보내 라인에서 파이프와 별표가 날것으로 보였다.
    """
    import re
    src = (text or "").replace("\r\n", "\n")
    out = []
    i = 0
    lines = src.split("\n")

    def is_table_row(ln):
        t = ln.strip()
        return t.startswith("|") and t.endswith("|") and t.count("|") >= 2

    def cells(ln):
        return [c.strip() for c in ln.strip().strip("|").split("|")]

    def is_sep(ln):
        t = ln.strip().strip("|")
        return bool(t) and all(set(c.strip()) <= set(":- ") and c.strip() for c in t.split("|"))

    while i < len(lines):
        ln = lines[i]
        # ── 표 ─────────────────────────────────────────────
        if is_table_row(ln):
            block = []
            while i < len(lines) and is_table_row(lines[i]):
                block.append(lines[i])
                i += 1
            rows = [cells(b) for b in block if not is_sep(b)]
            if not rows:
                continue
            ncol = max(len(r) for r in rows)
            rows = [r + [""] * (ncol - len(r)) for r in rows]
            head, body = rows[0], rows[1:]
            # 라인 폰은 글꼴이 가변폭이라 칸 맞춤이 어긋난다.
            # 칸이 셋 이상이거나 긴 칸이 있으면 한 줄씩 풀어 쓴다.
            wide = ncol >= 3 or any(_disp_width(c) > 10 for r in rows for c in r)
            if wide:
                for r in body or rows:
                    first = r[0]
                    rest = [c for c in r[1:] if c]
                    if ncol >= 3 and len(rest) >= 2:
                        # 첫 칸 = 머리(시간 등), 둘째 칸 = 이름, 나머지 = 내용
                        name, detail = rest[0], " ".join(rest[1:])
                        out.append(f"▸ {first} · {name}" if name else f"▸ {first}")
                        if detail:
                            out.append("   " + detail)
                    elif rest:
                        out.append(f"▸ {first}")
                        for c in rest:
                            out.append("   " + c)
                    else:
                        out.append(f"▸ {first}")
            elif body:
                widths = [max(_disp_width(r[c]) for r in rows) for c in range(ncol)]
                widths = [min(w, 14) for w in widths]
                def fmt(r):
                    return "  ".join(_pad(r[c], widths[c]) for c in range(ncol)).rstrip()
                out.append(fmt(head))
                out.append("-" * min(_disp_width(fmt(head)), 30))
                for r in body:
                    out.append(fmt(r))
            else:
                out.extend("  ".join(r) for r in rows)
            continue

        # ── 제목 ───────────────────────────────────────────
        m = re.match(r"^\s{0,3}(#{1,6})\s+(.*)$", ln)
        if m:
            t = m.group(2).strip()
            out.append("")
            out.append(t)
            out.append("─" * min(_disp_width(t), 24))
            i += 1
            continue

        # ── 구분선 ─────────────────────────────────────────
        if re.match(r"^\s*([-*_])\1{2,}\s*$", ln):
            out.append("─" * 16)
            i += 1
            continue

        # ── 목록 ───────────────────────────────────────────
        m = re.match(r"^(\s*)[-*+]\s+(.*)$", ln)
        if m:
            out.append(m.group(1) + "• " + m.group(2))
            i += 1
            continue

        out.append(ln)
        i += 1

    t = "\n".join(out)
    # 남은 인라인 서식 정리
    t = re.sub(r"\*\*(.+?)\*\*", r"\1", t)     # 굵게
    t = re.sub(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)", r"\1", t)  # 기울임
    t = re.sub(r"__(.+?)__", r"\1", t)
    t = re.sub(r"`([^`]+)`", r"\1", t)           # 코드
    t = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r"\1\n\2", t)  # 링크
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def line(text: str, user_id=None) -> bool:
    """라인 Messaging API 로 푸시 메시지를 보낸다.

    설정이 없으면 조용히 False(다른 알림 경로에 영향 없음).
    """
    tok = line_token()
    uid = user_id or line_user_id()
    if not tok or not uid:
        return False
    t = line_plain((text or "").strip())
    if not t:
        return False
    if len(t) > LINE_LIMIT:
        t = t[:LINE_LIMIT] + "\n…(줄임)"
    try:
        r = httpx.post(
            "https://api.line.me/v2/bot/message/push",
            headers={"Authorization": f"Bearer {tok}",
                     "Content-Type": "application/json"},
            json={"to": uid, "messages": [{"type": "text", "text": t}]},
            timeout=12,
        )
        return r.status_code == 200
    except Exception:
        return False


def notify(title: str, body: str, subtitle: str = "", phone: bool = True,
           via: str = "") -> bool:
    """맥 알림 + 폰 알림. 하나라도 성공하면 True.

    via 로 폰 알림 경로를 고른다.
      ""         기본 — 텔레그램만 (라인 무료 200건을 아낀다)
      "telegram" 텔레그램만
      "line"     라인만 (베베메모 알림이 이렇게 쓰인다)
      "both"     둘 다
    """
    mac = mac_notify(title, body, subtitle)
    if not phone:
        return mac
    mode = (via or "").strip().lower()
    plain = (title + "\n" + body) if title else body
    tg = ln = False
    if mode in ("", "both", "telegram"):
        tg = telegram(f"*{title}*\n{body}" if title else body)
    if mode in ("both", "line"):
        # 라인은 서식이 없다. 평문으로 보낸다. (기본값은 텔레그램만)
        ln = line(plain)
    return mac or tg or ln


if __name__ == "__main__":
    import sys
    print(notify(sys.argv[1] if len(sys.argv) > 1 else "맥클",
                 sys.argv[2] if len(sys.argv) > 2 else "알림 테스트"))

