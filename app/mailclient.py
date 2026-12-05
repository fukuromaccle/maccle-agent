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
                    text = re.sub(r"<[^>]+>", " ", html)
                    text = re.sub(r"\s+", " ", text)
                except Exception:
                    pass
    else:
        try:
            text = msg.get_payload(decode=True).decode(
                msg.get_content_charset() or "utf-8", "replace")
            if msg.get_content_type() == "text/html":
                text = re.sub(r"<[^>]+>", " ", text)
                text = re.sub(r"\s+", " ", text)
        except Exception:
            text = str(msg.get_payload())
    return text.strip()[:limit]


def inbox(service, count=10, mailbox="INBOX"):
    M, cfg = _connect(service)
    try:
        M.select(mailbox, readonly=True)
        typ, data = M.search(None, "ALL")
        uids = data[0].split() if data and data[0] else []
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
            out.append({
                "uid": uid.decode() if isinstance(uid, bytes) else str(uid),
                "from": _decode(msg.get("From")),
                "subject": _decode(msg.get("Subject")),
                "date": when,
                "unread": False,
            })
        return out
    finally:
        try:
            M.logout()
        except Exception:
            pass


def search(service, query, count=10):
    M, cfg = _connect(service)
    try:
        M.select("INBOX", readonly=True)
        # 제목·보낸사람·본문 어디든. IMAP 은 한글 검색이 약하므로 제목/발신자 위주.
        typ, data = M.search(None, 'OR', 'SUBJECT', '"%s"' % query,
                             'FROM', '"%s"' % query)
        uids = data[0].split() if data and data[0] else []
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
            out.append({"uid": uid.decode() if isinstance(uid, bytes) else str(uid),
                        "from": _decode(msg.get("From")),
                        "subject": _decode(msg.get("Subject")),
                        "date": when,
                        "preview": _body_text(msg, 150)})
        return out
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
