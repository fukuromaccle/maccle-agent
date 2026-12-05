#!/usr/bin/env python3
"""선제성 엔진.

두 가지 방식으로 '시키지 않아도 먼저' 움직인다.

1) watch  — 정해진 간격으로 사이트/페이지를 보고 **바뀐 게 있으면** 그때만 에이전트를 부른다.
            (매번 LLM 을 부르지 않으므로 값이 거의 안 든다)
2) digest — 정해진 시각에 목표·챙기는 일을 훑어 '오늘 챙길 것'을 스스로 정리해 알린다.

규칙 파일: ~/agent/proactive.json
{
  "rules": [
    {"id":"coupang-ship","type":"watch","title":"쿠팡 배송 변화",
     "url":"https://mc.coupang.com/ssr/desktop/order/list","every_minutes":30,
     "goal":"쿠팡 주문 목록에서 배송 상태가 바뀐 게 있으면 알려줘",
     "selector":"body","enabled":true,"last_hash":null,"last_run":null},
    {"id":"morning","type":"digest","title":"아침 브리핑","at":"08:00",
     "days":[0,1,2,3,4],"enabled":true,"last_run":null}
  ]
}
"""
import os
import hashlib
import json
import time
from datetime import datetime, timedelta
import os as _os
from pathlib import Path

from playwright.sync_api import sync_playwright

import browser_page

import paths as _paths
import config as _cfg
AGENT = _paths.HOME
RULES = AGENT / "proactive.json"
QUEUE = AGENT / "queue"
OUT = AGENT / "out"
LOG = AGENT / "logs" / "proactive.log"

QUEUE.mkdir(parents=True, exist_ok=True)
(AGENT / "logs").mkdir(parents=True, exist_ok=True)


def log(msg):
    line = f"[{time.strftime('%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)
    with LOG.open("a") as f:
        f.write(line + "\n")


def load():
    if not RULES.exists():
        RULES.write_text(json.dumps({"rules": []}, ensure_ascii=False, indent=2))
    try:
        return json.loads(RULES.read_text())
    except Exception:
        return {"rules": []}


def save(d):
    RULES.write_text(json.dumps(d, ensure_ascii=False, indent=2))


def enqueue(goal, title, reason=""):
    jid = f"pro-{int(time.time())}"
    payload = {"id": jid, "goal": goal, "title": title, "model": _cfg.model_main(),
               "max_steps": 20, "proactive": True, "reason": reason}
    (QUEUE / f"{jid}.json").write_text(json.dumps(payload, ensure_ascii=False))
    log(f"에이전트 호출 {jid} ({title})")


def check_watch(rule, browser):
    """페이지 내용 해시를 비교한다. 바뀌면 True."""
    try:
        ctx = browser.contexts[0]
        # 감시 전용 탭을 따로 쓴다(에이전트 작업 탭을 건드리지 않게)
        page = None
        for pg in ctx.pages:
            try:
                if pg.evaluate("() => document.documentElement.getAttribute('data-watch')") == "1":
                    page = pg
                    break
            except Exception:
                continue
        if page is None:
            page = ctx.new_page()
            page.goto("about:blank")
            page.evaluate("() => document.documentElement.setAttribute('data-watch','1')")
        page.goto(rule["url"], wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(1500)
        sel = rule.get("selector") or "body"
        try:
            text = page.inner_text(sel)
        except Exception:
            text = page.inner_text("body")
        h = hashlib.sha256(" ".join(text.split()).encode()).hexdigest()[:16]
        old = rule.get("last_hash")
        rule["last_hash"] = h
        rule["errors"] = 0
        if old and old != h:
            return True, h
        return False, h
    except Exception as e:
        log(f"watch 오류 {rule.get('id')}: {type(e).__name__}: {e}")
        rule["errors"] = int(rule.get("errors") or 0) + 1
        return False, rule.get("last_hash")


def check_digest(rule, now):
    at = rule.get("at", "08:00")
    try:
        hh, mm = [int(x) for x in at.split(":")]
    except Exception:
        return False
    days = rule.get("days")
    if days is not None and now.weekday() not in days:
        return False
    target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if now < target or now - target > timedelta(hours=2):
        return False
    last = rule.get("last_run")
    if last:
        try:
            if datetime.fromisoformat(last).date() == now.date():
                return False
        except Exception:
            pass
    return True


DIGEST_GOAL = """오늘 아침 브리핑을 만들어라. 사용자가 아직 일어나기 전에 읽는다.

1) weather 도구로 저장된 내 지역 오늘 날씨를 확인해 맨 위에 한두 줄로 적어라(기온·비·미세먼지). 브라우저로 날씨를 검색하지 마라.
2) 저장된 기억에서 '반복해서 하는 일'을 꺼내 **오늘 실제로 해당하는 것만** 적어라(최대 3개).
   - "매주 월요일"처럼 요일이 정해진 일은 오늘이 그 요일일 때만 적어라. 아니면 빼라.
   - 오늘 해당하는 일이 없으면 "오늘 따로 챙길 일은 없어요"라고 한 줄로 써라. 억지로 채우지 마라.
   - 로그인이 없어 못 하는 일이면 "로그인만 넣으면 제가 확인해 둘 수 있어요"라고 정확히 적어라.
3) 목표가 있으면 오늘 할 만한 한 걸음만 짧게 붙여라.
4) 전체 6줄을 넘기지 마라. 인사말·군더더기 없이 바로 쓴다.
추측은 쓰지 말고 확인한 것만 쓴다."""


SCHED = AGENT / "schedules"
WD = ["월", "화", "수", "목", "금", "토", "일"]


def today_schedules(now):
    """오늘 실제로 돌 예약만 한 줄씩. 브리핑이 '오늘 뭐가 자동으로 오는지'를
    말해 주려면 필요하다. 예약이 없으면 빈 문자열."""
    rows = []
    if not SCHED.exists():
        return ""
    for f in sorted(SCHED.glob("*.json")):
        try:
            j = json.loads(f.read_text())
        except Exception:
            continue
        if j.get("enabled") is False:
            continue
        title = j.get("title") or "예약"
        once = j.get("once")
        if once:
            try:
                d = datetime.fromisoformat(once)
            except Exception:
                continue
            if d.date() == now.date():
                rows.append(f"- {d.strftime('%H:%M')} {title}")
            continue
        days = j.get("days")
        if days and now.weekday() not in [int(x) for x in days]:
            continue
        rows.append(f"- {j.get('at','')} {title}")
    return "\n".join(rows)


def main():
    log("선제성 엔진 시작")
    browser = None
    pw = None
    while True:
        now = datetime.now()
        d = load()
        rules = d.get("rules", [])
        changed = False

        for rule in rules:
            if not rule.get("enabled", True):
                continue
            rtype = rule.get("type")
            try:
                if rtype == "digest" and check_digest(rule, now):
                    wd = ["월", "화", "수", "목", "금", "토", "일"][now.weekday()]
                    goal = rule.get("goal") or DIGEST_GOAL
                    goal += (f"\n\n[오늘] {now.year}년 {now.month}월 {now.day}일 {wd}요일")
                    ts = today_schedules(now)
                    if ts:
                        goal += ("\n\n[오늘 자동으로 도는 예약] 아래는 이미 걸려 있는 일이다. "
                                 "빠뜨리지 말고 '오늘 이 시각에 알려드릴게요' 식으로 한 줄 넣어라. "
                                 "새로 만들지 마라.\n" + ts)
                    enqueue(goal, rule.get("title", "브리핑"), "정해진 시각")
                    rule["last_run"] = now.isoformat(timespec="seconds")
                    changed = True

                elif rtype == "watch":
                    every = int(rule.get("every_minutes", 30))
                    last = rule.get("last_run")
                    if last:
                        try:
                            if now - datetime.fromisoformat(last) < timedelta(minutes=every):
                                continue
                        except Exception:
                            pass
                    if browser is None or not browser.is_connected():
                        try:
                            # with 블록 안에서 켜면 블록을 나갈 때 playwright 가 멈춘다.
                            # 계속 살아 있어야 하므로 start() 로 켜 둔다.
                            if pw is None:
                                pw = sync_playwright().start()
                            browser_page.ensure_tab()
                            browser = pw.chromium.connect_over_cdp(
                                os.environ.get("CDP_URL", "http://127.0.0.1:9333"))
                            log("감시용 브라우저 연결")
                        except Exception as e:
                            log(f"브라우저 연결 실패: {type(e).__name__}: {e}")
                            browser = None
                            try:
                                if pw is not None:
                                    pw.stop()
                            except Exception:
                                pass
                            pw = None
                            continue
                    ok, h = check_watch(rule, browser)
                    rule["last_run"] = now.isoformat(timespec="seconds")
                    changed = True
                    if ok:
                        enqueue(rule.get("goal") or f"{rule.get('title')} 확인해줘",
                                rule.get("title", "변화 감지"), "내용이 바뀜")
                    elif int(rule.get("errors") or 0) >= 5:
                        # 계속 못 열면 꺼 두고 솔직하게 알린다.
                        # 켜진 채로 조용히 실패하면 "지켜보고 있다"는 말이 거짓이 된다.
                        rule["enabled"] = False
                        enqueue(
                            f"'{rule.get('title')}' 감시가 계속 실패해서 꺼 두었다. "
                            f"주소 {rule.get('url')} 가 열리지 않는다. "
                            "사용자에게 이 사실을 짧게 알리고, 주소가 맞는지 물어라. "
                            "스스로 새 감시를 만들지 마라.",
                            rule.get("title", "감시 중단"), "연속 실패")
            except Exception as e:
                log(f"규칙 오류 {rule.get('id')}: {type(e).__name__}: {e}")

        if changed:
            save(d)
        time.sleep(30)


if __name__ == "__main__":
    import os as _o, sys as _s
    if _o.environ.get("MACCLE_CANARY_MODE") == "1":
        _s.stderr.write("canary mode: 백그라운드 워커는 실행하지 않습니다\n")
        _s.exit(0)
    main()
