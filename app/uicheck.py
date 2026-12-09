#!/usr/bin/env python3
"""화면 점검 — 콘솔 오류 없이 뜨는지, 핵심 부품이 다 있는지 본다.

페이지가 통째로 깨지는 사고(스타일 안에 스크립트가 섞이거나, JS 가 중간에 끊겨
코드가 화면에 그대로 찍히는 것)를 잡기 위한 검사다. 2026-12-03 실제 사고 뒤 추가.

사용법: .venv/bin/python uicheck.py
결과: ~/agent/logs/uicheck-<시각>.json
"""
import json
import os
import sys
import time
from pathlib import Path

import paths as _paths
AGENT = _paths.HOME
URL = os.environ.get("MACCLE_CHECK_URL") or "http://127.0.0.1:8765/"
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1")

REQUIRED = {
    "#menu-btn": "머리글 메뉴",
    "#reload-btn": "새로고침",
    "#search-btn": "대화 검색",
    "#goal": "입력창",
    "#send": "보내기",
    "#tabbar": "탭바",
    "#drawer": "서랍",
    "#appview": "미니앱 화면",
}
TABS = ["chat", "idea", "app", "mem", "goal", "sch", "set"]


def main():
    from playwright.sync_api import sync_playwright

    errors, fails, missing = [], [], []
    with sync_playwright() as p:
        b = p.chromium.connect_over_cdp("http://127.0.0.1:9333")
        ctx = b.new_context(viewport={"width": 393, "height": 852}, user_agent=UA,
                            has_touch=True, is_mobile=True, device_scale_factor=3)
        pg = ctx.new_page()
        pg.on("pageerror", lambda e: errors.append(str(e)[:200]))
        pg.on("console", lambda m: errors.append("console:" + m.text[:200])
              if m.type == "error" else None)
        pg.on("response", lambda r: fails.append(f"{r.status} {r.url.split('8765')[-1]}")
              if r.status >= 400 else None)
        # 서버가 막 뜬 직후면 정적 파일 하나가 잠깐 404 로 떨어진다.
        # 그것 하나로 배포를 통째로 막지 않도록, 404 만 있으면 한 번 더 뜬다
        # (2026-12-08: 이 오탐 때문에 정상 배포가 중단됨).
        pg.goto(URL, wait_until="networkidle")
        pg.wait_for_timeout(900)
        if fails and not errors and all(f.startswith("404 ") for f in fails):
            errors.clear(); fails.clear(); missing.clear()
            pg.wait_for_timeout(1500)
            pg.goto(URL, wait_until="networkidle")
            pg.wait_for_timeout(1200)

        # 1) 페이지가 정상 문서인지 (스크립트가 화면에 찍히면 여기서 걸린다)
        if pg.evaluate("document.body.innerText.includes('function ')"):
            missing.append("자바스크립트 코드가 화면에 보임(스크립트 깨짐)")
        header_y = pg.evaluate("Math.round(document.querySelector('header').getBoundingClientRect().y)")
        if header_y > 40:
            missing.append(f"머리글이 아래로 밀림 (y={header_y})")

        # 2) 핵심 부품
        for sel, name in REQUIRED.items():
            if pg.locator(sel).count() == 0:
                missing.append(name + " 없음")

        # 3) 탭 전부 그려지는지
        for t in TABS:
            pg.click(f'#tabbar button[data-tab="{t}"]')
            pg.wait_for_timeout(600)
            if t != "chat" and pg.locator("#pageview > *").count() == 0:
                missing.append(f"{t} 탭이 비어 있음")
            # 문자열을 닫는 세미콜론이 빠지면 renderUpdate() 반환값(undefined)이
            # HTML 에 이어 붙어 화면 맨 아래에 글자로 찍힌다. 문법 검사로는 안 잡힌다.
            # (2026-12-09 실제 사고)
            if pg.evaluate("document.body.innerText.includes('undefined')"):
                missing.append(f"{t} 탭에 'undefined' 글자가 보임(문자열 조기 종료 의심)")

        # 3-1) 레이아웃 점검.
        # 배포 게이트는 '지금 활성 슬롯(옛 코드)'을 검사하므로, 새 기능이
        # 없다고 실패시키면 안 된다(그러면 새 UI 배포가 영영 안 된다).
        # 스킨이 피클이면 헤더가 둥근 카드인지만 보고, 없으면 건너뛴다.
        skin = pg.evaluate("document.documentElement.getAttribute('data-skin')")
        if skin == "pickle":
            hdr = pg.evaluate("""() => {
                const h = document.querySelector('header');
                if (!h) return null;
                return getComputedStyle(h).borderRadius;
            }""")
            if hdr in ("0px", ""):
                missing.append("피클 헤더가 둥근 카드가 아님(테두리 반경 0)")
        # 보관함 세그먼트는 새 UI 에만 있다. 있으면 2개인지 본다.
        pg.click('#tabbar button[data-tab="lib"]')
        pg.wait_for_timeout(500)
        segn = pg.locator("#libseg button").count()
        if segn and segn < 2:
            missing.append("보관함 세그먼트가 2개 미만")

        # 4) 말풍선 동작 단추
        pg.click('#tabbar button[data-tab="chat"]')
        pg.wait_for_timeout(700)
        if pg.locator("#log .row.ai .acts button", has_text="복사").count() == 0:
            missing.append("복사 단추 없음")

        ctx.close()

    ok = not errors and not fails and not missing
    out = {"ok": ok, "errors": errors[:5], "http_fails": fails[:5],
           "missing": missing[:8], "ts": time.time()}
    logs = AGENT / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    path = logs / f"uicheck-{time.strftime('%m%d-%H%M')}.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2))
    print(json.dumps(out, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
