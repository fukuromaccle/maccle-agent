"""두 테마의 뼈대(위치·크기)가 같은지 실측 비교."""
import json
import sys

from playwright.sync_api import sync_playwright

URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8765/"
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1")

JS = """
() => {
  const g = s => { const n = document.querySelector(s); if (!n) return null;
    const r = n.getBoundingClientRect();
    return [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)]; };
  return {
    header: g('header'),
    tabbar: g('#tabbar'),
    tab0: g('#tabbar button'),
    log: g('#log'),
    composer: g('#composer'),
    cbox: g('#cbox'),
    page: g('#pageview'),
    rail: getComputedStyle(document.documentElement).getPropertyValue('--rail').trim(),
  };
}
"""

SIZES = [("phone", 393, 852, True), ("folded", 393, 556, True),
         ("tablet", 820, 1180, True), ("pc", 1440, 900, False)]

with sync_playwright() as p:
    b = p.chromium.connect_over_cdp("http://127.0.0.1:9333")
    res = {}
    for name, w, h, mob in SIZES:
        for skin in ("maccle", "pickle"):
            ctx = b.new_context(viewport={"width": w, "height": h}, user_agent=UA,
                                has_touch=mob, is_mobile=mob)
            pg = ctx.new_page()
            pg.goto(URL, wait_until="networkidle")
            pg.evaluate("s => { try{localStorage.setItem('skin', s)}catch(e){} }", skin)
            pg.reload(wait_until="networkidle")
            pg.wait_for_timeout(800)
            res.setdefault(name, {})[skin] = pg.evaluate(JS)
            ctx.close()

    print(json.dumps(res, ensure_ascii=False, indent=1))
    print("\n=== 차이 ===")
    for name, d in res.items():
        a, c = d["maccle"], d["pickle"]
        diffs = [k for k in a if a[k] != c[k]]
        if diffs:
            for k in diffs:
                print(f"{name}/{k}: maccle={a[k]} pickle={c[k]}")
        else:
            print(f"{name}: 같음")
