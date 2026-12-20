from playwright.sync_api import sync_playwright
URL = "http://127.0.0.1:8765/"
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1")
with sync_playwright() as p:
    b = p.chromium.connect_over_cdp("http://127.0.0.1:9333")
    ctx = b.new_context(viewport={"width": 393, "height": 852}, user_agent=UA,
                        has_touch=True, is_mobile=True)
    pg = ctx.new_page()
    pg.goto(URL, wait_until="networkidle")
    pg.wait_for_timeout(1200)
    print("dedupe exists:", pg.evaluate("typeof dedupeDaysep"))
    pg.evaluate("document.getElementById('log').scrollTop=0")
    pg.wait_for_timeout(600)
    if pg.evaluate("!!document.querySelector('.lm-btn')"):
        pg.click(".lm-btn")
        pg.wait_for_timeout(1200)
    js = """() => {
      const kids = Array.from(document.getElementById('log').children);
      const out = [];
      for (let i = 0; i < kids.length; i++) {
        const cl = kids[i].className || '';
        if (cl.indexOf('daysep') >= 0 || cl.indexOf('lm') >= 0) {
          out.push(i + ':' + cl + '=' + (kids[i].textContent || '').slice(0, 14));
        }
      }
      return out.join(' | ');
    }"""
    print("seps:", pg.evaluate(js))
    ctx.close()
