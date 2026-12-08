"""다각도 점검 — 다크모드·레이아웃·이미지·오프라인·캐시·반응형."""
import json
import sys

from playwright.sync_api import sync_playwright

URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8765/"
UA_M = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1")
TABS = ["chat", "idea", "app", "lib", "mem", "goal", "sch", "set"]


def bright_report(pg):
    """밝은 배경을 가진 요소를 찾는다(다크모드에서 흰 면이 남았는지)."""
    return pg.evaluate("""() => {
      const bad = [];
      document.querySelectorAll('body *').forEach(n => {
        const r = n.getBoundingClientRect();
        if (r.width < 8 || r.height < 8) return;
        const cs = getComputedStyle(n);
        if (cs.backgroundColor === 'rgba(0, 0, 0, 0)') return;
        const m = cs.backgroundColor.match(/\\d+/g);
        if (!m) return;
        const lum = 0.299*+m[0] + 0.587*+m[1] + 0.114*+m[2];
        if (lum > 150) bad.push((n.className||n.tagName)+':'+cs.backgroundColor+
          ':'+Math.round(r.width)+'x'+Math.round(r.height));
      });
      return bad.slice(0, 8);
    }""")


def main():
    out = {}
    with sync_playwright() as p:
        b = p.chromium.connect_over_cdp("http://127.0.0.1:9333")

        # --- 1) 다크모드
        ctx = b.new_context(viewport={"width": 393, "height": 852}, user_agent=UA_M,
                            has_touch=True, is_mobile=True,
                            color_scheme="dark", device_scale_factor=3)
        pg = ctx.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)[:150]))
        pg.goto(URL, wait_until="networkidle")
        pg.wait_for_timeout(900)
        out["dark"] = {}
        for t in TABS:
            pg.click(f'#tabbar button[data-tab="{t}"]')
            pg.wait_for_timeout(700)
            out["dark"][t] = bright_report(pg)
        out["dark_errors"] = errs[:3]
        ctx.close()

        # --- 2) 레이아웃 3종 × 탭 8개 (가로 넘침·스크롤)
        sizes = [("folded", 393, 556), ("iphone", 393, 852),
                 ("pc", 1440, 900), ("tablet", 820, 1180)]
        out["layout"] = {}
        for name, w, h in sizes:
            ctx = b.new_context(viewport={"width": w, "height": h}, user_agent=UA_M,
                                has_touch=True, is_mobile=(w < 900))
            pg = ctx.new_page()
            bad = []
            pg.on("pageerror", lambda e: bad.append(str(e)[:100]))
            pg.goto(URL, wait_until="networkidle")
            pg.wait_for_timeout(800)
            for t in TABS:
                pg.click(f'#tabbar button[data-tab="{t}"]')
                pg.wait_for_timeout(600)
                r = pg.evaluate("""() => {
                  const pv = document.querySelector('#pageview');
                  const hdr = document.querySelector('header');
                  return {ox: document.documentElement.scrollWidth >
                              document.documentElement.clientWidth + 2,
                          pvox: pv.scrollWidth > pv.clientWidth + 2,
                          hdrY: Math.round(hdr.getBoundingClientRect().y)};
                }""")
                if r["ox"] or r["pvox"] or r["hdrY"] > 40:
                    bad.append(f"{t}:ox={r['ox']},pvox={r['pvox']},hdrY={r['hdrY']}")
            out["layout"][name] = {"issues": bad[:6], "errors": bad[:3]}
            ctx.close()

        # --- 3) 보관함 이미지 lazy 여부 + 개수
        ctx = b.new_context(viewport={"width": 393, "height": 852}, user_agent=UA_M,
                            has_touch=True, is_mobile=True)
        pg = ctx.new_page()
        imgs = []
        pg.on("request", lambda r: imgs.append(r.url) if "/out/" in r.url else None)
        pg.goto(URL, wait_until="networkidle")
        pg.wait_for_timeout(600)
        pg.click('#tabbar button[data-tab="lib"]')
        pg.wait_for_timeout(2000)
        out["lib_images"] = {"requests": len(imgs),
                             "lazy_attr": pg.evaluate(
                                 "document.querySelectorAll('#libbox img[loading=lazy]').length"),
                             "total_img": pg.evaluate(
                                 "document.querySelectorAll('#libbox img').length")}
        ctx.close()

        # --- 4) 오프라인(서버 응답 없음) 시 화면이 굳는지
        ctx = b.new_context(viewport={"width": 393, "height": 852}, user_agent=UA_M,
                            has_touch=True, is_mobile=True)
        pg = ctx.new_page()
        pg.goto(URL, wait_until="networkidle")
        pg.wait_for_timeout(700)
        pg.route("**/api/**", lambda r: r.abort())
        frozen = []
        for t in ["idea", "lib", "mem", "goal", "sch", "set", "app"]:
            pg.click(f'#tabbar button[data-tab="{t}"]')
            pg.wait_for_timeout(800)
            txt = pg.evaluate("(document.querySelector('#pageview')||{}).innerText||''")
            if "불러오는 중" in txt:
                frozen.append(t)
        out["offline_frozen"] = frozen
        ctx.close()

    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
