#!/usr/bin/env python3
"""메일 — IMAP 읽기 + SMTP 보내기.

계정은 macOS 키체인(`macmini-agent:<서비스>`)에 있고, 여기서는 값을 읽어
접속에만 쓴다. 값을 출력·기록하지 않는다.

    mail.py accounts            저장된 메일 계정 목록(비밀번호 없음)
    mail.py add <서비스> <주소> <앱비밀번호> <imap호스트> [smtp호스트]
    mail.py inbox [서비스] [개수]
    mail.py search [서비스] <검색어> [개수]
    mail.py read [서비스] <uid>
"""
import email
import html as _html
import imaplib
import json
import os
import re
import smtplib
import ssl
import sys
from email.header import decode_header, make_header
from email.mime.text import MIMEText
from email.utils import formataddr, parseaddr, parsedate_to_datetime
from pathlib import Path

import secure_store

import paths as _paths
AGENT = _paths.HOME
STATE = AGENT / "state"
MAILCFG = STATE / "mail.json"

PROVIDERS = {
    "naver": {"imap": "imap.naver.com", "smtp": "smtp.naver.com", "port": 993},
    "gmail": {"imap": "imap.gmail.com", "smtp": "smtp.gmail.com", "port": 993},
    "daum": {"imap": "imap.daum.net", "smtp": "smtp.daum.net", "port": 993},
    "kakao": {"imap": "imap.kakao.com", "smtp": "smtp.kakao.com", "port": 993},
    "nate": {"imap": "imap.nate.com", "smtp": "smtp.nate.com", "port": 993},
}


def _cfg_load():
    if MAILCFG.exists():
        try:
            return json.loads(MAILCFG.read_text())
        except Exception:
            pass
    return {}


def _cfg_save(d):
    STATE.mkdir(parents=True, exist_ok=True)
    MAILCFG.write_text(json.dumps(d, ensure_ascii=False, indent=2))
    MAILCFG.chmod(0o600)


def add_account(service, address, app_password, imap_host=None, smtp_host=None):
    """키체인에 저장하고 설정에 호스트를 적는다. 비밀번호는 저장만 하고 돌려주지 않는다."""
    service = (service or "").strip().lower()
    address = (address or "").strip()
    if not service or not address or not app_password:
        raise ValueError("서비스·주소·앱 비밀번호가 모두 필요합니다.")
    prov = PROVIDERS.get(service, {})
    imap_host = imap_host or prov.get("imap")
    smtp_host = smtp_host or prov.get("smtp")
    if not imap_host:
        raise ValueError("IMAP 호스트를 알 수 없습니다. 직접 지정해 주세요.")
    ok = secure_store.save(service, address, app_password)
    if not ok:
        raise RuntimeError("키체인에 저장하지 못했습니다.")
    cfg = _cfg_load()
    cfg[service] = {"address": address, "imap": imap_host,
                    "smtp": smtp_host or "", "port": prov.get("port", 993)}
    _cfg_save(cfg)
    return {"service": service, "address": address, "imap": imap_host,
            "smtp": smtp_host or ""}


def accounts():
    cfg = _cfg_load()
    out = []
    for svc, c in cfg.items():
        out.append({"service": svc, "address": c.get("address"),
                    "has_password": secure_store.exists(svc)})
    return out


def _connect(service):
    cfg = _cfg_load().get(service)
    if not cfg:
        # 키체인에만 있고 설정 파일이 없으면 서비스 이름으로 호스트를 추정한다.
        prov = PROVIDERS.get(service)
        if prov and secure_store.exists(service):
            cred = secure_store.get(service)
            cfg = {"address": cred[0] if cred else "", "imap": prov["imap"],
                   "smtp": prov["smtp"], "port": prov["port"]}
            d = _cfg_load()
            d[service] = cfg
            _cfg_save(d)
        else:
            raise RuntimeError("'%s' 메일 계정이 등록되어 있지 않습니다." % service)
    cred = secure_store.get(service)
    if not cred:
        raise RuntimeError("'%s' 비밀번호가 키체인에 없습니다." % service)
    acct, pw = cred
    M = imaplib.IMAP4_SSL(cfg["imap"], cfg.get("port") or 993)
    M.login(acct, pw)
    del pw
    return M, cfg


def _decode(s):
    if s is None:
        return ""
    try:
        return str(make_header(decode_header(s)))
    except Exception:
        return str(s)


def _body_text(msg, limit=3000):
    """본문 텍스트만 뽑는다(HTML 은 태그 제거)."""
    text = ""
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            if part.get("Content-Disposition", "").startswith("attachment"):
                continue
            if ctype == "text/plain":
                try:
                    text = part.get_payload(decode=True).decode(
                        part.get_content_charset() or "utf-8", "replace")
                except Exception:
                    pass
                if text.strip():
                    break
            elif ctype == "text/html" and not text:
                try:
                    html = part.get_payload(decode=True).decode(
                        part.get_content_charset() or "utf-8", "replace")
                    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html,
                                  flags=re.S | re.I)
                    text = re.sub(r"<br\s*/?>|</p>|</div>", "\n", text, flags=re.I)
                    text = re.sub(r"<[^>]+>", " ", text)
                    text = _html.unescape(text)
                    text = re.sub(r"[ \t]+", " ", text)
                    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
                except Exception:
                    pass
    else:
        try:
            text = msg.get_payload(decode=True).decode(
                msg.get_content_charset() or "utf-8", "replace")
            if msg.get_content_type() == "text/html":
                text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", text,
                              flags=re.S | re.I)
                text = re.sub(r"<br\s*/?>|</p>|</div>", "\n", text, flags=re.I)
                text = re.sub(r"<[^>]+>", " ", text)
                text = _html.unescape(text)
                text = re.sub(r"[ \t]+", " ", text)
                text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
        except Exception:
            text = str(msg.get_payload())
    return text.strip()[:limit]


def _sel(M, mailbox):
    """메일함 선택. Gmail 은 이름에 대괄호·공백이 있어 따옴표가 필요하다."""
    try:
        typ, _ = M.select('"%s"' % mailbox if " " in mailbox or "[" in mailbox else mailbox,
                          readonly=True)
        if typ != "OK":
            typ, _ = M.select(mailbox, readonly=True)
        return typ == "OK"
    except Exception:
        return False


def _gmail_box(name):
    return {"inbox": "INBOX", "spam": "[Gmail]/Spam", "trash": "[Gmail]/Trash",
            "all": "[Gmail]/All Mail", "sent": "[Gmail]/Sent Mail"}.get(name)


def _rows(M, uids, count, with_preview=False):
    uids = uids[-int(count):][::-1]
    out = []
    for uid in uids:
        typ, d = M.fetch(uid, "(RFC822)")
        if not d or not d[0]:
            continue
        msg = email.message_from_bytes(d[0][1])
        try:
            when = parsedate_to_datetime(msg.get("Date")).strftime("%Y-%m-%d %H:%M")
        except Exception:
            when = _decode(msg.get("Date"))[:20]
        row = {
            "uid": uid.decode() if isinstance(uid, bytes) else str(uid),
            "from": _decode(msg.get("From")),
            "subject": _decode(msg.get("Subject")),
            "date": when,
            "unread": ("\\Seen" not in (msg.get("Flags") or "")),
        }
        if with_preview:
            row["preview"] = _body_text(msg, 150)
        out.append(row)
    return out


def inbox(service, count=10, mailbox="INBOX", unread_only=False):
    M, cfg = _connect(service)
    try:
        if not _sel(M, mailbox):
            raise RuntimeError("메일함을 열지 못했습니다: %s" % mailbox)
        crit = "(UNSEEN)" if unread_only else "ALL"
        typ, data = M.search(None, crit)
        uids = data[0].split() if data and data[0] else []
        rows = _rows(M, uids, count)
        # UNSEEN 플래그는 FETCH 로 따로 받아야 정확하다
        for r in rows:
            try:
                t, fd = M.fetch(str(r["uid"]).encode(), "(FLAGS)")
                flags = b" ".join(x[0] if isinstance(x, tuple) else x
                                  for x in fd if x) if fd else b""
                r["unread"] = b"\\Seen" not in flags
            except Exception:
                pass
        return rows
    finally:
        try:
            M.logout()
        except Exception:
            pass


def unread_count(service):
    M, cfg = _connect(service)
    try:
        if not _sel(M, "INBOX"):
            return 0
        typ, data = M.search(None, "(UNSEEN)")
        return len(data[0].split()) if data and data[0] else 0
    finally:
        try:
            M.logout()
        except Exception:
            pass


def _parse_query(q):
    """Gmail 식 질의를 IMAP 검색 조건으로 옮긴다.

    예전에는 'in:inbox' 같은 문자열을 그대로 SUBJECT/FROM 에 넣어
    늘 0건이 나왔다(2026-12-06 실제 사고). 여기서 뜻을 해석한다.
    """
    q = (q or "").strip()
    box = "INBOX"
    flags = []
    since = before = None
    fields = []      # [(FROM|TO|SUBJECT, 값)]
    free = []

    prefixes = ("in:", "is:", "from:", "to:", "subject:", "category:", "has:",
                "label:", "after:", "before:", "newer_than:", "filename:", "cc:")
    for tok in q.split():
        t = tok.lower()
        if t in ("all", "*", "in:all", "in:anywhere"):
            box = "[Gmail]/All Mail"
        elif t == "in:inbox":
            box = "INBOX"
        elif t in ("in:spam", "in:junk"):
            box = "[Gmail]/Spam"
        elif t in ("in:trash", "in:deleted"):
            box = "[Gmail]/Trash"
        elif t == "in:sent":
            box = "[Gmail]/Sent Mail"
        elif t == "is:unread":
            flags.append("UNSEEN")
        elif t == "is:read":
            flags.append("SEEN")
        elif t == "is:starred":
            flags.append("FLAGGED")
        elif t.startswith("after:"):
            since = tok.split(":", 1)[1].replace("/", "-").replace(".", "-")
        elif t.startswith("before:"):
            before = tok.split(":", 1)[1].replace("/", "-").replace(".", "-")
        elif t.startswith("from:"):
            fields.append(("FROM", tok.split(":", 1)[1]))
        elif t.startswith("to:"):
            fields.append(("TO", tok.split(":", 1)[1]))
        elif t.startswith("subject:"):
            fields.append(("SUBJECT", tok.split(":", 1)[1]))
        elif t.startswith(prefixes):
            pass          # category/has/label 등 IMAP 에 없는 것은 무시
        else:
            free.append(tok)
    return box, flags, since, before, fields, free


def _need_utf8(parts):
    for p in parts:
        if isinstance(p, str):
            try:
                p.encode("ascii")
            except UnicodeEncodeError:
                return True
    return False


def _imap_search(M, crit):
    """한글이 섞이면 UTF-8 charset 으로 보내야 한다.

    imaplib 은 인자 str 을 _encoding 으로 인코딩하는데, 서버·버전에 따라
    ascii 로 처리돼 UnicodeEncodeError 가 난다(2026-12-06 실측).
    아예 bytes 로 넘겨 그 경로를 없앤다.
    """
    raw = [c.encode("utf-8") if isinstance(c, str) else c for c in crit]
    if _need_utf8(crit):
        return M.search("UTF-8", *raw)
    return M.search(None, *raw)


def _uids(M, crit):
    try:
        typ, data = _imap_search(M, crit)
        if typ != "OK" or not data or not data[0]:
            return []
        return data[0].split()
    except Exception:
        return []


def search(service, query, count=10):
    """검색. 서버마다 지원하는 조건이 달라(네이버는 TEXT 검색이 0건)
    조건을 하나씩 따로 돌려 UID 를 합친다. OR 로 묶으면 한 조건이
    미지원일 때 전체가 0건이 된다(2026-12-06 실측).
    """
    box, flags, since, before, fields, free = _parse_query(query)
    M, cfg = _connect(service)
    try:
        if not _sel(M, box):
            if not _sel(M, "INBOX"):
                raise RuntimeError("메일함을 열지 못했습니다.")
        base = ["(%s)" % f for f in flags]
        if since:
            base += ["SINCE", since]
        if before:
            base += ["BEFORE", before]

        found = []
        # 명시 필드(from:·subject:·to:)
        for fld, val in fields:
            found += _uids(M, base + [fld, '"%s"' % val])
        # 자유 검색어 — 필드마다 따로
        if free:
            term = " ".join(free)[:80]
            for fld in ("SUBJECT", "FROM", "TEXT"):
                got = _uids(M, base + [fld, '"%s"' % term])
                found += got
                if fld == "SUBJECT" and got:
                    pass
        if not found and not fields and not free:
            found = _uids(M, base or ["ALL"])

        # 중복 제거, 최근 것부터
        seen, ordered = set(), []
        for u in found:
            if u in seen:
                continue
            seen.add(u)
            ordered.append(u)
        rows = _rows(M, ordered, count, with_preview=True)
        for r in rows:
            try:
                t, fd = M.fetch(str(r["uid"]).encode(), "(FLAGS)")
                fl = b" ".join(x[0] if isinstance(x, tuple) else x
                               for x in fd if x) if fd else b""
                r["unread"] = b"\\Seen" not in fl
            except Exception:
                pass
        return rows
    finally:
        try:
            M.logout()
        except Exception:
            pass


def read(service, uid, limit=3000):
    M, cfg = _connect(service)
    try:
        M.select("INBOX", readonly=True)
        typ, d = M.fetch(str(uid).encode(), "(RFC822)")
        if not d or not d[0]:
            raise RuntimeError("그 메일을 찾지 못했습니다.")
        msg = email.message_from_bytes(d[0][1])
        try:
            when = parsedate_to_datetime(msg.get("Date")).strftime("%Y-%m-%d %H:%M")
        except Exception:
            when = _decode(msg.get("Date"))[:20]
        return {"from": _decode(msg.get("From")), "to": _decode(msg.get("To")),
                "subject": _decode(msg.get("Subject")), "date": when,
                "body": _body_text(msg, limit)}
    finally:
        try:
            M.logout()
        except Exception:
            pass


def send(service, to, subject, body, cc=None):
    cfg = _cfg_load().get(service)
    if not cfg or not cfg.get("smtp"):
        raise RuntimeError("'%s' SMTP 설정이 없습니다." % service)
    cred = secure_store.get(service)
    if not cred:
        raise RuntimeError("'%s' 비밀번호가 키체인에 없습니다." % service)
    acct, pw = cred
    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = subject
    msg["From"] = formataddr((acct.split("@")[0], acct))
    msg["To"] = to
    if cc:
        msg["Cc"] = cc
    port = 465
    ctx = ssl.create_default_context()
    with smtplib.SMTP_SSL(cfg["smtp"], port, context=ctx, timeout=30) as s:
        s.login(acct, pw)
        s.send_message(msg)
    del pw
    return {"ok": True, "to": to, "subject": subject}


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "accounts"
    if cmd == "accounts":
        print(json.dumps(accounts(), ensure_ascii=False, indent=2))
    elif cmd == "add":
        print(json.dumps(add_account(*sys.argv[2:7]), ensure_ascii=False))
    elif cmd == "inbox":
        print(json.dumps(inbox(sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 10),
                         ensure_ascii=False, indent=2))
    elif cmd == "search":
        print(json.dumps(search(sys.argv[2], sys.argv[3],
                                int(sys.argv[4]) if len(sys.argv) > 4 else 10),
                         ensure_ascii=False, indent=2))
    elif cmd == "read":
        print(json.dumps(read(sys.argv[2], sys.argv[3]), ensure_ascii=False, indent=2))
