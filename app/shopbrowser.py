#!/usr/bin/env python3
"""상품 가격 검색 — 브라우저로 네이버 쇼핑/다나와를 읽는다.

네이버 쇼핑 검색 API 는 2026-07-31 종료됐고, 대체 API(NAVER API HUB)는
네이버클라우드 결제수단 등록이 필요하다. 그래서 이미 로그인돼 있는
크롬으로 실제 검색 결과를 읽는다.

클래스 이름이 해시로 바뀌므로 **접두어 매칭**([class*=product_item__])만 쓴다.
"""
import json
import os
import re
import time
import urllib.parse
from pathlib import Path

import paths as _paths
AGENT = _paths.HOME
CACHE = AGENT / "state" / "shop_cache.json"

NAVER = "https://search.shopping.naver.com/search/all?query="
DANAWA = "https://search.danawa.com/dsearch.php?query="


def _won(s):
    m = re.search(r"([0-9][0-9,]*)\s*원", s or "")
    return int(m.group(1).replace(",", "")) if m else 0


def _cache_load():
    if CACHE.exists():
        try:
            return json.loads(CACHE.read_text())
        except Exception:
            return {}
    return {}


def _cache_save(d):
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    if len(d) > 200:
        for k in list(d)[:len(d) - 200]:
            d.pop(k, None)
    CACHE.write_text(json.dumps(d, ensure_ascii=False))
    CACHE.chmod(0o600)


NAVER_JS = r"""
(limit) => {
  const out = [];
  const cards = document.querySelectorAll('[class*="product_item__"]');
  for (const c of cards) {
    if (out.length >= limit) break;
    const a = c.querySelector('a[href*="search.shopping.naver.com"]') ||
              c.querySelector('a[href]');
    const titleEl = c.querySelector('[class*="product_title__"], [class*="basicList_title__"]');
    const priceEl = c.querySelector('[class*="price_num__"], [class*="price__"] strong, strong[class*="price"]');
    const mallEl = c.querySelector('[class*="product_mall__"], [class*="mall_name"], [class*="basicList_mall__"]');
    let title = titleEl ? titleEl.innerText.trim() : '';
    if (!title && a) title = (a.getAttribute('title') || a.innerText || '').trim().split('\n')[0];
    let price = priceEl ? priceEl.innerText.trim() : '';
    if (!price) {
      const m = c.innerText.match(/[0-9][0-9,]*\s*원/);
      price = m ? m[0] : '';
    }
    if (!title || !price) continue;
    out.push({title: title.slice(0, 120), price: price,
              mall: mallEl ? mallEl.innerText.trim().slice(0, 40) : '',
              link: a ? a.href : ''});
  }
  return out;
}
"""

DANAWA_JS = r"""
(limit) => {
  const out = [];
  const cards = document.querySelectorAll('[class*="prod_item"], [class*="product_item"], li[id^="productItem"]');
  for (const c of cards) {
    if (out.length >= limit) break;
    const a = c.querySelector('a[href*="prod.danawa.com"], a[href*="danawa.com"]');
    const nm = c.querySelector('[class*="prod_name"], [class*="product_name"]');
    const pr = c.querySelector('[class*="price_sect"], [class*="price"] strong, strong');
    const title = nm ? nm.innerText.trim().split('\n')[0] : '';
    const price = pr ? pr.innerText.trim() : '';
    if (!title || !pr) continue;
    out.push({title: title.slice(0, 120), price: price,
              mall: '다나와', link: a ? a.href : ''});
  }
  return out;
}
"""


def _scrape(page, url, js, limit, wait=4500, scrolls=3):
    page.goto(url, wait_until="load", timeout=45000)
    page.wait_for_timeout(wait)
    for _ in range(scrolls):
        page.mouse.wheel(0, 1600)
        page.wait_for_timeout(1200)
    return page.evaluate(js, limit)


def search(query, limit=10, site="naver", page=None):
    """site: naver | danawa | both

    page 를 넘기면 이미 열린 탭을 그대로 쓴다. 에이전트가 sync_playwright
    블록 안에서 부를 때 여기서 또 열면 "Sync API inside the asyncio loop"
    로 죽는다(2026-12-03 실측). 그래서 재사용이 기본 경로다.
    """
    key = "%s|%s|%d" % (site, query, limit)
    c = _cache_load()
    if key in c and time.time() - c[key]["t"] < 900:
        return c[key]["v"]

    q = urllib.parse.quote(query)
    items = []
    errors = []
    _ctx = None
    own = False
    if page is None:
        import browser_page
        from playwright.sync_api import sync_playwright
        browser_page.ensure_tab()
        _ctx = sync_playwright().start()
        b = _ctx.chromium.connect_over_cdp(browser_page.CDP)
        pg = b.contexts[0].new_page()
        own = True
    else:
        pg = page
    try:
        if site in ("naver", "both"):
            try:
                rows = _scrape(pg, NAVER + q, NAVER_JS, limit)
                for r in rows:
                    r["site"] = "네이버"
                items += rows
            except Exception as e:
                errors.append("네이버: %s" % type(e).__name__)
        if site in ("danawa", "both") and len(items) < limit:
            try:
                rows = _scrape(pg, DANAWA + q, DANAWA_JS, limit - len(items))
                for r in rows:
                    r["site"] = "다나와"
                items += rows
            except Exception as e:
                errors.append("다나와: %s" % type(e).__name__)
    finally:
        if own:
            try:
                pg.close()
            except Exception:
                pass
            try:
                _ctx.stop()
            except Exception:
                pass

    for it in items:
        it["won"] = _won(it.get("price", ""))
        # "최저\n298,990원\n배송비\n무료\n판매처 25" → "298,990원" + 배송비 표시
        raw = it.get("price") or ""
        free = "배송비\n무료" in raw or "배송비 무료" in raw
        it["price"] = format(it["won"], ",") + "원"
        it["shipping"] = "무료배송" if free else ""
        m = re.search(r"판매처\s*(\d+)", raw)
        it["sellers"] = int(m.group(1)) if m else 0
        # 광고 리다이렉트 링크는 길어서 못 읽는다. 검색 주소로 대신한다.
        if "cr.shopping.naver.com" in (it.get("link") or ""):
            it["link"] = ""
    items = [i for i in items if i["won"] > 0]
    items.sort(key=lambda i: i["won"])
    if items:
        lo = items[0]["won"]
        for i in items:
            if i["won"] == lo:
                i["is_lowest"] = True

    result = {"query": query, "items": items, "errors": errors,
              "lowest": items[0]["won"] if items else 0,
              "highest": items[-1]["won"] if items else 0}
    if items:
        c[key] = {"t": time.time(), "v": result}
        _cache_save(c)
    return result


if __name__ == "__main__":
    import sys
    q = " ".join(sys.argv[1:]) or "무선 이어폰"
    print(json.dumps(search(q, 8), ensure_ascii=False, indent=2))
