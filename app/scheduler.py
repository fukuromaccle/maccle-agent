#!/usr/bin/env python3
"""예약 작업 실행기.

~/agent/schedules/*.json 을 읽어 때가 되면 작업 큐에 넣는다.
파일 형식:
{
  "id": "morning-weather",
  "title": "아침 날씨",
  "goal": "네이버에서 서울 오늘 날씨 알려줘",
  "at": "08:00",            # 매일 이 시각 (HH:MM)
  "every": 30,              # (선택) at/from 부터 every 분마다
  "from": "17:00",          # (선택) 반복 시작 시각. 없으면 at
  "until": "21:00",         # (선택) 반복 끝 시각(이 시각 전까지만)
  "days": [0,1,2,3,4,5,6],   # 0=월 ... 6=일, 없으면 매일
  "once": "T09:00:00",  # 한 번만 할 때 (at 대신)
  "model": "gemini-3.8-flash",
  "notify": true,
  "enabled": true,
  "last_run": null
}
실행 후 last_run 을 파일에 되쓴다.
"""
import hashlib
import json
import time
from datetime import datetime, timedelta
from pathlib import Path

import os as _os
# 인스턴스마다 데이터 자리가 다르다(게스트는 AGENT_HOME 을 따로 받는다).
import paths as _paths
import config as _cfg
AGENT = _paths.HOME
SCHED = AGENT / "schedules"
QUEUE = AGENT / "queue"
LOG = AGENT / "logs" / "scheduler.log"

SCHED.mkdir(parents=True, exist_ok=True)
QUEUE.mkdir(parents=True, exist_ok=True)


def log(msg):
    line = f"[{time.strftime('%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)
    with LOG.open("a") as f:
        f.write(line + "\n")


def _save_job(f, job):
    """예약 파일을 쓴다. 그 사이 runqueue 가 적은 필드(실패 카운트·꺼짐)를 지키기 위해
    쓰기 직전에 파일을 다시 읽어 합친다().
    이게 없으면 스케줄러가 먼저 읽어 둔 옛 job 으로 덮어써, runqueue 가 5회 실패로
    꺼 둔 예약을 다시 켜 버리거나 실패 카운트를 0 으로 되돌린다."""
    try:
        cur = json.loads(f.read_text())
    except Exception:
        cur = {}
    for k in ("fail_count", "last_fail", "enabled_off_reason"):
        if k in cur and k not in job:
            job[k] = cur[k]
    if (cur.get("enabled") is False and job.get("enabled", True) is True
            and cur.get("enabled_off_reason")):
        job["enabled"] = False
        job["enabled_off_reason"] = cur.get("enabled_off_reason")
    tmp = f.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(job, ensure_ascii=False, indent=2))
    tmp.replace(f)


def due(job, now):
    if not job.get("enabled", True):
        return False
    last = job.get("last_run")
    last_dt = None
    if last:
        try:
            last_dt = datetime.fromisoformat(last)
        except Exception:
            last_dt = None

    once = job.get("once")
    if once:
        try:
            when = datetime.fromisoformat(once)
        except Exception:
            return False
        if now >= when and (last_dt is None or last_dt < when):
            return True
        return False

    days = job.get("days")
    if days is not None and now.weekday() not in days:
        return False

    # ── 반복 예약: "17:00 부터 30분마다 21:00 까지" 같은 것 ──
    # at 만 있으면 하루 한 번이라 17:30·18:00 이 안 돈다(실제 버그).
    every = job.get("every")
    if every:
        try:
            every = int(every)
        except Exception:
            every = 0
        start_s = job.get("from") or job.get("at") or ""
        end_s = job.get("until") or ""
        try:
            sh, sm = [int(x) for x in start_s.split(":")]
        except Exception:
            return False
        window_start = now.replace(hour=sh, minute=sm, second=0, microsecond=0)
        if end_s:
            try:
                eh, em = [int(x) for x in end_s.split(":")]
                window_end = now.replace(hour=eh, minute=em, second=0, microsecond=0)
                # 22:00~02:00 처럼 끝 시각이 시작보다 이르면 자정을 넘는 창이다.
                # 새벽 1시라면 시작은 어제 22시여야 한다.
                if window_end <= window_start:
                    if now < window_start:      # 새벽 1시 → 시작은 어제 22시
                        window_start = window_start - timedelta(hours=24)
                    else:                        # 밤 23시 → 끝은 내일 02시
                        window_end = window_end + timedelta(hours=24)
            except Exception:
                window_end = window_start + timedelta(hours=24)
        else:
            # until 이 없으면 그날 자정까지 반복한다(OpenBot 의 interval routine 처럼).
            # 예전엔 4시간 뒤에 창이 닫히거나 창이 오전 시간대로 잡혀서, 저녁에 건
            # 반복 예약이 그날 한 번도 안 도는 일이 있었다.
            # 문구 그대로 "자정까지" — 시작 다음날 00:00 이 창 끝이다.
            window_end = (window_start + timedelta(days=1)).replace(
                hour=0, minute=0, second=0, microsecond=0)
        if every <= 0 or now < window_start or now >= window_end:
            return False
        # 슬롯 기준으로 판정한다. "마지막 실행 + every 분" 으로 하면
        # 17:00:09 에 돌았을 때 17:30:20 이 되어야 도는 식으로 20초씩 밀린다.
        slot_idx = int((now - window_start).total_seconds() // (every * 60))
        slot = window_start + timedelta(minutes=every * slot_idx)
        return last_dt is None or last_dt < slot

    at = job.get("at")
    if not at:
        return False
    try:
        hh, mm = [int(x) for x in at.split(":")]
    except Exception:
        return False
    target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if now < target:
        return False
    # 이미 오늘 돌았으면 건너뛴다
    if last_dt and last_dt.date() == now.date():
        return False
    # 너무 늦게 켜졌을 때(2시간 이상 지난 예약)는 건너뛴다
    if now - target > timedelta(hours=2):
        return False
    return True


def engine_model():
    """설정에서 고른 엔진을 따른다. 예약에 모델을 못 박지 않았으면 이걸 쓴다."""
    try:
        return _cfg.model_main()
    except Exception:
        return "gemini-3.8-flash"


def precheck_mctl(target, timeout=90):
    """mctl check <target> --precheck 를 돌려 (판정, 출력) 을 돌려준다.

      "skip"  → 변동 없음. LLM 을 깨우지 않는다(0토큰).
      "run"   → 변동 있음. detail 에 바뀐 부분이 담긴다. 그 텍스트를 붙여 1스텝 요약.
      "error" → 확인 실패. 예전처럼 정상 실행으로 넘긴다(알림을 놓치지 않게).
    """
    import subprocess
    import sys as _sys
    from pathlib import Path as _P
    mctl = _P(__file__).resolve().parent / "mctl.py"
    if not mctl.exists():
        return "error", "mctl.py 없음"
    try:
        p = subprocess.run([_sys.executable, str(mctl), "check", target, "--precheck"],
                           capture_output=True, text=True, timeout=timeout)
    except Exception as e:
        return "error", f"{type(e).__name__}: {e}"
    out = ((p.stdout or "") + "\n" + (p.stderr or "")).strip()
    if out.startswith("SKIP"):
        return "skip", out[:200]
    if out.startswith("CHANGED"):
        return "run", out
    if out.startswith("BROWSER_ONLY") or out.startswith("BROWSER_NEEDED"):
        # 0토큰 확인을 못 하는 대상 — 정상 실행으로 넘긴다.
        return "run", out[:300]
    return "error", out[-300:]


def enqueue(job, now):
    jid = f"{job['id']}-{now.strftime('%m%d%H%M')}"
    payload = {
        "id": jid,
        "goal": job["goal"],
        "model": job.get("model") or engine_model(),
        "max_steps": int(job.get("max_steps", 22)),
        "scheduled": job.get("id"),
        "title": job.get("title", ""),
        # 어디로 알릴지 — 스케줄마다 정한다("telegram" | "line" | "both").
        # 비워 두면 예전처럼 텔레그램(+맥 알림)이다.
        "notify_via": job.get("notify_via", ""),
    }
    # 사전 점검이 '변동 있음'으로 돌려준 텍스트를 목표 앞에 붙인다.
    # 크롬을 열지 않고 1스텝으로 요약·알림하기 위한 것이다.
    if job.get("_precheck_detail"):
        payload["goal"] = ("[사전 점검 결과 — 이미 수집한 최신 내용이다. 크롬을 열지 말고 이 내용으로 판단해 알려라]\n"
                           + job["_precheck_detail"][:3000] + "\n\n[원래 하던 일]\n" + job["goal"])
    (QUEUE / f"{jid}.json").write_text(json.dumps(payload, ensure_ascii=False))
    log(f"예약 실행: {job['id']} -> {jid}")


def main():
    log("스케줄러 시작")
    while True:
        now = datetime.now()
        for f in sorted(SCHED.glob("*.json")):
            try:
                job = json.loads(f.read_text())
            except Exception as e:
                log(f"읽기 실패 {f.name}: {e}")
                continue
            try:
                if due(job, now):
                    pc = job.get("precheck")
                    if pc:
                        verdict, detail = precheck_mctl(pc)
                        if verdict == "skip":
                            job["last_run"] = now.isoformat(timespec="seconds")
                            _save_job(f, job)
                            log(f"0토큰 스킵 {job.get('id')}: {detail[:120]}")
                            continue
                        log(f"사전 점검 {job.get('id')}: {verdict} ({detail[:120]})")
                        if verdict == "run" and detail.startswith("CHANGED"):
                            job["_precheck_detail"] = detail
                    enqueue(job, now)
                    job.pop("_precheck_detail", None)
                    job["last_run"] = now.isoformat(timespec="seconds")
                    # 한 번만 하기로 한 예약은 끝나면 스스로 꺼 둔다.
                    # 안 그러면 '켜짐'인 채로 목록에 계속 남아 지난 예약이 쌓인다.
                    if job.get("once"):
                        job["enabled"] = False
                        log(f"한 번 예약 완료 → 꺼 둠: {job.get('id')}")
                    _save_job(f, job)
            except Exception as e:
                log(f"처리 실패 {f.name}: {e}")
        time.sleep(20)


if __name__ == "__main__":
    import os as _o, sys as _s
    if _o.environ.get("MACCLE_CANARY_MODE") == "1":
        _s.stderr.write("canary mode: 백그라운드 워커는 실행하지 않습니다\n")
        _s.exit(0)
    main()
