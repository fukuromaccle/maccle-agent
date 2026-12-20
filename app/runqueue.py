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
CUR_MODEL = [""]     # 지금 도는 작업의 모델(예약별 지정 가능)
CUR_TITLE = [""]     # 지금 도는 작업의 제목(진행 카드에 보인다)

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


# ── 예약 연속 실패 → 자동으로 꺼 둔다 (OpenBot 의 routine 연속 실패 정지에서,) ──
SCHED_DIR = AGENT / "schedules"
SCHED_FAIL_LIMIT = 5


def _note_activity(job_id, status, data, model, elapsed, steps=0, note=""):
    """작업 활동 기록. 어떤 이유로 실패해도 본 작업에는 영향 없다."""
    try:
        import activity as _act
        _act.note(job_id, status,
                  title=(data or {}).get("title") or "",
                  goal=(data or {}).get("goal") or "",
                  caller="scheduled" if (data or {}).get("scheduled") else
                         ("proactive" if (data or {}).get("proactive") else "chat"),
                  model=model or "", thread=(data or {}).get("thread") or "",
                  elapsed=elapsed, steps=steps, note=note)
    except Exception:
        pass


def _note_schedule_outcome(sid, failed):
    """예약 실행 결과를 예약 파일에 적는다.

    실패면 fail_count 를 올리고, 5회 연속이면 enabled=false 로 꺼 둔다.
    성공하면 fail_count 를 0 으로 되돌린다.
    돌려주는 값: 사용자 답에 덧붙일 한 줄(없으면 "").
    """
    if not sid:
        return ""
    p = SCHED_DIR / f"{sid}.json"
    try:
        if not p.exists():
            return ""
        job = json.loads(p.read_text())
    except Exception:
        return ""
    if failed:
        n = int(job.get("fail_count") or 0) + 1
        job["fail_count"] = n
        job["last_fail"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        if n >= SCHED_FAIL_LIMIT and job.get("enabled", True):
            job["enabled"] = False
            job["enabled_off_reason"] = "연속 실패 %d회 (%s)" % (n, job["last_fail"])
            p.write_text(json.dumps(job, ensure_ascii=False, indent=2))
            log(f"예약 연속 실패 {n}회 → 꺼 둠: {sid}")
            return ("이 예약은 %d번 연속 실패해서 꺼 두었어요. "
                    "다시 하려면 예약을 새로 걸어 주세요." % n)
        p.write_text(json.dumps(job, ensure_ascii=False, indent=2))
        return ("(이 예약 실패 %d/%d회 — %d회 연속이면 꺼져요)" % (n, SCHED_FAIL_LIMIT, SCHED_FAIL_LIMIT)) if n >= 2 else ""
    if job.get("fail_count"):
        job["fail_count"] = 0
        job.pop("last_fail", None)
        p.write_text(json.dumps(job, ensure_ascii=False, indent=2))
    return ""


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
        # 이 작업이 실제로 도는 모델. 예약은 대화 모델과 다를 수 있어서
        # 헤더 배지가 설정값이 아니라 이 값을 보여 줘야 맞다.
        if CUR_MODEL[0]:
            d["model"] = CUR_MODEL[0]
        if CUR_TITLE[0]:
            d["title"] = CUR_TITLE[0]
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
    그때 SOP 를 처음부터 다시 하면 또 배포를 걸어 무한 루프가 됐다().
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


JOB_TIME_LIMIT = 1800   # 한 작업이 도는 최대 시간(초). OpenBot 의 turn timeout 차용,


class JobTimeLimit(Exception):
    pass


def _on_alarm(signum, frame):
    raise JobTimeLimit("작업 시간 상한 초과")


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
    # 작업 전체 시간 상한. 매달린 작업 하나가 큐를 통째로 막지 않게 한다.
    _prev_alarm = None
    try:
        _prev_alarm = signal.signal(signal.SIGALRM, _on_alarm)
        signal.alarm(JOB_TIME_LIMIT)
    except Exception:
        _prev_alarm = None
    goal = data["goal"]
    # resume 은 라우팅 판정에 쓰이므로 반드시 먼저 읽는다.
    # (사고: 아래에서 정의해 놓고 위에서 쓰는 바람에 NameError 가 나서
    #  라우팅이 통째로 건너뛰어지고 모든 작업이 main 으로 떨어졌다. 로그도 안 남았다.)
    steps = int(data.get("max_steps", 22))
    resume = bool(data.get("resume"))
    # auto 모드면 목표 문장을 0ms 규칙으로 보고 로컬/API 를 고른다.
    # 판단이 필요한 일은 전부 API 로 보내고, 확실히 가벼운 일만 로컬로 보낸다.
    _engine = _cfg.engine_dict() if hasattr(_cfg, "engine_dict") else {}
    _route_reason = ""
    _route_tier = ""          # 로그·추적용. 답 말풍선에도 남긴다.
    _pure_text = False        # nano 중 '도구 없이 답하는 순수 텍스트'인가
    model = data.get("model") or ""
    if not model:
        if (_engine.get("mode") or "").lower() == "auto":
            try:
                import router as _router
                # 직전 어시스턴트 계층을 물려받기 위해 (계층, 경과초)를 읽는다.
                try:
                    _prev_tier, _prev_age = store.last_assistant_tier(
                        thread=data.get("thread") or "main")
                except Exception:
                    _prev_tier, _prev_age = None, None
                _m, _route_reason = _router.decide(
                    goal, has_files=bool(data.get("images")), engine=_engine,
                    resume=resume, prev_tier=_prev_tier, prev_age=_prev_age)
                _route_tier = _m
                # 5계층: local / nano / lite / main / pro
                if _m == "local":
                    model = _cfg.model_local()
                elif _m == "nano":
                    model = _cfg.model_nano()
                    # 순수 텍스트(산수·번역·주어진 글 요약)는 도구를 묶지 않는다.
                    #   검색 없이 지어내는 환각을 막는다.
                    _pure_text = (_route_reason == "pure_text")
                elif _m == "lite":
                    model = _cfg.model_lite()
                elif _m == "pro":
                    model = _cfg.model_pro()
                else:  # 'main' 또는 옛 이름 'api'
                    model = _engine.get("apiModel") or _cfg.model_main()
                log(f"라우팅 {job_id}: {_m} ({_route_reason}) → {model}"
                    + (" [도구 없이]" if _pure_text else ""))
            except Exception as e:
                # 라우팅이 죽으면 전부 main 으로 떨어진다. 그 사실이 조용히
                # 묻히면 "왜 비싼 모델을 썼지?"를 영영 못 찾는다.
                log(f"라우팅 실패 {job_id}: {type(e).__name__}: {e} → main")
                model = _cfg.model_main()
                _route_tier = "main"
                _route_reason = "route_error:" + type(e).__name__
        else:
            model = _cfg.model_main()
            _route_tier = "main"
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
    # 요청 접수 → 답까지 얼마나 걸렸는지 재려고 접수 시각을 잡아 둔다.
    # 웹이 payload 에 created 를 넣어 주면 그것을 쓰고, 없으면 지금.
    try:
        T0 = float(data.get("created") or time.time())
    except Exception:
        T0 = time.time()

    def emit(e):
        # agent 가 직접 emit("done", ...) 하는 경로가 있어서, 그 이벤트에는
        # model·elapsed 가 없다. 화면은 첫 done 에서 스트림을 닫으므로
        # 그대로 두면 '답은 뜨는데 모델명·시간이 안 보이고 새로고침해야 나오는'
        # 증상이 된다(신고). 여기 한 곳에서 채워 준다.
        if isinstance(e, dict) and e.get("kind") == "done":
            try:
                if not e.get("model"):
                    e["model"] = model
                # 어느 계층으로 골랐는지도 함께 보낸다. 화면이 '나노'처럼
                # 계층 이름을 붙여 보여 줄 수 있다(신고: lite 로
                # 답했는데 화면엔 그냥 'Gemini' 로만 떠서 구분이 안 됐다).
                if not e.get("tier"):
                    e["tier"] = _route_tier
                if not e.get("reason"):
                    e["reason"] = _route_reason
            except NameError:
                pass
            if e.get("elapsed") is None:
                e["elapsed"] = round(max(0.0, time.time() - T0), 1)
            if not e.get("next"):
                try:
                    e["next"] = agent.LAST_NEXT[0] if hasattr(agent, "LAST_NEXT") else ""
                except Exception:
                    pass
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

    CUR_MODEL[0] = model
    CUR_TITLE[0] = (data.get("title") or "").strip()
    thread = data.get("thread") or "main"
    # '지금 실행'은 예약이지만 사람이 방금 시킨 일이라 대화에 내 말풍선으로 남긴다.
    manual = bool(data.get("manual"))
    auto_job = bool(data.get("scheduled") or data.get("proactive")) and not manual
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
    if manual and not resume:
        # 예약 탭에서 누른 '지금 실행'도 내가 시킨 말로 남긴다.
        # 웹이 누른 즉시 이미 남겼으면 두 번 쓰지 않는다.
        try:
            said = "「%s」 예약을 지금 실행해 주세요." % (data.get("title") or goal[:20])
            if not store.recent_user_said(said):
                store.append_message("user", said, thread=thread)
        except Exception:
            pass
    if not resume and not auto_job:
        store.ensure_progress_message(job_id, "생각 중…", data.get("title", ""),
                                      thread=thread, model=model, started=T0)

    answer = None
    paused = None
    job_failed = False
    buf = io.StringIO()
    imgs = data.get("images") or []
    try:
        with contextlib.redirect_stdout(buf):
            answer = agent.run(full_goal, model, steps, progress=emit,
                               job_id=job_id, resume=resume, images=imgs,
                               route_tier=_route_tier, route_reason=_route_reason,
                               pure_text=_pure_text,
                               caller=("scheduled" if auto_job else "chat"),
                               resume_note=data.get("resume_note") or "")
    except agent.Paused as p:
        paused = p
    except getattr(agent, "Escalate", ()) as esc:
        # 로컬 모델로 감당이 안 되는 일 → 같은 목표를 API 모델로 새로 시작한다.
        _why = getattr(esc, "reason", "로컬 한계")
        emit({"kind": "log", "text": "로컬로는 어려워 API로 넘깁니다: " + str(_why)[:60]})
        try:
            _api = _engine.get("apiModel") or _cfg.model_main()
            _nid = time.strftime("%H%M%S") + "-" + str(int(time.time() * 1000) % 10000)
            _p = {"id": _nid, "goal": goal, "model": _api,
                  "max_steps": steps, "thread": data.get("thread") or "main"}
            # 예약·선제 작업이 에스컬레이션으로 이어져도 성격과 알림 경로를 잃지 않게
            # 그대로 넘긴다. (안 넘기면 새 작업이 일반 대화로 처리돼 알림이 안 간다)
            for _k in ("scheduled", "proactive", "manual", "title", "notify_via"):
                if _k in data:
                    _p[_k] = data[_k]
            if data.get("reply_telegram"):
                _p["reply_telegram"] = data["reply_telegram"]
            if data.get("images"):
                _p["images"] = data["images"]
            (QUEUE / f"{_nid}.json").write_text(json.dumps(_p, ensure_ascii=False))
            log(f"로컬→API 에스컬레이션 {job_id} → {_nid} ({_why})")
            store.update_message(job_id, "더 정확한 판단이 필요해 API 모델로 이어서 합니다.")
            # 화면이 옛 작업 카드에 묶이지 않고 새 작업으로 바로 넘어가게 알린다
            try:
                emit({"kind": "switch", "job": _nid, "title": data.get("title") or ""})
            except Exception:
                pass
        except Exception:
            log("에스컬레이션 실패:\n" + traceback.format_exc())
        try:
            agent.clear_state(job_id)
        except Exception:
            pass
        try: signal.alarm(0)
        except Exception: pass
        clear_running(job_id)
        try:
            job_path.rename(DONE / job_path.name)
        except Exception:
            pass
        return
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
        elif "TargetClosedError" in err_text or "has been closed" in err_text:
            fail_msg = ("브라우저 탭이 닫혀서 하던 일이 끊겼어요. 다시 시키면 이어서 할게요.")
        elif "JobTimeLimit" in err_text or "시간 상한" in err_text:
            fail_msg = ("작업이 너무 오래 걸려 멈췄어요. 다시 시도해 주세요.")
        elif "Timeout" in err_text or "timeout" in err_text:
            fail_msg = ("사이트가 응답을 늦게 해서 기다리다 멈췄어요. 다시 시도해 주세요.")
        elif "login" in err_text.lower() or "로그인" in err_text:
            fail_msg = ("로그인이 풀려서 멈췄어요. 화면에 뜨는 로그인 카드에서 다시 로그인해 주세요.")
        else:
            # 스택트레이스를 사용자에게 그대로 보여 주지 않는다.
            # 에 대화창에 Traceback 이 그대로 찍혀 나왔다.
            first = (err_text.strip().splitlines() or [""])[-1][:100]
            fail_msg = ("작업 중 문제가 생겨 멈췄어요. 다시 시도해 주세요.")
            if first and "Error" not in first and len(first) < 80:
                fail_msg += f"\n\n({first})"
        answer = fail_msg
        job_failed = True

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
            try: signal.alarm(0)
            except Exception: pass
            _note_activity(job_id, "cancelled", data, model,
                           max(0.0, time.time() - T0), len(STEPS))
            job_path.unlink(missing_ok=True)
            log(f"취소 완료 {job_id}")
            return
        info = {"id": job_id, "goal": goal, "model": model, "max_steps": steps,
                "kind": paused.kind, "resume": True}
        info.update(paused.payload or {})
        (WAITING / f"{job_id}.json").write_text(json.dumps(info, ensure_ascii=False))
        _tk = (paused.kind == "takeover")
        store.set_message_text(job_id, "브라우저를 직접 조작하는 중이에요." if _tk
                               else "사람의 입력을 기다리고 있어요.")
        # 화면을 안 보고 있어도 알 수 있게 알림을 띄운다 (직접 조작은 스스로 누른 것이라 조용히)
        if notify and not auto_job and not _tk:
            try:
                kind = "로그인 정보가 필요해요" if paused.kind == "need_login" else "사람이 필요해요"
                notify.notify("맥클", (paused.payload or {}).get("reason") or kind)
            except Exception:
                pass
        # 예약이 사람 입력을 기다리며 멈춰도 조용히 끝나지 않게 알린다.
        # 계속 멈추면 그 예약의 실패 카운트를 올려 5회에서 자동으로 꺼지게 한다.
        if auto_job and data.get("scheduled"):
            try:
                _why = (paused.payload or {}).get("reason") or "사람의 확인이 필요해요"
                _head = (data.get("title") or "예약") + " · 사람 필요"
                if notify:
                    notify.notify(_head, "예약이 멈췄어요: " + _why,
                                  via=data.get("notify_via") or "")
            except Exception:
                pass
            try:
                _note_schedule_outcome(data.get("scheduled"), True)
            except Exception:
                pass
        if tg_chat and notify and not _tk:
            try:
                reason = (paused.payload or {}).get("reason") or "사람의 확인이 필요해요"
                notify.telegram(
                    f"잠깐 멈췄어요: {reason}\n"
                    "맥클 웹 콘솔에서 마저 처리해 주시면 이어서 할게요.",
                    chat_id=tg_chat)
            except Exception:
                pass
        try: signal.alarm(0)
        except Exception: pass
        clear_running(job_id)
        _note_activity(job_id, "waiting", data, model,
                       max(0.0, time.time() - T0), len(STEPS), note=paused.kind)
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
            job_failed = True
    # 답에 한자가 섞여 나오면 걷어 낸다(신고: 로컬 모델이 '预计' 등 중국어를 섞음)
    try:
        _ans2, _changed = agent.clean_hanja(answer)
        if _changed:
            log(f"답의 한자 제거 {job_id}")
            answer = _ans2
    except Exception:
        pass
    # 실패 안내에 원시 예외 문자열이 섞여 있으면 사람 말로 줄인다
    if "RuntimeError" in answer or "Traceback" in answer:
        head = answer.split("RuntimeError")[0].split("Traceback")[0].strip()
        answer = head or "작업을 끝내지 못했어요. 다시 시도해 주세요."

    # 예약이 실패하면 그 예약에 실패 횟수를 적는다. 연속 5번 실패하면 스스로 꺼 두고
    # 사용자에게 알린다(OpenBot 의 routine 자동 정지에서 가져온 규칙,).
    if data.get("scheduled") and auto_job and not paused:
        try:
            _note = _note_schedule_outcome(data.get("scheduled"), job_failed)
            if _note:
                answer = answer + "\n\n" + _note
        except Exception:
            log("예약 결과 기록 실패:\n" + traceback.format_exc())

    auto = auto_job
    if auto:
        # 사용자가 시킨 게 아니라 알아서 한 일 → 안 읽음 표시를 남긴다
        store.append_message("assistant", answer, thread=thread,
                             job=job_id, unread=True, done=True, model=model,
                             origin=_origin_label(data),
                             elapsed=max(0.0, time.time() - T0),
                             title=data.get("title", ""),
                             route_tier=_route_tier, route_reason=_route_reason)
        try:
            agent.clear_state(job_id)
        except Exception:
            pass
        # 화면을 안 보고 있어도 알 수 있게 macOS 알림을 띄운다
        if notify:
            try:
                head = (data.get("title") or ("예약" if data.get("scheduled") else "먼저 알림"))
                # 스케줄이 정한 경로로 보낸다("line" 이면 라인만).
                notify.notify(head, answer, via=data.get("notify_via") or "")
            except Exception:
                pass
    else:
        store.update_message(job_id, answer, model=model,
                             nxt=(agent.LAST_NEXT[0] if hasattr(agent, "LAST_NEXT") else ""),
                             elapsed=max(0.0, time.time() - T0),
                             route_tier=_route_tier, route_reason=_route_reason)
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
    # agent 가 이미 done 을 남겼더라도, 저장된 답(nxt 포함)과 값이 다를 수 있어
    # 마지막에 한 번 더 남긴다. 화면은 첫 done 에서 닫히므로 값은 위 emit 에서
    # 채워진 것이 쓰인다. 여기 것은 새로고침·기록용으로 남는다.
    emit({"kind": "done", "answer": answer, "auto": auto, "model": model,
          "elapsed": round(max(0.0, time.time() - T0), 1),
          "next": (agent.LAST_NEXT[0] if hasattr(agent, "LAST_NEXT") else "")})

    # 대화가 하나 끝났다고 제안 쪽에 알린다. 제안은 타이머로 도는 대신
    # 이 신호를 받았을 때만 최근 대화를 살핀다(토큰·시간 절약).
    try:
        import ideas as _ideas
        _ideas.notify_activity()
    except Exception:
        pass

    # 일이 끝났으면 에이전트가 열어 둔 크롬 탭을 닫는다.
    # (맥미니 화면에 조사하던 창이 계속 남아 있던 문제,)
    try:
        import browser_page as _bp
        _bp.close_agent_tab()
    except Exception:
        pass
    # 작업이 끝나기 직전에 사용자가 보낸 말이 아직 남아 있으면 이어서 처리한다.
    # (마지막 단계 뒤에 도착해 반영되지 못한 말을 버리면 사용자는 답을 못 받는다)
    try:
        _left = agent.drain_notes(job_id)
    except Exception:
        _left = []
    if _left:
        _txt = "\n".join(_left)
        _nid = time.strftime("%H%M%S") + "-" + str(int(time.time() * 1000) % 10000)
        _p = {"id": _nid, "goal": _txt, "model": model, "max_steps": 22,
              "thread": data.get("thread") or "main"}
        try:
            (QUEUE / f"{_nid}.json").write_text(json.dumps(_p, ensure_ascii=False))
            log(f"작업 중 온 말을 이어서 처리 {_nid}")
        except Exception:
            pass
    try:
        signal.alarm(0)
    except Exception:
        pass
    clear_running(job_id)
    CUR_MODEL[0] = ""
    CUR_TITLE[0] = ""
    _note_activity(job_id, "failed" if job_failed else "done", data, model,
                   max(0.0, time.time() - T0), len(STEPS))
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


LOCK = STATE / "runqueue.lock"


def _take_lock():
    """실행기는 하나만 큐를 소비한다. 잠금 파일에 적힌 pid 가 살아 있으면
    이 프로세스는 아무 일도 하지 않고 조용히 물러난다.
    (예전 사본이 남아 실행기가 두 개 뜨면 같은 예약이 두 번 돌았다.)"""
    try:
        if LOCK.exists():
            try:
                pid = int(LOCK.read_text().strip() or 0)
            except Exception:
                pid = 0
            if pid and pid != os.getpid():
                try:
                    os.kill(pid, 0)          # 살아 있는지 확인(신호는 보내지 않음)
                    return False
                except OSError:
                    pass                     # 죽은 pid → 잠금을 넘겨받는다
        LOCK.write_text(str(os.getpid()))
        return True
    except Exception:
        return True


def _drop_lock():
    try:
        if LOCK.exists() and LOCK.read_text().strip() == str(os.getpid()):
            LOCK.unlink()
    except Exception:
        pass


def main():
    for d in (QUEUE, DONE, OUT, WAITING, STATE):
        d.mkdir(parents=True, exist_ok=True)
    if not _take_lock():
        log("다른 실행기가 이미 돌고 있어 이 프로세스는 물러난다")
        return
    log("큐 실행기 v4 시작")
    recover_orphans()

    def on_term(signum, frame):
        log(f"신호 {signum} — 실행 표시 정리하고 종료")
        clear_running()
        _drop_lock()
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
