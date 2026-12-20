#!/usr/bin/env python3
"""탭별 전수 점검 — 로딩 시간·콘솔 오류·레이아웃·터치 크기를 한 번에 본다.

읽기만 한다(지우기·저장·결제 없음). 결과는 JSON 으로 찍는다.

사용법: .venv/bin/python tabaudit.py [--shots]
"""
import json
import os
import sys
import time

import paths as _paths

AGENT = _paths.HOME
URL = os.environ.get("MACCLE_CHECK_URL") or "http://127.0.0.1:8765/"
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1")
TABS = ["chat", "idea", "app", "lib", "mem", "goal", "sch", "set"]
SHOTS = AGENT / "logs" / "tabshots"


def main():
    from playwright.sync_api import sync_playwright
    want_shots = "--shots" in sys.argv
    if want_shots:
        SHOTS.mkdir(parents=True, exist_ok=True)

    res = {"tabs": {}, "page_errors": [], "slow": [], "problems": []}
    with sync_playwright() as p:
        b = p.chromium.connect_over_cdp("http://127.0.0.1:9333")
        ctx = b.new_context(viewport={"width": 393, "height": 852}, user_agent=UA,
                            has_touch=True, is_mobile=True, device_scale_factor=3)
        pg = ctx.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append("pageerror:" + str(e)[:200]))
        pg.on("console", lambda m: errs.append("console:" + m.text[:200])
              if m.type == "error" else None)
        reqs = []
        pg.on("request", lambda r: reqs.append(r.url))
        fails = []
        pg.on("response", lambda r: fails.append(f"{r.status} {r.url.split('8765')[-1]}")
              if r.status >= 400 else None)

        t0 = time.time()
        pg.goto(URL, wait_until="networkidle")
        res["boot_ms"] = round((time.time() - t0) * 1000)
        pg.wait_for_timeout(600)

        for t in TABS:
            errs.clear(); fails.clear(); reqs.clear()
            t0 = time.time()
            pg.click(f'#tabbar button[data-tab="{t}"]')
            # 탭이 그릴 때까지(빈 화면이 아니게 될 때까지) 최대 8초
            waited = 0
            while waited < 8000:
                n = pg.evaluate("document.querySelectorAll('#pageview > *').length")
                if t == "chat" or n:
                    break
                pg.wait_for_timeout(100)
                waited += 100
            pg.wait_for_timeout(250)
            ms = round((time.time() - t0) * 1000)
            info = pg.evaluate("""() => {
                const pv = document.querySelector('#pageview');
                const out = {kids: pv.querySelectorAll('*').length,
                             scrollH: pv.scrollHeight, clientH: pv.clientHeight,
                             canScroll: pv.scrollHeight > pv.clientHeight + 2,
                             text: (pv.innerText||'').slice(0,120)};
                // 터치 목표가 너무 작은 단추
                const small = [];
                pv.querySelectorAll('button, a[href], .chip').forEach(b => {
                    const r = b.getBoundingClientRect();
                    if (r.width > 0 && r.height > 0 && (r.height < 28 || r.width < 24)) {
                        small.push((b.innerText||b.className||'?').trim().slice(0,18)
                                   + ':' + Math.round(r.width) + 'x' + Math.round(r.height));
                    }
                });
                out.small = small.slice(0, 6);
                // 화면 밖으로 넘치는 요소(가로 스크롤)
                out.overflowX = pv.scrollWidth > pv.clientWidth + 2;
                return out;
            }""")
            info["ms"] = ms
            info["errors"] = errs[:4]
            info["http_fails"] = fails[:4]
            info["reqs"] = [u.split("8765")[-1] for u in reqs if "8765" in u][:12]
            res["tabs"][t] = info
            if ms > 1200:
                res["slow"].append(f"{t}: {ms}ms")
            if errs:
                res["problems"].append(f"{t}: 오류 {errs[0]}")
            if info["small"]:
                res["problems"].append(f"{t}: 작은 터치목표 {len(info['small'])}개")
            if info["overflowX"]:
                res["problems"].append(f"{t}: 가로 넘침")
            if want_shots:
                pg.screenshot(path=str(SHOTS / f"{t}.png"), full_page=False)

        # 대화 탭 실제 스크롤 가능한지
        pg.click('#tabbar button[data-tab="chat"]')
        pg.wait_for_timeout(400)
        res["chat"] = pg.evaluate("""() => {
            const l = document.querySelector('#log');
            return {rows: l.querySelectorAll('.row').length,
                    scrollH: l.scrollHeight, clientH: l.clientHeight,
                    atBottom: Math.abs(l.scrollHeight - l.clientHeight - l.scrollTop) < 30};
        }""")
        res["page_errors"] = errs[:6]
        ctx.close()

    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
