#!/usr/bin/env python3
"""'오늘 맡겨 볼 일' — 사용자를 위해 준비해 두는 제안 목록.

왜: 사용자는 "무엇을 시킬 수 있는지"를 모르면 비서를 안 쓴다. 맥미니가 무엇을
할 수 있는지(연결된 로그인·예약·목표·기억)를 보고, 오늘 실제로 도움이 될 만한
일 몇 개를 카드로 만들어 둔다. 누르면 그대로 작업이 들어간다.

저장: ~/agent/state/ideas.json
  {"generated_at": ..., "ideas": [{"id","title","body","request","category"}]}

규칙:
- 실제로 할 수 있는 것만 적는다(로그인이 없어 못 하는 일은 '로그인하면 할 수 있다'로).
- 이미 걸어 둔 예약·감시는 제안하지 않는다.
- 사용자가 지운 제안은 다시 만들지 않는다(dismissed 목록).
"""
import json
import re
import threading
import time
from pathlib import Path

import httpx

import os as _os
import paths as _paths
import config as _cfg
AGENT = _paths.HOME
IDEAS = AGENT / "state" / "ideas.json"
SECRETS = AGENT / "secrets"
SCHED = AGENT / "schedules"
MEM = AGENT / "memory" / "MEMORY.md"
GOALS = AGENT / "goals"
LOGINS = AGENT / "state" / "logins.json"

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
MODEL = None  # config.model_lite / model_local 로 실행 시점 결정

CATEGORIES = ["추천", "혜택", "생활 정리", "찾기·조사", "예약·여행", "일정·알림", "문서·업무"]

MAX_IDEAS = 60
GEN_BATCH = 10
STALE_SEC = 6 * 3600
# 오래된 제안은 지금 상황과 안 맞는다. 이 기간이 지나면 스스로 걷어 낸다.
IDEA_TTL = 7 * 24 * 3600
# 사용자가 누르지 않아도 최근 대화가 바뀌면 뒤에서 새 제안을 더한다.
AUTO_MIN_GAP = 3 * 3600         # 두 번 사이 최소 간격(3시간)
AUTO_DAY_CAP = 4                # 하루 최대 자동 생성 횟수
AUTO_MIN_TALK = 3               # 이만큼 새로 이야기해야 만들 거리가 있다고 본다
AUTO_THREAD_SEC = 15 * 60       # (예전 타이머 주기 — 지금은 쓰지 않는다)


def _key():
    try:
        return (SECRETS / "gemini.key").read_text().strip()
    except Exception:
        return ""


def load() -> dict:
    try:
        d = json.loads(IDEAS.read_text())
    except Exception:
        return {"generated_at": 0, "ideas": [], "dismissed": []}
    if not isinstance(d, dict):
        return {"generated_at": 0, "ideas": [], "dismissed": []}
    return prune(d, save_it=False)


def prune(d: dict, save_it: bool = True) -> dict:
    """오래됐거나 지금 흐름과 안 맞는 제안을 걷어 낸다.

    - added_at 이 IDEA_TTL 을 넘긴 카드는 버린다(상황이 바뀌었을 것이므로).
    - added_at 이 없는 옛 카드는 '지금'으로 채워 준다(한 번에 다 지우지 않게).
    - 상한을 넘으면 오래된 것부터 버린다.
    """
    now = time.time()
    items = [x for x in (d.get("ideas") or []) if isinstance(x, dict) and x.get("title")]
    kept, pinned = [], []
    for x in items:
        at = x.get("added_at") or x.get("generated_at") or 0
        if not at:
            # 나이를 모르는 카드는 지금 들어온 것으로 본다.
            x["added_at"] = now
            at = now
        if x.get("pinned"):
            # 사용자가 '남겨두기'를 누른 카드는 시간이 지나도 지우지 않는다.
            pinned.append(x)
            continue
        if now - at > IDEA_TTL:
            continue
        kept.append(x)
    # 상한을 넘으면 '안 남긴 것'부터 버린다. 남긴 카드는 끝까지 살린다.
    room = max(0, MAX_IDEAS - len(pinned))
    if len(kept) > room:
        kept = kept[-room:] if room else []
    kept = kept + pinned
    changed = (len(kept) != len(items)) or any(
        "added_at" not in x for x in items)
    d["ideas"] = kept
    if changed and save_it:
        try:
            save(d)
        except Exception:
            pass
    return d


def save(d: dict):
    IDEAS.parent.mkdir(parents=True, exist_ok=True)
    IDEAS.write_text(json.dumps(d, ensure_ascii=False, indent=2))


def _read(path: Path, limit=3000) -> str:
    try:
        return path.read_text()[:limit]
    except Exception:
        return ""


def context_text() -> str:
    """무엇을 할 수 있는지 판단할 재료. 개인정보 최소한만."""
    parts = []
    mem = _read(MEM, 2500)
    if mem:
        parts.append("[사용자에 대해 기억하는 것]\n" + mem)
    try:
        logins = json.loads(LOGINS.read_text())
    except Exception:
        logins = {}
    parts.append("[저장된 로그인(이 사이트는 자동 로그인 가능)]\n" +
                 (", ".join(logins.keys()) if logins else "(없음)"))
    try:
        sched = []
        for f in sorted(SCHED.glob("*.json")):
            j = json.loads(f.read_text())
            if j.get("enabled") is False:
                continue
            when = j.get("once") or ("매일 " + str(j.get("at", "")))
            sched.append(f"- {when} {j.get('title') or j.get('goal', '')[:30]}")
        parts.append("[이미 걸어 둔 예약 — 이것은 제안하지 마라]\n" +
                     ("\n".join(sched) if sched else "(없음)"))
    except Exception:
        parts.append("[이미 걸어 둔 예약]\n(확인 실패)")
    try:
        p = json.loads((AGENT / "proactive.json").read_text())
        w = [f"- {r.get('title')} ({r.get('url')})" for r in p.get("rules", [])
             if r.get("type") == "watch" and r.get("enabled", True)]
        parts.append("[지켜보는 중인 페이지 — 이것도 제안하지 마라]\n" +
                     ("\n".join(w) if w else "(없음)"))
    except Exception:
        pass
    # ★최근에 사용자가 실제로 시킨 일과 내가 한 일.
    #   제안이 뻔한 기능 소개로 흐르는 가장 큰 이유는 '지금 무슨 일이
    #   진행 중인지'를 몰라서다. 대화가 재료에 없으면 모델은 일반론을 쓴다.
    try:
        import store as _store
        ms = _store.read_messages(40)
        lines = []
        for m in ms:
            t = (m.get("text") or "").strip().replace("\n", " ")
            if not t or t == "생각 중…":
                continue
            who = "사용자" if m.get("role") == "user" else "나"
            lines.append("- %s: %s" % (who, t[:160]))
        if lines:
            parts.append("[최근 대화 — 여기서 이어지는 일을 제안하라]\n" +
                         "\n".join(lines[-24:]))
    except Exception:
        pass
    # 요즘 실패했거나 막힌 일 — "그거 다시 해 볼까요"가 가장 쓸모 있다.
    try:
        st = _store.read_messages(60)
        fails = []
        for m in st:
            if m.get("role") != "assistant":
                continue
            t = (m.get("text") or "")
            if any(k in t for k in ("실패", "못 했", "안 됐", "막혔", "오류",
                                    "다시 시도", "로그인이 필요", "권한")):
                fails.append("- " + t.strip().replace("\n", " ")[:120])
        if fails:
            parts.append("[요즘 막혔던 일 — 되짚어 볼 만하다]\n" +
                         "\n".join(fails[-5:]))
    except Exception:
        pass
    try:
        gs = []
        for f in sorted(GOALS.glob("*.md"))[:8]:
            t = _read(f, 300)
            if t:
                gs.append("- " + t.splitlines()[0][:80])
        if gs:
            parts.append("[목표]\n" + "\n".join(gs))
    except Exception:
        pass
    now = time.localtime()
    wd = ["월", "화", "수", "목", "금", "토", "일"][now.tm_wday]
    parts.append(f"[지금] {time.strftime('%Y-%m-%d %H:%M', now)} {wd}요일")
    return "\n\n".join(parts)


PROMPT = """너는 사용자의 맥에서 일하는 비서다. 사용자가 '이런 것도 맡길 수 있구나' 하고
눌러 볼 만한 일을 {n}개 만들어라. 지금은 {when} 이다.

[재료]
{ctx}

[만드는 규칙]
1) **가장 중요한 것 — 구체적으로.** "구독 정리", "일정 확인", "가격 비교" 같은
   뻔한 기능 소개는 쓰지 마라. 그건 사용자가 이미 아는 것이고, 눌러도 새로울 게 없다.
   반드시 [최근 대화]·[요즘 막혔던 일]·[목표] 에서 **실제로 이름이 나온 것**을 잡아라.
   예: "구독 정리해 줘" (X) → "아고다 12/29 자동결제 2건 막혔는지 확인" (O)
   이름·날짜·금액·사이트가 들어가야 한다. 재료에 없는 이름은 지어내지 마라.
2) **이미 한 일은 다시 제안하지 마라.** [이미 걸어 둔 예약]·[지켜보는 중인 페이지]·
   [지금 떠 있는 제안] 과 같은 일은 빼라. 정말 새로 만들 게 없으면 개수를 줄여라.
   개수를 채우려고 아무거나 넣지 마라. 3개만 좋아도 3개만 내라.
3) **지금 실제로 할 수 있는 일**만. 저장된 로그인이 없어 못 하는 사이트는
   "로그인만 넣으면 매일 확인해 드릴 수 있어요"처럼 조건을 밝혀라.
   전화 걸기·문자 보내기는 아직 못 한다. 그런 제안은 만들지 마라.
4) **끝이 보이는 일**로 만들어라. "알아봐 줘"로 끝나면 사용자는 뭘 얻는지 모른다.
   결과물이 뭔지 분명해야 한다(표·목록·금액·예약 완료·확인 여부).
5) 갈래를 섞어라: 혜택(카드·포인트·환급) / 생활 정리(구독·청구서·일정) /
   찾기·조사 / 예약·여행 / 문서·업무.

[각 항목]
  "title": 20자 안쪽, 사용자가 읽고 바로 뜻이 통하는 한 줄
  "body": 왜 지금 쓸모 있는지 2문장. **사용자 상황을 근거로** (대화·기억에서).
  "request": 눌렀을 때 나에게 보낼 문장. 그대로 실행 가능하게 구체적으로.
  "category": 다음 중 하나 — {cats}

[지금 떠 있는 제안 — 이것과 겹치지 마라]
{existing}

JSON 배열만 출력해라. 설명·코드펜스 없이.
[{{"title":"...","body":"...","request":"...","category":"..."}}]"""


AUTO_STATE = AGENT / "state" / "ideas_auto.json"

_GEN = {"running": False, "started": 0.0}


def _recent_msgs(n=40):
    """최근 메시지. 읽기만 하고 토큰은 쓰지 않는다(모델 호출 없음)."""
    try:
        import store as _store
        return _store.read_messages(n) or []
    except Exception:
        return []


def _last_ts(ms) -> float:
    """가장 최근 메시지의 시각(초). ts 는 store 가 넣는 float."""
    for m in reversed(ms or []):
        ts = m.get("ts")
        if ts:
            try:
                return float(ts)
            except Exception:
                continue
    return 0.0


def _new_talk_since(ms, mark) -> int:
    """mark 이후에 새로 오간 '사람 말' 수. 이게 적으면 제안할 거리도 없다.

    숫자로 비교한다 — 문자열로 비교하면 자릿수가 같은 float 에서 엉뚱한
    결과가 나온다.
    """
    try:
        since = float(mark or 0)
    except Exception:
        since = 0.0
    if since <= 0:
        return 99
    n = 0
    for m in ms or []:
        try:
            ts = float(m.get("ts") or 0)
        except Exception:
            continue
        if ts <= since:
            continue
        if m.get("role") == "user" and len((m.get("text") or "").strip()) >= 8:
            n += 1
    return n


def _conv_sig() -> str:
    """최근 대화가 얼마나 바뀌었는지 가늠하는 지문.

    사용자가 말을 걸면 최근 메시지가 바뀐다. 그 변화를 보고 '새로 제안할
    거리가 생겼다'고 판단한다. 파일이 없거나 읽기 어려우면 빈 문자열.
    """
    try:
        import store as _store
        ms = _store.read_messages(30)
        tail = [(m.get("role") or "") + (m.get("text") or "")[:80] for m in ms[-12:]]
        raw = "\n".join(tail)
        return str(len(ms)) + ":" + str(abs(hash(raw)) % 10**10)
    except Exception:
        return ""


def _auto_load() -> dict:
    try:
        return json.loads(AUTO_STATE.read_text())
    except Exception:
        return {}


def _auto_save(d: dict):
    try:
        AUTO_STATE.parent.mkdir(parents=True, exist_ok=True)
        AUTO_STATE.write_text(json.dumps(d, ensure_ascii=False))
    except Exception:
        pass


def auto_tick() -> bool:
    """한 번 점검한다. 새로 만들었으면 True.

    사용자가 누르지 않아도, 최근 대화가 바뀌었으면 조용히 제안을 더한다.
    너무 자주 만들면 값도 들고 목록도 지저분해지므로 간격·하루 상한을 둔다.
    """
    if is_generating():
        return False
    st = _auto_load()
    now = time.time()
    ms = _recent_msgs(40)
    # ★먼저 '값 안 드는' 조건으로 거른다. 모델은 여기를 다 통과했을 때만 부른다.
    #   이렇게 하면 대화가 조금 오간 걸로 매번 제안을 만들지 않는다.
    if _new_talk_since(ms, st.get("mark") or "") < AUTO_MIN_TALK:
        return False
    if now - float(st.get("last_gen") or 0) < AUTO_MIN_GAP:
        return False
    sig = _conv_sig()
    if not sig:
        return False
    if sig == st.get("sig"):
        return False                      # 대화가 그대로면 할 일 없다
    # 하루 상한
    day = time.strftime("%Y-%m-%d", time.localtime(now))
    if st.get("day") != day:
        st["day"] = day
        st["day_n"] = 0
    if int(st.get("day_n") or 0) >= AUTO_DAY_CAP:
        return False
    st["sig"] = sig
    st["last_gen"] = now
    st["mark"] = _last_ts(ms)             # 여기까지 읽었다는 표식
    st["day_n"] = int(st.get("day_n") or 0) + 1
    _auto_save(st)
    generate_async()
    return True


# 일이 끝날 때마다 부르는 신호. 타이머로 도는 대신 '새 대화가 생겼을 때만'
# 깨어난다. 15분마다 깨우면 대화가 그대로여도 매번 지문을 계산하고,
# 그 계산이 쌓이면 값도 시간도 새어 나간다(2026-12-08 사용자 지적).
_WAKE = threading.Event()
_WAKE_LOCK = threading.Lock()
_WAKE_DEBOUNCE = 300          # 연속으로 끝나는 작업을 하나로 묶는 시간


def notify_activity():
    """대화가 하나 끝났다고 알린다. 다음 점검에서 지문을 본다."""
    _WAKE.set()


def auto_loop(stop_evt=None):
    """새 대화가 생길 때만 깨어나 점검한다(타이머 없음).

    깨어나도 실제로 만드는 건 대화 지문이 바뀌었고 간격·상한을 넘었을 때뿐이다.
    """
    while True:
        if stop_evt is not None:
            if stop_evt.wait(_WAKE_DEBOUNCE * 6):
                return
        # 신호를 기다린다. 신호가 없으면 아무 일도 하지 않는다.
        got = _WAKE.wait(3600)          # 1시간에 한 번은 스스로 깨어 상태만 확인
        _WAKE.clear()
        if not got:
            # 오래 조용했다. 이때는 지문도 그대로일 것이므로 만들지 않는다.
            continue
        try:
            auto_tick()
        except Exception:
            pass


def start_auto():
    """서버가 뜰 때 한 번 부른다. 이미 돌고 있으면 아무것도 안 한다."""
    if _GEN.get("auto_started"):
        return False
    _GEN["auto_started"] = True
    threading.Thread(target=auto_loop, daemon=True).start()
    return True


def is_generating():
    # 3분이 지나도 안 끝나면 죽은 것으로 본다(스레드가 예외로 끝났을 때).
    return _GEN["running"] and (time.time() - _GEN["started"] < 180)


def generate_async():
    """제안 새로 만들기를 뒤에서 돌린다.

    예전에는 요청 안에서 만들었다. 그래서 제미나이 응답이 늦으면
    제안 탭이 몇 분씩 '불러오는 중'에 묶였다(2026-12-05 사용자 신고).
    이제는 지금 있는 목록을 바로 보여 주고, 새 목록은 뒤에서 만든다.
    """
    if is_generating():
        return False
    _GEN["running"] = True
    _GEN["started"] = time.time()

    def work():
        try:
            generate(force=True)
        except Exception:
            pass
        finally:
            _GEN["running"] = False

    threading.Thread(target=work, daemon=True).start()
    return True


OLLAMA = "http://127.0.0.1:11434"


def _gen_local(prompt):
    """로컬 26B 로 JSON 을 생성한다. 실패하면 예외를 올려 폴백하게 한다."""
    import httpx as _hx
    import telemetry
    model = _cfg.model_local()
    with _hx.Client(timeout=_hx.Timeout(600.0, connect=10.0)) as c:
        r = c.post(f"{OLLAMA}/api/chat", json={
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False, "think": False, "keep_alive": "15m",
            "options": {"temperature": 0.15, "num_ctx": 16384},
        })
        r.raise_for_status()
        j = r.json()
    try:
        telemetry.log_local(j, model, caller="ideas")
    except Exception:
        pass
    return (j.get("message") or {}).get("content") or ""


# 구체적인 근거(숫자·날짜·금액·고유명사) 없이 '~정리·~확인·~비교'만 있는 제목은
# 눌러도 새로울 게 없다. 그런 카드를 거른다.
#   판정: 제목에 ①숫자·날짜·금액이 있거나 ②'뻔한 말'이 아닌 고유명사가
#   2개 이상 있으면 통과. 둘 다 없으면 뻔한 제안으로 본다.
_DETAIL = re.compile(r"\d|원|만원|월|일|건|개|주|시|분")
_FILLER = {
    "정리", "확인", "점검", "비교", "조사", "알림", "목록", "내역", "요약",
    "이번", "오늘", "내일", "다음", "지금", "최근", "관련", "대한", "해서",
    "해줘", "해", "줘", "좀", "것", "수", "때", "안", "못", "더", "잘",
}
# 낱말 하나로도 대상이 분명한 것들.
_TARGETS = {
    "구독료", "카드값", "보험료", "월세", "관리비", "통신비", "공과금",
    "연말정산", "실손", "청구", "환급", "적립금", "포인트", "유모차",
    "항공권", "숙소", "택배", "반품", "예약",
}


def _too_vague(title: str, body: str, req: str) -> bool:
    """재료에 근거한 구체성이 없는 뻔한 제안인가."""
    t = (title or "").strip()
    if len(t) < 6:
        return True
    # ① 제목이나 요청에 숫자·날짜·금액이 있으면 구체적이다.
    if _DETAIL.search(t) or _DETAIL.search(req or ""):
        return False
    # ② 뻔한 말이 아닌 낱말이 2개 이상이면 고유명사가 있다고 본다.
    words = [w for w in re.findall(r"[가-힣]{2,}", t) if w not in _FILLER]
    if len(words) >= 2:
        return False
    # 낱말이 하나뿐이어도 그게 '구독료'처럼 대상이 분명한 명사면 통과시킨다.
    # (구독료·카드값·보험료·월세처럼 셀 수 있는 대상)
    if words and words[0] in _TARGETS:
        return False
    return True


def _norm(t: str) -> str:
    """제목 비교용 — 띄어쓰기·문장부호·조사를 걷어 낸다."""
    t = re.sub(r"[^0-9A-Za-z가-힣]", "", (t or "").lower())
    for suf in ("해줘", "해주세요", "확인", "점검", "정리", "조회", "알려줘"):
        if t.endswith(suf):
            t = t[: -len(suf)]
    return t


_SYN = {"line": "라인", "gmail": "지메일", "kencis": "켄시스"}


def _loose(t: str) -> str:
    """영문 표기를 한글 동의어로 바꿔 비교한다."""
    out = t
    for k, v in _SYN.items():
        out = out.replace(k, v)
    return out


def _similar(a: str, b: str) -> bool:
    """같은 일을 두 번 카드로 띄우지 않기 위한 느슨한 중복 판정."""
    # 영문/한글 표기(LINE↔라인)를 먼저 맞춘 뒤 비교한다.
    na, nb = _loose(_norm(a)), _loose(_norm(b))
    if not na or not nb:
        return False
    if na == nb:
        return True
    # 한쪽이 다른 쪽을 통째로 품으면 같은 일로 본다.
    short, long_ = (na, nb) if len(na) <= len(nb) else (nb, na)
    if len(short) >= 3 and short in long_:
        return True
    # 낱말이 크게 겹치면 같은 일로 본다(2-gram 자카드).
    ga = {na[i:i + 2] for i in range(len(na) - 1)}
    gb = {nb[i:i + 2] for i in range(len(nb) - 1)}
    if not ga or not gb:
        return False
    return len(ga & gb) / len(ga | gb) >= 0.62


def generate(force=False) -> dict:
    d = load()
    if not force and d.get("ideas") and (time.time() - d.get("generated_at", 0)) < STALE_SEC:
        return d
    key = _key()
    if not key:
        return d
    # 한 번에 만드는 개수는 저장 상한과 별개다. 상한(60)만큼 한꺼번에
    # 만들라고 하면 값도 시간도 낭비다.
    n = GEN_BATCH
    # 지금 떠 있는 제안은 다시 만들지 않게 프롬프트에 넣는다.
    # (안 넣으면 새로 만들어도 제목이 거의 같아 '안 만들어진 것'처럼 보인다)
    shown = [x.get("title") for x in (d.get("ideas") or []) if x.get("title")]
    existing = "\n".join("- " + t for t in shown[:20]) or "(없음)"
    prompt = PROMPT.format(n=n, when=time.strftime("%Y-%m-%d %H:%M"),
                           ctx=context_text()[:9000], cats=", ".join(CATEGORIES),
                           existing=existing)
    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.7, "maxOutputTokens": 3000},
    }
    txt = None
    # ★1순위는 유료 Gemini API 의 lite 계층 (2026-12-09 사용자 지시로 복원).
    #   앞서 프라이버시 때문에 피한 건 '학습에 쓰이는 무료 티어'(gemma-4-31b-it)였고,
    #   일반 채팅에 이미 쓰는 유료 API 는 괜찮다. 월 비용도 500원 수준.
    #   2순위(폴백)만 로컬 26B — API 가 죽었거나 타임아웃일 때.
    if key:
        try:
            with httpx.Client(timeout=120) as c:
                r = c.post(f"{GEMINI_BASE}/{_cfg.model_lite()}:generateContent",
                           params={"key": key}, json=payload)
            if r.status_code == 200:
                _j = r.json()
                try:
                    import telemetry
                    telemetry.log_gemini(_j, _cfg.model_lite(), caller="ideas")
                except Exception:
                    pass
                cand = (_j.get("candidates") or [{}])[0]
                txt = "".join(p.get("text", "") for p in
                              ((cand.get("content") or {}).get("parts") or []))
        except Exception:
            txt = None
    # 2순위(폴백): 유료 API 가 실패·타임아웃이면 로컬 26B(무료).
    if not txt:
        try:
            txt = _gen_local(prompt)
        except Exception:
            txt = None
    if not txt:
        return d

    txt = re.sub(r"^```(?:json)?|```$", "", txt.strip(), flags=re.M).strip()
    m = re.search(r"\[.*\]", txt, re.S)
    if not m:
        return d
    try:
        raw = json.loads(m.group(0))
    except Exception:
        return d

    dismissed = set(d.get("dismissed") or [])
    seen_titles = set()
    out = []
    for i, it in enumerate(raw):
        title = (it.get("title") or "").strip()[:60]
        body = (it.get("body") or "").strip()[:400]
        req = (it.get("request") or "").strip()[:400]
        cat = (it.get("category") or "추천").strip()
        if not title or not req:
            continue
        if cat not in CATEGORIES:
            cat = "추천"
        iid = "i-" + str(abs(hash(title)) % 10**8)
        if iid in dismissed or title in dismissed:
            continue
        # 뻔한 기능 소개는 카드로 띄워도 눌리지 않는다. 재료에 근거가 없는
        # 두루뭉술한 제목을 걸러 낸다(2026-12-08 사용자 지적: 제안이 쓸모없다).
        if _too_vague(title, body, req):
            continue
        if title in seen_titles:
            continue
        seen_titles.add(title)
        out.append({"id": iid, "title": title, "body": body,
                    "request": req, "category": cat})
        if len(out) >= GEN_BATCH:
            break
    # ★기존 제안을 지우지 않고 더한다.
    #   예전엔 새로 만들면 앞의 제안이 통째로 사라져, 아껴 둔 카드가
    #   한 번 누르는 순간 없어졌다(2026-12-08 지적). 이제 겹치지 않는
    #   새 제안만 뒤에 붙이고, 상한을 넘으면 오래된 것부터 정리한다.
    now_ts = time.time()
    keep = []
    for x in (d.get("ideas") or []):
        if not x.get("title"):
            continue
        if not x.get("added_at"):
            x["added_at"] = now_ts
        keep.append(x)
    merged = keep[:]
    for it in out:
        if any(_similar(it["title"], x.get("title") or "") for x in merged):
            continue
        it["added_at"] = time.time()
        merged.append(it)
    # 상한을 넘으면 '오래된 것'부터 버린다(새로 온 카드는 남긴다).
    if len(merged) > MAX_IDEAS:
        merged = merged[-MAX_IDEAS:]
    if out or not keep:
        d = {"generated_at": time.time(), "ideas": merged,
             "dismissed": d.get("dismissed") or []}
        save(d)
    return d


def pin(iid: str, on: bool = True) -> dict:
    """제안을 '남겨두기'로 고정한다. 고정한 카드는 7일이 지나도 지우지 않는다."""
    d = load()
    hit = False
    for x in d.get("ideas") or []:
        if x.get("id") == iid:
            x["pinned"] = bool(on)
            hit = True
            break
    if hit:
        save(d)
    return d


def dismiss(iid: str) -> dict:
    d = load()
    d["ideas"] = [x for x in d.get("ideas") or [] if x.get("id") != iid]
    dis = d.get("dismissed") or []
    if iid not in dis:
        dis.append(iid)
    d["dismissed"] = dis[-200:]
    save(d)
    return d


if __name__ == "__main__":
    import sys
    print(json.dumps(generate(force="--force" in sys.argv), ensure_ascii=False, indent=2))
