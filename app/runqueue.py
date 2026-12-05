#!/usr/bin/env python3
"""작업 큐 실행기 v4 — 사람 입력 대기 상태를 잃지 않고, 죽은 작업을 붙잡아 둔다.

v3 대비 추가:
- 실행 중 표시(state/running.json)와 심박(heartbeat)을 남긴다. 웹은 이걸 보고
  "작업 중"이 실제로 살아 있는지 판단한다.
- 사용자가 취소하면(cancel.json) 다음 단계에서 스스로 멈춘다.
- 작업이 예외로 죽어도 큐 파일을 남기지 않고, 실패를 대화에 남긴다.
"""
import contextlib
import io
import json
import os
import signal
import sys
import time
import traceback
from pathlib import Path

import os as _os
# 인스턴스마다 데이터 자리가 다르다(게스트는 AGENT_HOME 을 따로 받는다).
import paths as _paths
import config as _cfg
AGENT = _paths.HOME
QUEUE = AGENT / "queue"
DONE = AGENT / "done"
WAITING = AGENT / "waiting"
OUT = AGENT / "out"
STATE = AGENT / "state"
# 블루-그린: 항상 '지금 이 파일이 있는 슬롯'의 모듈을 쓴다.
# AGENT/"app" 은 ~/agent/app(공유) 고정이라 슬롯과 어긋났다.
APP = Path(__file__).resolve().parent
RUNNING = STATE / "running.json"
AUTO_JOB = [False]   # 지금 도는 작업이 예약·선제 작업인지
CANCEL = STATE / "cancel.json"

# 텔레그램 진행 표시에 쓸 도구 이름 (영문이 그대로 보이면 무슨 일인지 모른다)
BROWSER_USED = [False]

STEP_LABEL = {
    "goto": "페이지 여는 중",
    "click": "누르는 중",
    "type": "입력하는 중",
    "read": "내용 읽는 중",
    "scroll": "화면 내리는 중",
    "back": "뒤로 가는 중",
    "login_with_saved": "저장된 로그인으로 들어가는 중",
    "need_login": "로그인 정보가 필요해요",
    "ask_human": "사람 확인이 필요해요",
    "remember": "기억에 적는 중",
    "add_schedule": "예약 거는 중",
    "add_watch": "감시 거는 중",
    "add_goal": "목표 등록하는 중",
    "finish": "정리하는 중",
}

sys.path.insert(0, str(APP))
import agent  # noqa: E402
import store  # noqa: E402
try:
    import notify  # noqa: E402
except Exception:
    notify = None


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def job_events_read(job_id):
    f = OUT / f"events-{job_id}.jsonl"
    out = []
    if f.exists():
        for ln in f.read_text().splitlines():
            try:
                out.append(json.loads(ln).get("kind"))
            except Exception:
                pass
    return out


# 화면을 실제로 건드리는 도구들. 이걸 한 번이라도 써야 미리보기를 띄운다.
BROWSER_TOOLS = {"goto", "click", "type", "click_xy", "read", "scroll", "back"}


def beat(job_id, step=None, note="", browser=None):
    """실행 중 표시를 갱신한다. 웹은 이 파일의 ts 를 보고 살아 있는지 판단."""
    try:
        d = {"job": job_id, "pid": os.getpid(), "ts": time.time(),
             "auto": AUTO_JOB[0], "browser": BROWSER_USED[0]}
        if step is not None:
            d["step"] = step
        if note:
            d["note"] = note
        if browser is not None:
            d["browser"] = bool(browser)
        RUNNING.write_text(json.dumps(d, ensure_ascii=False))
    except Exception:
        pass


def clear_running(job_id=None):
    try:
        if RUNNING.exists():
            d = json.loads(RUNNING.read_text())
            if job_id is None or d.get("job") == job_id:
                RUNNING.unlink()
    except Exception:
        pass


def cancelled(job_id):
    try:
        if not CANCEL.exists():
            return False
        d = json.loads(CANCEL.read_text())
        return d.get("job") == job_id
    except Exception:
        return False


def _origin_label(data):
    """대화에 붙는 라벨. 예약·브리핑·감시를 구분해 '먼저 알림'만 남발하지 않는다."""
    if data.get("scheduled"):
        return "예약"
    title = (data.get("title") or "")
    if "브리핑" in title or data.get("digest"):
        return "아침 브리핑"
    if "감시" in title or data.get("watch"):
        return "변화 감지"
    return "먼저 알림"


def _deploy_busy():
    """배포가 진행 중이면 True. 배포 중에는 작업을 재개하지 않는다.

    cutover 가 서비스를 재시작하면 큐 작업이 같은 파일로 '재개'되는데,
    그때 SOP 를 처음부터 다시 하면 또 배포를 걸어 무한 루프가 됐다(2026-12-05).
    """
    try:
        if (AGENT / "deploy" / "deploy.lock").exists():
            return True
        st = AGENT / "deploy" / "status.json"
        if st.exists():
            d = json.loads(st.read_text())
            if d.get("phase") not in (None, "done", "rolled_back"):
                return True
    except Exception:
        pass
    return False


def _already_deployed(data):
    """이 작업이 이미 배포를 끝냈는지. 재개된 셀프 업데이트 작업의 재실행을 막는다."""
    try:
        if not data.get("self_update"):
            return False
        st = AGENT / "deploy" / "status.json"
        if not st.exists():
            return False
        d = json.loads(st.read_text())
        # 이 작업이 시작된 뒤에 배포가 'done' 으로 끝났으면 이미 목적을 이뤘다.
        started = float(data.get("created") or 0)
        if d.get("phase") == "done" and float(d.get("at") or 0) >= started > 0:
            return True
    except Exception:
        pass
    return False


def run_job(job_path: Path):
    data = json.loads(job_path.read_text())
    job_id = data.get("id") or job_path.stem

    # 재개 루프 가드: 배포 중이거나 이미 끝난 셀프 업데이트는 다시 돌리지 않는다.
    if data.get("resume"):
        if _deploy_busy():
            log(f"배포 진행 중 — 재개 보류 {job_id} (다음 주기에 다시 확인)")
            return
        if _already_deployed(data):
            log(f"이미 배포 완료된 작업 — 재개 취소 {job_id}")
            try:
                store.update_message(job_id, "이미 반영이 끝났어요.")
            except Exception:
                pass
            try:
                job_path.rename(DONE / job_path.name)
            except Exception:
                pass
            return
    goal = data["goal"]
    model = data.get("model") or _cfg.model_main()
    steps = int(data.get("max_steps", 22))
    resume = bool(data.get("resume"))
    ev = OUT / f"events-{job_id}.jsonl"

    stopping = {"v": False}

    # 텔레그램에서 시킨 일이면 '진행 중' 말풍선 하나를 띄워 두고 단계마다 고쳐 쓴다.
    # (답만 보내면 몇십 초 동안 아무 반응이 없어 '안 되나?' 싶다)
    tg_chat = data.get("reply_telegram")
    tg_msg = {"id": None, "last": 0.0}
    if tg_chat and notify:
        try:
            tg_msg["id"] = notify.telegram_send_id(
                f"⏳ 맡았어요. 하고 있어요.\n{data.get('title') or goal[:40]}", chat_id=tg_chat)
        except Exception:
            pass

    STEPS = []   # 이 작업에서 화면에 보일 단계들

    def emit(e):
        # 취소 요청이 들어왔으면 다음 단계에서 멈춘다(한 번만)
        if not stopping["v"] and cancelled(job_id):
            stopping["v"] = True
            raise agent.Paused("cancel", {"cancelled": True})
        try:
            with ev.open("a") as fh:
                fh.write(json.dumps(e, ensure_ascii=False) + "\n")
        except Exception:
            pass
        beat(job_id, note=(e.get("tool") or e.get("kind") or ""))
        # 진행 카드의 단계 목록을 서버에 남긴다(새로고침해도 사라지지 않게)
        if e.get("kind") == "step":
            # 브라우저를 실제로 만졌을 때만 화면 미리보기를 띄운다.
            # 계산·기억 같은 일에까지 크롬 화면이 뜨면 사용자는 '뭘 보고 있나' 싶다.
            if (e.get("tool") or "") in BROWSER_TOOLS:
                BROWSER_USED[0] = True
                beat(job_id, browser=True)
            STEPS.append({"kind": "step", "tool": e.get("tool"), "args": e.get("args") or {},
                          "label": e.get("label") or "", "n": e.get("n")})
            try:
                store.save_steps(job_id, STEPS)
            except Exception:
                pass
        # 텔레그램 진행 표시 — 단계가 바뀔 때만, 3초에 한 번까지
        try:
            if tg_chat and notify and tg_msg["id"] and e.get("kind") == "step":
                now = time.time()
                if now - tg_msg["last"] >= 3:
                    tg_msg["last"] = now
                    label = STEP_LABEL.get(e.get("tool"), e.get("tool") or "")
                    n = e.get("n")
                    notify.telegram_edit(
                        tg_msg["id"],
                        f"⏳ 하고 있어요 ({n}단계)\n{label}\n{data.get('title') or ''}",
                        chat_id=tg_chat)
        except Exception:
            pass

    BROWSER_USED[0] = False
    log(f"작업 {'재개' if resume else '시작'} {job_id}: {goal[:50]}")
    emit({"kind": "start", "goal": goal, "resume": resume})
    beat(job_id, 0, "시작")

    thread = data.get("thread") or "main"
    auto_job = bool(data.get("scheduled") or data.get("proactive"))
    # 예약·선제 작업은 대화 기록을 붙이지 않는다(매 30분 도는 예약이 대화 전체를
    # 매번 실어 보내 토큰을 태웠다). 일반 대화도 최근 6줄·줄당 250자로 줄인다.
    if auto_job:
        hist = ""
    else:
        hist = store.history_text(6, thread=thread)
        if hist:
            hist = "\n".join(line[:250] for line in hist.split("\n"))
    full_goal = goal + ("\n\n[앞선 대화]\n" + hist if hist else "")
    AUTO_JOB[0] = auto_job
    if not resume and not auto_job:
        store.ensure_progress_message(job_id, "생각 중…", data.get("title", ""),
                                      thread=thread, model=model)

    answer = None
    paused = None
    buf = io.StringIO()
    imgs = data.get("images") or []
    try:
        with contextlib.redirect_stdout(buf):
            answer = agent.run(full_goal, model, steps, progress=emit,
                               job_id=job_id, resume=resume, images=imgs)
    except agent.Paused as p:
        paused = p
    except Exception as e:
        err_text = f"{type(e).__name__}: {e}"
        emit({"kind": "log", "text": f"오류: {err_text}"})
        log("예외:\n" + traceback.format_exc())
        # 진행 카드가 '작업 중'으로 남지 않게, 오류를 사용자 말로 남긴다
        if "429" in err_text or "ResourceExhausted" in err_text:
            fail_msg = "요청이 잠깐 몰려 답을 받지 못했어요. 조금 뒤에 다시 시켜 주세요."
        elif "Gemini" in err_text:
            code = ""
            for tok in err_text.replace(":", " ").split():
                if tok.isdigit() and len(tok) == 3:
                    code = tok
                    break
            fail_msg = ("답을 만드는 쪽에서 오류가 났어요" +
                        (f" (코드 {code})" if code else "") +
                        ". 다시 시도해 주세요.")
        else:
            fail_msg = ("작업 중 문제가 생겨 멈췄어요. 다시 시도해 주세요.\n\n"
                        + err_text[:120])
        answer = fail_msg

    if paused:
        if paused.kind == "cancel" or (paused.payload or {}).get("cancelled"):
            msg = "요청하신 대로 작업을 멈췄어요."
            # 취소 표시를 먼저 지워야 아래 emit 이 다시 멈추지 않는다
            try:
                CANCEL.unlink()
            except Exception:
                pass
            stopping["v"] = True
            store.update_message(job_id, msg)
            emit({"kind": "done", "answer": msg, "cancelled": True, "model": model})
            clear_running(job_id)
            agent.clear_state(job_id)
            job_path.unlink(missing_ok=True)
            log(f"취소 완료 {job_id}")
            return
        info = {"id": job_id, "goal": goal, "model": model, "max_steps": steps,
                "kind": paused.kind, "resume": True}
        info.update(paused.payload or {})
        (WAITING / f"{job_id}.json").write_text(json.dumps(info, ensure_ascii=False))
        store.set_message_text(job_id, "사람의 입력을 기다리고 있어요.")
        # 화면을 안 보고 있어도 알 수 있게 알림을 띄운다
        if notify and not auto_job:
            try:
                kind = "로그인 정보가 필요해요" if paused.kind == "need_login" else "사람이 필요해요"
                notify.notify("맥클", (paused.payload or {}).get("reason") or kind)
            except Exception:
                pass
        if tg_chat and notify:
            try:
                reason = (paused.payload or {}).get("reason") or "사람의 확인이 필요해요"
                notify.telegram(
                    f"잠깐 멈췄어요: {reason}\n"
                    "맥클 웹 콘솔에서 마저 처리해 주시면 이어서 할게요.",
                    chat_id=tg_chat)
            except Exception:
                pass
        clear_running(job_id)
        log(f"대기로 전환 {job_id} ({paused.kind})")
        job_path.unlink(missing_ok=True)
        return

    raw = buf.getvalue()
    if not answer:
        if "=== 완료 ===" in raw:
            answer = raw.split("=== 완료 ===")[-1].strip()
        else:
            tail = [l for l in raw.splitlines() if l.strip()][-8:]
            answer = "⚠️ 작업을 끝내지 못했어요.\n\n" + "\n".join(tail)
    # 실패 안내에 원시 예외 문자열이 섞여 있으면 사람 말로 줄인다
    if "RuntimeError" in answer or "Traceback" in answer:
        head = answer.split("RuntimeError")[0].split("Traceback")[0].strip()
        answer = head or "작업을 끝내지 못했어요. 다시 시도해 주세요."

    auto = auto_job
    if auto:
        # 사용자가 시킨 게 아니라 알아서 한 일 → 안 읽음 표시를 남긴다
        store.append_message("assistant", answer, thread=thread,
                             job=job_id, unread=True, model=model,
                             origin=_origin_label(data),
                             title=data.get("title", ""))
        try:
            agent.clear_state(job_id)
        except Exception:
            pass
        # 화면을 안 보고 있어도 알 수 있게 macOS 알림을 띄운다
        if notify:
            try:
                head = (data.get("title") or ("예약" if data.get("scheduled") else "먼저 알림"))
                notify.notify(head, answer)
            except Exception:
                pass
    else:
        store.update_message(job_id, answer, model=model,
                             nxt=(agent.LAST_NEXT[0] if hasattr(agent, "LAST_NEXT") else ""))
        store.touch_thread(thread)

    # 텔레그램에서 시킨 일이면 그 대화로 답을 돌려준다
    if tg_chat and notify:
        try:
            nxt = agent.LAST_NEXT[0] if hasattr(agent, "LAST_NEXT") else ""
            body = answer + (("\n\n다음: " + nxt) if nxt else "")
            # 진행 말풍선을 답으로 바꿔 쓴다(없으면 새로 보낸다)
            if not (tg_msg["id"] and notify.telegram_edit(tg_msg["id"], body, chat_id=tg_chat)):
                notify.telegram(body, chat_id=tg_chat)
        except Exception:
            pass
    if "done" not in job_events_read(job_id):
        emit({"kind": "done", "answer": answer, "auto": auto, "model": model})
    clear_running(job_id)
    log(f"작업 끝 {job_id}")
    job_path.rename(DONE / job_path.name)


def recover_orphans():
    """이전 실행이 남긴 흔적을 정리한다. 실행 중 표시가 죽어 있으면 지운다."""
    try:
        if RUNNING.exists():
            d = json.loads(RUNNING.read_text())
            pid = d.get("pid")
            alive = False
            if pid:
                try:
                    os.kill(pid, 0)
                    alive = True
                except OSError:
                    alive = False
            if not alive:
                job = d.get("job")
                log(f"죽은 실행 표시 정리: {job}")
                clear_running()
                if job:
                    # 큐 파일이 남아 있으면 곧 이어서 다시 한다. 그때는 "멈췄어요"라고
                    # 겁먹게 하지 말고 이어서 한다고 알린다.
                    if (QUEUE / f"{job}.json").exists():
                        store.set_message_text(job, "작업이 잠깐 끊겨 이어서 하고 있어요.")
                    else:
                        store.update_message(
                            job, "⚠️ 작업이 중간에 멈췄어요. 다시 시켜 주세요.")
    except Exception:
        pass
    # 오래된 취소 표시 정리
    try:
        if CANCEL.exists():
            d = json.loads(CANCEL.read_text())
            if time.time() - d.get("ts", 0) > 600:
                CANCEL.unlink()
    except Exception:
        pass


def main():
    for d in (QUEUE, DONE, OUT, WAITING, STATE):
        d.mkdir(parents=True, exist_ok=True)
    log("큐 실행기 v4 시작")
    recover_orphans()

    def on_term(signum, frame):
        log(f"신호 {signum} — 실행 표시 정리하고 종료")
        clear_running()
        sys.exit(0)

    signal.signal(signal.SIGTERM, on_term)
    signal.signal(signal.SIGINT, on_term)

    while True:
        try:
            jobs = sorted(p for p in QUEUE.glob("*.json") if not p.name.startswith("."))
            if not jobs:
                if int(time.time()) % 60 < 2:
                    recover_orphans()
                time.sleep(2)
                continue
            for job in jobs:
                try:
                    run_job(job)
                except Exception as e:
                    log(f"실패 {job.name}: {e}")
                    clear_running()
                    try:
                        job.rename(DONE / job.name)
                    except Exception:
                        pass
        except Exception:
            log("큐 루프 예외:\n" + traceback.format_exc())
            time.sleep(3)


if __name__ == "__main__":
    import os as _o, sys as _s
    if _o.environ.get("MACCLE_CANARY_MODE") == "1":
        _s.stderr.write("canary mode: 백그라운드 워커는 실행하지 않습니다\n")
        _s.exit(0)
    main()
