"""맥클 공통 설정.

값은 환경변수로 바꿀 수 있고, 없으면 기본값을 쓴다.
설치 위치를 바꾸고 싶으면 MACCLE_HOME 만 지정하면 된다.

    MACCLE_HOME   데이터 폴더 (기본 ~/agent)
    MACCLE_NAME   앱 이름 (기본 맥클)
    MACCLE_MODEL  기본 모델 (기본 gemini-3.8-flash)
    MACCLE_PORT   웹 콘솔 포트 (기본 8765)
    MACCLE_CDP    크롬 CDP 주소 (기본 http://127.0.0.1:9333)
    MACCLE_GUI_PORT  GUI 브리지 포트 (기본 8770)
"""
import os
from pathlib import Path

HOME = Path(os.environ.get("MACCLE_SHARED_DIR")
            or os.environ.get("MACCLE_HOME")
            or os.environ.get("AGENT_HOME")
            or (Path.home() / "agent")).expanduser()

APP = HOME / "app"
SECRETS = HOME / "secrets"
STATE = HOME / "state"
QUEUE = HOME / "queue"
DONE = HOME / "done"
OUT = HOME / "out"
WAITING = HOME / "waiting"
HANDOFF = HOME / "handoff"
LOGS = HOME / "logs"
SHOTS = HOME / "shots"
INBOX = HOME / "inbox"
MINIAPPS = HOME / "miniapps"
SCHEDULES = HOME / "schedules"
CHAT = HOME / "chat"
MEMORY = HOME / "memory"

NAME = os.environ.get("MACCLE_NAME", "맥클")
MODEL = os.environ.get("MACCLE_MODEL", "gemini-3.8-flash")
PORT = int(os.environ.get("MACCLE_PORT", "8765"))
CDP = os.environ.get("MACCLE_CDP", "http://127.0.0.1:9333")
GUI_PORT = int(os.environ.get("MACCLE_GUI_PORT", "8770"))
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/models"


def ensure_dirs():
    """처음 실행할 때 필요한 폴더를 만든다."""
    for d in (HOME, SECRETS, STATE, QUEUE, DONE, OUT, WAITING, HANDOFF,
              LOGS, SHOTS, INBOX, MINIAPPS, SCHEDULES, CHAT, MEMORY):
        d.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(SECRETS, 0o700)
    except OSError:
        pass


# ---------- 모델 라우팅 ----------
# 한 곳에서만 engine.json 을 읽어 각 모듈이 같은 규칙을 쓴다.
def _engine():
    try:
        import json
        p = STATE / "engine.json"
        if p.exists():
            return json.loads(p.read_text())
    except Exception:
        pass
    return {}


def model_main():
    """지금 설정된 메인 모델. local 모드면 로컬 모델, api 모드면 apiModel.

    auto 모드는 여기서 결정하지 않는다(목표 문장을 봐야 한다). auto 일 때는
    실행기(runqueue)가 router.decide() 로 골라 model 을 정해 넘긴다.
    그래서 model_main() 은 auto 를 'api' 로 본다(안전한 기본값).
    """
    e = _engine()
    mode = (e.get("mode") or "api").lower()
    if mode == "local":
        return e.get("model") or os.environ.get("MACCLE_LOCAL_MODEL", "gemma4:26b-a4b-it-qat")
    return e.get("apiModel") or MODEL


def engine_dict():
    """engine.json 원본(라우터가 mode 를 보고 판단한다)."""
    return _engine()


# ── 5계층 모델 (2026-12-09) ───────────────────────────────────────
# 값싼 것부터: local(0원) → nano → lite → main → pro.
# 각 계층은 engine.json 의 tiers 에서 사용자가 직접 바꿀 수 있다.
# (설정 탭 「AI와 알림 → 두뇌 → 계층별 모델」)
TIER_DEFAULTS = {
    "local": "gemma4:26b-a4b-it-qat",   # ollama, $0
    # ※ gemini-2.5-flash-lite 는 2026-12-09 실호출 404(신규 사용자 차단).
    #   대체로 3.5-flash-lite 를 먼저 넣었는데, 3.1-flash-lite($0.25/$1.50)보다
    #   비싸서($0.30/$2.50) nano 가 lite 보다 비싸지는 역전이 생겼다.
    #   nano 는 '가장 싼 계층'이어야 하므로 3.1-flash-lite 로 통일(2026-12-09 사용자 지시).
    "nano": "gemini-3.1-flash-lite",    # $0.25 / $1.50
    "lite": "gemini-3.1-flash-lite",    # $0.25 / $1.50
    "main": "",                          # engine.json apiModel 또는 MACCLE_MODEL
    "pro": "gemini-4-hydrogen",         # $1.50 / $7.50
}


def tier(name):
    """계층 이름(local/nano/lite/main/pro)으로 지금 쓸 모델을 돌려준다.

    engine.json 의 tiers 에 값이 있으면 그걸 먼저 본다(사용자가 고른 것).
    없으면 환경변수, 그다음 기본값 순.
    """
    e = _engine()
    t = (e.get("tiers") or {})
    v = (t.get(name) or "").strip()
    if v:
        return v
    env = os.environ.get("MACCLE_" + name.upper() + "_MODEL", "")
    if env:
        return env
    if name == "main":
        return model_main()
    if name == "local":
        return model_local()
    return TIER_DEFAULTS.get(name, "")


def model_nano():
    """가장 싼 API 계층. 짧은 질의·계산·번역·요약."""
    return tier("nano")


def model_pro():
    """고난도 작성·분석·설계. 실패하면 model_main() 으로 내려 쓴다."""
    return tier("pro")


def model_lite():
    """경량 웹 조회 계층. 게스트 체험·보조 작업·폴백에 쓴다."""
    return tier("lite")


def model_local():
    """로컬(ollama) 모델 이름."""
    e = _engine()
    return (e.get("model") or os.environ.get("MACCLE_LOCAL_MODEL",
                                             "gemma4:26b-a4b-it-qat"))
