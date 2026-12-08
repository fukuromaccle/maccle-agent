"""탭별 실제 동작 점검 — 읽기만 한다(지우기·저장·전송 없음).

각 탭에서 화면이 실제로 그려졌는지, 주요 단추가 있는지, 눌렀을 때
오류가 나지 않는지 본다. 저장·삭제 단추는 누르지 않는다.
"""
import json
import sys

from playwright.sync_api import sync_playwright

URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8765/"
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1")


def main():
    out = {}
    with sync_playwright() as p:
        b = p.chromium.connect_over_cdp("http://127.0.0.1:9333")
        ctx = b.new_context(viewport={"width": 393, "height": 852}, user_agent=UA,
                            has_touch=True, is_mobile=True)
        pg = ctx.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)[:160]))
        pg.goto(URL, wait_until="networkidle")
        pg.wait_for_timeout(900)

        # 1) 기억 탭: 검색·섹션 접기
        pg.click('#tabbar button[data-tab="mem"]'); pg.wait_for_timeout(900)
        errs.clear()
        n_before = pg.evaluate("document.querySelectorAll('#membody .memsec').length")
        pg.fill("#memq", "후쿠오카"); pg.wait_for_timeout(600)
        hit = pg.evaluate("document.querySelectorAll('#membody .memsec').length")
        pg.fill("#memq", ""); pg.wait_for_timeout(500)
        pg.evaluate("(()=>{const h=document.querySelector('.memsec-h'); if(h) h.click();})()")
        pg.wait_for_timeout(400)
        folded = pg.evaluate("document.querySelectorAll('#membody .memsec.folded').length")
        out["mem"] = {"sections": n_before, "search_sections": hit,
                      "folded_after_click": folded, "errors": errs[:3]}

        # 2) 목표 탭: 새 목표 폼 토글
        pg.click('#tabbar button[data-tab="goal"]'); pg.wait_for_timeout(900)
        errs.clear()
        pg.evaluate("toggleForm('goal')"); pg.wait_for_timeout(600)
        has_form = pg.evaluate("!!document.getElementById('g-title')")
        pg.evaluate("toggleForm('goal')"); pg.wait_for_timeout(500)
        out["goal"] = {"form_opens": has_form, "errors": errs[:3]}

        # 3) 예약 탭: 접이식 '지시문 전체 보기'
        pg.click('#tabbar button[data-tab="sch"]'); pg.wait_for_timeout(900)
        errs.clear()
        n_cards = pg.evaluate("document.querySelectorAll('#pageview .card').length")
        dets = pg.evaluate("document.querySelectorAll('#pageview details').length")
        if dets:
            pg.evaluate("(()=>{const d=document.querySelector('#pageview details'); d.open=true;})()")
            pg.wait_for_timeout(300)
        out["sch"] = {"cards": n_cards, "details": dets, "errors": errs[:3]}

        # 4) 앱 탭: 입력창·만들기 단추
        pg.click('#tabbar button[data-tab="app"]'); pg.wait_for_timeout(900)
        errs.clear()
        out["app"] = {"textarea": pg.evaluate("!!document.getElementById('appreq')"),
                      "make_btn": pg.evaluate("!!document.getElementById('appmake')"),
                      "errors": errs[:3]}

        # 5) 보관함: 세그먼트 전환
        pg.click('#tabbar button[data-tab="lib"]'); pg.wait_for_timeout(900)
        errs.clear()
        art = pg.evaluate("document.querySelectorAll('#libbox .libitem').length")
        pg.evaluate("LIB_SEG='media'; libRender()"); pg.wait_for_timeout(500)
        media = pg.evaluate("document.querySelectorAll('#libbox .libitem').length")
        pg.evaluate("LIB_SEG='art'; libRender()"); pg.wait_for_timeout(300)
        out["lib"] = {"artifact_items": art, "media_items": media, "errors": errs[:3]}

        # 6) 설정: 접이식 카드들 열기
        pg.click('#tabbar button[data-tab="set"]'); pg.wait_for_timeout(1800)
        errs.clear()
        dets = pg.evaluate("document.querySelectorAll('#pageview details').length")
        pg.evaluate("document.querySelectorAll('#pageview details').forEach(d=>d.open=true)")
        pg.wait_for_timeout(1200)
        out["set"] = {"details": dets,
                      "tok": pg.evaluate("(document.getElementById('tok-count')||{}).textContent||''"),
                      "svc": pg.evaluate("(document.getElementById('svc-count')||{}).textContent||''"),
                      "errors": errs[:4]}

        # 7) 아이디어: 갈래 탭 클릭
        pg.click('#tabbar button[data-tab="idea"]'); pg.wait_for_timeout(900)
        errs.clear()
        cats = pg.evaluate("document.querySelectorAll('.ideacats button').length")
        pg.evaluate("(()=>{const b=document.querySelectorAll('.ideacats button')[2]; if(b) b.click();})()")
        pg.wait_for_timeout(500)
        shown = pg.evaluate("document.querySelectorAll('#idealist .idea').length")
        more = pg.evaluate("!!document.querySelector('.idea-more')")
        if more:
            pg.click(".idea-more"); pg.wait_for_timeout(500)
        shown2 = pg.evaluate("document.querySelectorAll('#idealist .idea').length")
        out["idea"] = {"cats": cats, "shown": shown, "after_more": shown2,
                       "errors": errs[:3]}
        ctx.close()
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
