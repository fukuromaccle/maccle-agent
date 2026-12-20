from playwright.sync_api import sync_playwright
import sys

URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8799/"
OUT = sys.argv[2] if len(sys.argv) > 2 else "/tmp/tok.png"
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1")

JS = """
() => {
  const t = document.querySelector('[id="tok-card"]');
  const c = document.querySelector('[id="tier-card"]');
  if (t) t.open = true;
  if (c) c.open = true;
  return {
    tokCard: !!t, tierCard: !!c,
    modelRows: document.querySelectorAll('.tok-mrow').length,
    firstModel: (document.querySelector('.tok-mrow')||{}).innerText,
    priceTags: Array.from(document.querySelectorAll('.tierprice')).map(x=>x.textContent),
    firstOpt: (document.querySelector('.tiersel option:nth-child(2)')||{}).textContent,
  };
}
"""

with sync_playwright() as p:
    b = p.chromium.connect_over_cdp("http://127.0.0.1:9333")
    ctx = b.new_context(viewport={"width": 393, "height": 1000}, user_agent=UA,
                        has_touch=True, is_mobile=True, device_scale_factor=2)
    pg = ctx.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)[:120]))
    pg.goto(URL, wait_until="networkidle")
    pg.wait_for_timeout(900)
    pg.click('#tabbar button[data-tab="set"]')
    pg.wait_for_timeout(2800)
    print(pg.evaluate(JS))
    print("errors:", errs[:3])
    # 토큰 카드 위치로 스크롤해서 캡처
    pg.evaluate("""() => {
      const t = document.querySelector('[id="tok-card"]');
      if (t) t.scrollIntoView({block: 'start'});
    }""")
    pg.wait_for_timeout(500)
    pg.screenshot(path=OUT)
    ctx.close()
