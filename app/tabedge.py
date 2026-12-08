#!/usr/bin/env python3
"""탭별 엣지케이스 점검 — API 실패·빈 목록·카테고리 0건·빠른 탭 전환.

읽기만 한다(서버 상태를 바꾸지 않는다). 응답을 가로채 흉내만 낸다.
"""
import json
import sys
import time

URL = "http://127.0.0.1:8765/"
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1")
TABS = ["chat", "idea", "app", "lib", "mem", "goal", "sch", "set"]


def run(fail_map, label):
    """fail_map: {경로조각: (status, body)} — 해당 응답을 바꿔치기한다."""
    from playwright.sync_api import sync_playwright
    out = {"label": label, "errors": [], "tab_errors": {}}
    with sync_playwright() as p:
        b = p.chromium.connect_over_cdp("http://127.0.0.1:9333")
        ctx = b.new_context(viewport={"width": 393, "height": 852}, user_agent=UA,
                            has_touch=True, is_mobile=True, device_scale_factor=3)
        pg = ctx.new_page()
        cur = {"tab": "?"}

        def on_err(e):
            out["tab_errors"].setdefault(cur["tab"], []).append(str(e)[:160])

        pg.on("pageerror", on_err)

        def route(r):
            u = r.request.url
            for frag, (st, body) in fail_map.items():
                if frag in u:
                    return r.fulfill(status=st, content_type="application/json",
                                     body=body if isinstance(body, str) else json.dumps(body))
            return r.continue_()

        pg.route("**/api/**", route)
        pg.goto(URL, wait_until="networkidle")
        pg.wait_for_timeout(500)
        for t in TABS:
            cur["tab"] = t
            try:
                pg.click(f'#tabbar button[data-tab="{t}"]')
            except Exception as e:
                out["tab_errors"].setdefault(t, []).append("click:" + str(e)[:80])
                continue
            pg.wait_for_timeout(700)
            # 화면이 '불러오는 중…'에 굳어 있지 않은지
            txt = pg.evaluate("(document.querySelector('#pageview')||{}).innerText||''")
            if "불러오는 중" in txt:
                out["tab_errors"].setdefault(t, []).append("로딩에 굳음")
        # 빠른 탭 전환(연타) — 경합 오류 확인
        cur["tab"] = "rapid"
        for _ in range(3):
            for t in TABS:
                try:
                    pg.click(f'#tabbar button[data-tab="{t}"]')
                except Exception:
                    pass
        pg.wait_for_timeout(900)
        out["after_rapid"] = pg.evaluate(
            "(document.querySelector('#pageview')||{}).innerText||''").replace("\n", " ")[:90]
        ctx.close()
    return out


def main():
    cases = [
        ({}, "정상"),
        ({"/api/goals": (500, {"detail": "boom"}),
          "/api/schedules": (500, {"detail": "boom"}),
          "/api/memory": (500, {"detail": "boom"}),
          "/api/library": (500, {"detail": "boom"}),
          "/api/apps": (500, {"detail": "boom"}),
          "/api/settings": (500, {"detail": "boom"}),
          "/api/ideas": (500, {"detail": "boom"})}, "모든 API 500"),
        ({"/api/goals": (200, {"items": []}),
          "/api/schedules": (200, {"items": []}),
          "/api/apps": (200, {"apps": []}),
          "/api/library": (200, {"items": []}),
          "/api/ideas": (200, {"ok": True, "ideas": [], "categories": []})}, "모든 목록 빈 값"),
        ({"/api/goals": (200, {}), "/api/schedules": (200, {}),
          "/api/memory": (200, {}), "/api/settings": (200, {})}, "필드 없는 빈 응답"),
    ]
    res = []
    for fm, label in cases:
        try:
            res.append(run(fm, label))
        except Exception as e:
            res.append({"label": label, "fatal": f"{type(e).__name__}: {e}"[:200]})
    print(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
