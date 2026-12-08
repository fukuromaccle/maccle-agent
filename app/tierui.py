from playwright.sync_api import sync_playwright
import sys

URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8799/"
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1")

JS = """
() => {
  const c = document.querySelector('[id="tier-card"]');
  if (!c) return 'no card';
  c.open = true;
  const sels = document.querySelectorAll('.tiersel');
  return {
    sels: sels.length,
    rows: Array.from(document.querySelectorAll('.tierhead b')).map(x => x.textContent),
    nows: Array.from(document.querySelectorAll('.tiernow')).map(x => x.textContent),
    firstOpts: sels.length ? Array.from(sels[0].options).slice(0, 3).map(o => o.value) : []
  };
}
"""

with sync_playwright() as p:
    b = p.chromium.connect_over_cdp("http://127.0.0.1:9333")
    ctx = b.new_context(viewport={"width": 393, "height": 900}, user_agent=UA,
                        has_touch=True, is_mobile=True)
    pg = ctx.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)[:120]))
    pg.goto(URL, wait_until="networkidle")
    pg.wait_for_timeout(900)
    pg.click('#tabbar button[data-tab="set"]')
    pg.wait_for_timeout(2600)
    print(pg.evaluate(JS))
    print("errors:", errs[:3])
    ctx.close()
