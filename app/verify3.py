"""세 가지 수정 검증 — 제안 카드 버튼 정렬, 설정 묶음, 말풍선 단추 정렬."""
import json
import sys

from playwright.sync_api import sync_playwright

URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8765/"
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1")

with sync_playwright() as p:
    b = p.chromium.connect_over_cdp("http://127.0.0.1:9333")
    ctx = b.new_context(viewport={"width": 393, "height": 852}, user_agent=UA,
                        has_touch=True, is_mobile=True)
    pg = ctx.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)[:150]))
    pg.goto(URL, wait_until="networkidle")
    pg.wait_for_timeout(900)

    # 1) 제안 카드: 시작·압정·삭제가 한 줄에 나란히 있는지
    pg.click('#tabbar button[data-tab="idea"]')
    pg.wait_for_timeout(1100)
    print("idea card:", pg.evaluate("""() => {
      const c = document.querySelector('#idealist .idea');
      if (!c) return 'none';
      const go = c.querySelector('.idea-go').getBoundingClientRect();
      const ics = Array.from(c.querySelectorAll('.idea-ic')).map(b => b.getBoundingClientRect());
      const sameRow = ics.every(r => Math.abs((r.top + r.height/2) - (go.top + go.height/2)) < 3);
      const order = ics.map(r => Math.round(r.left)).join(',');
      return {goW: Math.round(go.width), goH: Math.round(go.height),
              icSize: ics.map(r => Math.round(r.width)+'x'+Math.round(r.height)).join('/'),
              sameRow, iconLefts: order,
              cardW: Math.round(c.getBoundingClientRect().width)};
    }"""))

    # 2) 설정: 묶음 머리글
    pg.click('#tabbar button[data-tab="set"]')
    pg.wait_for_timeout(1800)
    print("setsec:", pg.evaluate("""() => {
      const s = Array.from(document.querySelectorAll('.setsec-t')).map(x => x.textContent);
      return {count: s.length, titles: s};
    }"""))

    # 3) 말풍선 acts: 시각과 단추 중심선이 맞는지
    pg.click('#tabbar button[data-tab="chat"]')
    pg.wait_for_timeout(1400)
    print("acts:", pg.evaluate("""() => {
      const out = [];
      document.querySelectorAll('#log .row .acts').forEach(a => {
        const mt = a.querySelector('.mtime');
        const btns = Array.from(a.querySelectorAll('button'));
        if (!mt || !btns.length) return;
        const m = mt.getBoundingClientRect();
        const diffs = btns.map(x => {
          const r = x.getBoundingClientRect();
          return Math.round((r.top + r.height/2) - (m.top + m.height/2));
        });
        out.push({d: diffs, mh: Math.round(m.height),
                  bh: btns.map(x=>Math.round(x.getBoundingClientRect().height))});
      });
      return {rows: out.length, sample: out.slice(0, 3),
              maxDiff: Math.max(...out.flatMap(o => o.d.map(Math.abs)))};
    }"""))
    print("errors:", errs[:4])
    ctx.close()
