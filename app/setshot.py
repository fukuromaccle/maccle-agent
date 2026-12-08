"""설정 탭 화면 캡처 + 카드 목록·간격 실측."""
import sys

from playwright.sync_api import sync_playwright

URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8765/"
OUT = sys.argv[2] if len(sys.argv) > 2 else "/tmp/set.png"
SKIN = sys.argv[3] if len(sys.argv) > 3 else "maccle"
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1")

with sync_playwright() as p:
    b = p.chromium.connect_over_cdp("http://127.0.0.1:9333")
    ctx = b.new_context(viewport={"width": 393, "height": 900}, user_agent=UA,
                        has_touch=True, is_mobile=True, device_scale_factor=2)
    pg = ctx.new_page()
    pg.goto(URL, wait_until="networkidle")
    pg.evaluate("s => { try{localStorage.setItem('skin', s)}catch(e){} }", SKIN)
    pg.reload(wait_until="networkidle")
    pg.wait_for_timeout(1000)
    pg.click('#tabbar button[data-tab="set"]')
    pg.wait_for_timeout(2200)
    print(pg.evaluate("""() => {
      const pv = document.querySelector('#pageview');
      const cards = [...pv.querySelectorAll('.card, details.card')];
      const secs = [...pv.querySelectorAll('.setsec-t')].map(x => x.textContent);
      const list = cards.map(c => {
        const t = c.querySelector('.card-t');
        const r = c.getBoundingClientRect();
        return (t ? t.textContent : '?') + ' h=' + Math.round(r.height);
      });
      return {secs, cardCount: cards.length, list,
              pvH: Math.round(pv.scrollHeight),
              title: (pv.querySelector('.page-h')||{}).textContent};
    }"""))
    pv = pg.query_selector("#pageview")
    pv.screenshot(path=OUT)
    # 전체 페이지도
    pg.screenshot(path=OUT.replace(".png", "_full.png"), full_page=False)
    ctx.close()
