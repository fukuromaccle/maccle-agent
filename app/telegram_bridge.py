#!/usr/bin/env python3
"""텔레그램 ↔ 맥미니 에이전트 다리.

사용자가 폰 텔레그램으로 보낸 글·사진·파일을 받아 작업 큐에 넣고,
끝난 답을 다시 텔레그램으로 보낸다. 맥을 안 보고 있어도 일이 돌아간다.

보안:
- 처음 한 번 `/start <접속코드>` 를 보내야 연결된다(~/agent/access_code.txt).
  코드가 맞으면 그 대화(chat_id)만 이 봇의 주인으로 삼고, 다른 사람 말은 무시한다.
- 받은 파일은 ~/agent/inbox/<배치>/ 에만 둔다.

명령:
  /start <코드>   연결
  /id            내 chat id
  /status        지금 도는 작업·대기
  /help          도움말
그 밖의 글은 전부 시키는 일로 본다.
"""
import json
import time
import uuid
from pathlib import Path

import httpx

import inbox
import notify

import paths as _paths
import config as _cfg
AGENT = _paths.HOME
STATE = AGENT / "state" / "telegram_bridge.json"
QUEUE = AGENT / "queue"
ACCESS = AGENT / "access_code.txt"
LOG = AGENT / "logs" / "telegram.log"
RUNNING = AGENT / "state" / "running.json"
WAITING = AGENT / "waiting"
HANDOFF = AGENT / "handoff"


def _waiting_handoff():
    for f in sorted(WAITING.glob("*.json")):
        try:
            d = json.loads(f.read_text())
        except Exception:
            continue
        if (d.get("kind") or "") == "handoff":
            return d
    return None


def _resume_handoff():
    moved = []
    for f in sorted(WAITING.glob("*.json")):
        try:
            d = json.loads(f.read_text())
        except Exception:
            continue
        if (d.get("kind") or "") != "handoff":
            continue
        d["resume"] = True
        try:
            (QUEUE / f"{d['id']}.json").write_text(json.dumps(d, ensure_ascii=False))
            f.unlink()
            moved.append(d["id"])
        except Exception:
            pass
    return moved

API = "https://api.telegram.org/bot{token}/{method}"


def log(msg):
    line = f"[{time.strftime('%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a") as f:
            f.write(line + "\n")
    except Exception:
        pass


def load_state():
    try:
        return json.loads(STATE.read_text())
    except Exception:
        return {"offset": 0, "chat_id": None}


def save_state(d):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(d, ensure_ascii=False))
    try:
        STATE.chmod(0o600)
    except Exception:
        pass


def access_code():
    try:
        return ACCESS.read_text().strip()
    except Exception:
        return ""


# 롱폴링은 네트워크가 잠깐 끊기는 게 정상이다(재시도하면 바로 붙는다).
# 그런 흔한 오류까지 로그에 쌓으면 점검이 '고장'으로 잘못 읽는다.
_LAST_QUIET = {}


def _quiet_log(key, text, gap=1800):
    """같은 종류의 흔한 오류는 30분에 한 번만 남긴다."""
    now = time.time()
    if now - _LAST_QUIET.get(key, 0) >= gap:
        _LAST_QUIET[key] = now
        log(text)


def call(token, method, **params):
    try:
        with httpx.Client(timeout=70) as c:
            r = c.post(API.format(token=token, method=method), json=params)
        return r.json()
    except (httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError) as e:
        _quiet_log(type(e).__name__, f"{method} 일시 오류(재시도): {type(e).__name__}")
        return {"ok": False, "_transient": True}
    except Exception as e:
        log(f"{method} 오류: {type(e).__name__}: {e}")
        return {"ok": False}


def send(token, chat_id, text, markdown=True):
    if not text:
        return
    payload = {"chat_id": chat_id, "text": text[:4000],
               "disable_web_page_preview": True}
    if markdown:
        payload["parse_mode"] = "Markdown"
    r = call(token, "sendMessage", **payload)
    if not r.get("ok") and markdown:
        payload.pop("parse_mode", None)
        call(token, "sendMessage", **payload)


def typing(token, chat_id):
    call(token, "sendChatAction", chat_id=chat_id, action="typing")


def download(token, file_id, dest: Path) -> bool:
    r = call(token, "getFile", file_id=file_id)
    if not r.get("ok"):
        return False
    path = r["result"].get("file_path")
    if not path:
        return False
    try:
        with httpx.Client(timeout=120) as c:
            resp = c.get(f"https://api.telegram.org/file/bot{token}/{path}")
        if resp.status_code != 200:
            return False
        dest.write_bytes(resp.content)
        return True
    except Exception as e:
        log(f"파일 내려받기 실패: {e}")
        return False


def enqueue(goal, title="", reply_chat=None, images=None):
    jid = "tg-" + time.strftime("%H%M%S") + "-" + uuid.uuid4().hex[:4]
    payload = {"id": jid, "goal": goal, "model": _cfg.model_main(),
               "max_steps": 22, "title": title or goal[:24]}
    if reply_chat:
        payload["reply_telegram"] = reply_chat
    if images:
        payload["images"] = images
    QUEUE.mkdir(parents=True, exist_ok=True)
    (QUEUE / f"{jid}.json").write_text(json.dumps(payload, ensure_ascii=False))
    log(f"작업 넣음 {jid}: {goal[:50]}")
    return jid


def handle_message(token, st, msg):
    chat = msg.get("chat") or {}
    chat_id = chat.get("id")
    text = (msg.get("text") or msg.get("caption") or "").strip()
    owner = st.get("chat_id")

    # 연결 전: 코드 확인
    if not owner:
        if text.startswith("/start"):
            parts = text.split(maxsplit=1)
            given = parts[1].strip() if len(parts) > 1 else ""
            code = access_code()
            if code and given == code:
                st["chat_id"] = chat_id
                save_state(st)
                notify.set_tg_chat(chat_id)
                send(token, chat_id,
                     "연결됐어요. 이제 여기로 시키면 맥미니가 일합니다.\n"
                     "사진이나 PDF(병원 서류 같은 것)도 그냥 보내 주세요.")
                log(f"연결됨 chat_id={chat_id}")
            else:
                send(token, chat_id,
                     "접속 코드가 필요해요. `/start <맥미니 접속코드>` 형식으로 보내 주세요.",
                     markdown=False)
        else:
            send(token, chat_id, "접속 코드가 필요해요. `/start <코드>`", markdown=False)
        return

    if chat_id != owner:
        log(f"모르는 사람 무시 chat_id={chat_id}")
        return

    if text in ("/id",):
        send(token, chat_id, f"chat id: `{chat_id}`", markdown=False)
        return
    if text in ("/help", "/start"):
        send(token, chat_id,
             "• 그냥 적으면 일을 시킵니다\n"
             "• 사진·PDF·파일을 보내면 내용을 읽고 처리합니다\n"
             "  (예: 진료비 영수증 사진 + \"실비 청구 준비해줘\")\n"
             "• /status 지금 상태")
        return
    if text == "/status":
        running = None
        try:
            running = json.loads(RUNNING.read_text()).get("job")
        except Exception:
            pass
        q = len(list(QUEUE.glob("*.json")))
        send(token, chat_id,
             f"지금 도는 작업: {running or '없음'}\n줄 서 있는 작업: {q}개")
        return

    # 첨부 수집
    files = []
    bid, bdir = inbox.new_batch()
    if msg.get("photo"):
        # 가장 큰 해상도
        ph = msg["photo"][-1]
        dest = bdir / f"photo-{ph.get('file_unique_id','')[:10]}.jpg"
        if download(token, ph["file_id"], dest):
            files.append(str(dest))
    if msg.get("document"):
        doc = msg["document"]
        name = doc.get("file_name") or f"document-{doc.get('file_unique_id','')[:8]}"
        dest = bdir / inbox.safe_name(name)
        if download(token, doc["file_id"], dest):
            files.append(str(dest))
    if not files:
        try:
            if bdir.exists() and not any(bdir.iterdir()):
                bdir.rmdir()
        except Exception:
            pass

    if not text and not files:
        send(token, chat_id, "글이나 파일을 보내 주세요.")
        return

    # 사람 차례(캡차·보안문자·인증)로 멈춰 있으면, 이 답을 그 작업에 넣고
    # 바로 이어서 진행한다. 새 일로 보내면 멈춰 있던 작업이 사라진다.
    if not files:
        w = _waiting_handoff()
        if w and text and text.strip().lower() not in (
                "그만", "취소", "중지", "멈춰", "멈춰줘", "스탑", "stop"):
            HANDOFF.mkdir(parents=True, exist_ok=True)
            (HANDOFF / "choice.txt").write_text(text.strip(), encoding="utf-8")
            (HANDOFF / "done").write_text("1")
            for ff in HANDOFF.glob("req-*.json"):
                try:
                    ff.unlink()
                except Exception:
                    pass
            moved = _resume_handoff()
            send(token, chat_id, "답을 받았어요. 이어서 진행합니다.")
            log(f"텔레그램 답장으로 재개 {moved}")
            return

    goal = text or "이 첨부를 읽고 무엇인지 알려줘."
    if files:
        goal += inbox.describe(files)
        name = Path(files[0]).name
        title = (text[:20] + " · " if text else "") + name
    else:
        title = text[:24]

    # 접수 표시는 큐 실행기가 '진행 중' 말풍선으로 대신 띄운다(두 개 뜨면 시끄럽다).
    enqueue(goal, title, reply_chat=chat_id, images=files or None)


def main():
    st = load_state()
    log("텔레그램 다리 시작")
    backoff = 2
    while True:
        token = notify.tg_token()
        if not token:
            time.sleep(20)
            continue
        try:
            r = call(token, "getUpdates", offset=st.get("offset", 0) or None,
                     timeout=50, allowed_updates=["message"])
            if not r.get("ok"):
                # 네트워크가 잠깐 끊긴 것은 바로 다시 붙는다(오래 기다리지 않는다)
                time.sleep(1 if r.get("_transient") else backoff)
                backoff = min(backoff * 2, 60)
                continue
            backoff = 2
            for u in r.get("result", []):
                st["offset"] = u.get("update_id", 0) + 1
                save_state(st)
                m = u.get("message")
                if m:
                    try:
                        handle_message(token, st, m)
                    except Exception as e:
                        log(f"메시지 처리 오류: {type(e).__name__}: {e}")
        except (httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError) as e:
            _quiet_log("loop-"+type(e).__name__, f"루프 일시 오류(재시도): {type(e).__name__}")
            time.sleep(2)
        except Exception as e:
            log(f"루프 오류: {type(e).__name__}: {e}")
            time.sleep(3)


if __name__ == "__main__":
    import os as _o, sys as _s
    if _o.environ.get("MACCLE_CANARY_MODE") == "1":
        _s.stderr.write("canary mode: 백그라운드 워커는 실행하지 않습니다\n")
        _s.exit(0)
    main()
