"""mctl web — 크롬 없이 공개 웹페이지 글자만 가져온다.

목적: 단순 공지·기사 읽기에 크롬(스크린샷 + DOM 80개)을 열지 않는다.
JS 가 꼭 필요한 페이지·로그인 벽·차단은 정직하게 need_browser 로 돌려준다.
에이전트는 그때만 크롬을 연다.
"""
from __future__ import annotations

import re

MAX_TEXT = 2500
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36")

# 크롬이 있어야 하는 신호들
BLOCK_MARKS = (
    "cloudflare", "cf-browser-verification", "attention required",
    "checking your browser", "enable javascript", "javascript is required",
    "자바스크립트를 사용", "접속이 차단", "access denied", "403 forbidden",
    "captcha", "보안문자", "자동입력 방지",
)


def _strip_html(html: str) -> tuple[str, str]:
    """(제목, 본문글자) 를 돌려준다. 정규식만 쓰고 bs4 에 기대지 않는다."""
    title = ""
    m = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
    if m:
        title = re.sub(r"\s+", " ", m.group(1)).strip()[:200]
    # script/style/noscript/svg 먼저 제거
    h = re.sub(r"(?is)<(script|style|noscript|svg|iframe)[^>]*>.*?</\1>", " ", html)
    h = re.sub(r"(?is)<!--.*?-->", " ", h)
    # 블록 태그를 줄바꿈으로
    h = re.sub(r"(?i)</?(p|div|br|li|tr|h[1-6]|section|article|header|footer)[^>]*>",
               "\n", h)
    h = re.sub(r"(?s)<[^>]+>", " ", h)
    # 엔티티 최소 처리
    for a, b in (("&nbsp;", " "), ("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"),
                 ("&quot;", '"'), ("&#39;", "'")):
        h = h.replace(a, b)
    h = re.sub(r"[ \t\u00a0]+", " ", h)
    lines = [ln.strip() for ln in h.splitlines()]
    lines = [ln for ln in lines if ln]
    # 같은 줄 반복 제거(메뉴가 여러 번 찍히는 경우)
    seen, out = set(), []
    for ln in lines:
        k = ln[:60]
        if k in seen:
            continue
        seen.add(k)
        out.append(ln)
    return title, "\n".join(out)


def fetch(url: str, timeout: int = 15) -> dict:
    """공개 페이지를 가져와 본문 글자만 돌려준다.

    반환: {"ok": bool, "need_browser": bool, "reason": str, "title": str, "text": str, "url": str}
    """
    url = (url or "").strip()
    if not re.match(r"^https?://", url, re.I):
        return {"ok": False, "need_browser": False,
                "reason": "주소는 http:// 또는 https:// 로 시작해야 한다", "url": url}
    try:
        import httpx
    except Exception as e:
        return {"ok": False, "need_browser": False,
                "reason": "httpx 없음: %s" % e, "url": url}
    headers = {"User-Agent": UA,
               "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
               "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.8"}
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True, headers=headers) as c:
            r = c.get(url)
    except Exception as e:
        return {"ok": False, "need_browser": True,
                "reason": "요청 실패(%s: %s) — 크롬으로 확인해야 한다"
                          % (type(e).__name__, str(e)[:120]),
                "url": url}

    if r.status_code in (401, 403, 429):
        return {"ok": False, "need_browser": True,
                "reason": "HTTP %d — 차단/한도. 크롬으로 확인해야 한다" % r.status_code,
                "url": str(r.url)}
    if r.status_code >= 500:
        return {"ok": False, "need_browser": True,
                "reason": "HTTP %d 서버 오류" % r.status_code, "url": str(r.url)}

    ctype = (r.headers.get("content-type") or "").lower()
    if "json" in ctype:
        return {"ok": True, "need_browser": False, "reason": "",
                "title": "", "text": r.text[:MAX_TEXT], "url": str(r.url)}
    if "html" not in ctype and "text" not in ctype:
        return {"ok": False, "need_browser": True,
                "reason": "HTML 이 아니다(%s) — 크롬으로 열어야 한다" % (ctype or "?"),
                "url": str(r.url)}

    html = r.text or ""
    low = html.lower()
    for m in BLOCK_MARKS:
        if m in low:
            return {"ok": False, "need_browser": True,
                    "reason": "차단/JS 필요 신호('%s') — 크롬으로 확인해야 한다" % m,
                    "url": str(r.url)}

    title, text = _strip_html(html)
    # 본문이 너무 짧으면 JS 렌더 페이지일 가능성이 높다.
    # 80자로 잡는다 — example.com 같은 정상적인 짧은 페이지가 170자라
    # 200자 기준은 멀쩡한 페이지를 크롬으로 밀어냈다(2026-12-09 실측).
    if len(text) < 80:
        return {"ok": False, "need_browser": True,
                "reason": "본문 글자가 %d자뿐 — JS 렌더 페이지로 보인다" % len(text),
                "title": title, "url": str(r.url)}
    return {"ok": True, "need_browser": False, "reason": "",
            "title": title, "text": text[:MAX_TEXT], "url": str(r.url)}


def as_text(url: str) -> str:
    d = fetch(url)
    if d.get("need_browser"):
        return ("크롬 필요: %s\n(이유: %s)\n→ 브라우저 도구로 열어라."
                % (url, d.get("reason", "")))
    if not d.get("ok"):
        return "가져오지 못했다: %s\n(이유: %s)" % (url, d.get("reason", ""))
    head = "제목: %s\n주소: %s\n\n" % (d.get("title") or "(제목 없음)", d.get("url"))
    return head + (d.get("text") or "")
