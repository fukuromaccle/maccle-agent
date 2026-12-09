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


def fetch(url: str, timeout: int = 15, max_text: int = MAX_TEXT) -> dict:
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
                "title": "", "text": r.text[:max_text], "url": str(r.url)}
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
            "title": title, "text": text[:max_text], "url": str(r.url)}


def fetch_via_browser(url: str, timeout: int = 60, max_text: int = MAX_TEXT) -> dict:
    """크롬(CDP)의 세션으로 요청한다. httpx 가 202/403 으로 막는 사이트용.

    sfport.com 은 curl·httpx 에 202 + 0바이트를 주지만 브라우저 컨텍스트로는
    정상 200 을 준다(2026-12-09 실측). PDF 바이트를 받아 텍스트만 돌려준다.
    """
    url = (url or "").strip()
    if not re.match(r"^https?://", url, re.I):
        return {"ok": False, "need_browser": True,
                "reason": "주소는 http(s)로 시작해야 한다", "url": url}
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        return {"ok": False, "need_browser": True,
                "reason": "playwright 없음: %s" % e, "url": url}
    try:
        with sync_playwright() as pw:
            b = pw.chromium.connect_over_cdp("http://127.0.0.1:9333")
            ctx = b.contexts[0]
            r = ctx.request.get(url, timeout=timeout * 1000)
            status = r.status
            body = r.body()
            ctype = (r.headers.get("content-type") or "").lower()
    except Exception as e:
        return {"ok": False, "need_browser": True,
                "reason": "브라우저 요청 실패(%s: %s)" % (type(e).__name__, str(e)[:100]),
                "url": url}
    if status >= 400 or not body:
        return {"ok": False, "need_browser": True,
                "reason": "HTTP %d · %d bytes — 크롬 화면으로 봐야 한다" % (status, len(body)),
                "url": url}

    if "pdf" in ctype or body[:4] == b"%PDF":
        txt = _pdf_text(body)
        if not txt:
            return {"ok": False, "need_browser": True,
                    "reason": "PDF 인데 글자를 뽑지 못했다(스캔본일 수 있다)", "url": url}
        return {"ok": True, "need_browser": False, "reason": "",
                "title": "(PDF)", "text": txt[:max_text], "url": url}

    html = body.decode("utf-8", "replace")
    title, text = _strip_html(html)
    if len(text) < 80:
        return {"ok": False, "need_browser": True,
                "reason": "본문 글자가 %d자뿐" % len(text), "title": title, "url": url}
    return {"ok": True, "need_browser": False, "reason": "",
            "title": title, "text": text[:max_text], "url": url}


def _pdf_text(data: bytes) -> str:
    """PDF 바이트에서 글자만 뽑는다. 라이브러리가 없으면 빈 문자열."""
    try:
        import io
        try:
            import pdfplumber
            with pdfplumber.open(io.BytesIO(data)) as pdf:
                out = []
                for pg in pdf.pages[:20]:
                    out.append(pg.extract_text() or "")
                return "\n".join(x for x in out if x).strip()
        except ImportError:
            pass
        try:
            import pypdf
            rd = pypdf.PdfReader(io.BytesIO(data))
            out = [(pg.extract_text() or "") for pg in rd.pages[:20]]
            return "\n".join(x for x in out if x).strip()
        except ImportError:
            pass
        # 마지막 수단: 압축 스트림을 풀어 괄호 글자만 건진다(정확도 낮음)
        import re as _re, zlib
        chunks = []
        for m in _re.finditer(rb"stream\r?\n(.*?)endstream", data, _re.S):
            raw = m.group(1)
            try:
                raw = zlib.decompress(raw)
            except Exception:
                pass
            for t in _re.findall(rb"\((?:[^()\\]|\\.)*\)", raw):
                try:
                    chunks.append(t[1:-1].decode("latin-1"))
                except Exception:
                    pass
        return " ".join(chunks)[:6000]
    except Exception:
        return ""


def as_text(url: str) -> str:
    d = fetch(url)
    if d.get("need_browser"):
        return ("크롬 필요: %s\n(이유: %s)\n→ 브라우저 도구로 열어라."
                % (url, d.get("reason", "")))
    if not d.get("ok"):
        return "가져오지 못했다: %s\n(이유: %s)" % (url, d.get("reason", ""))
    head = "제목: %s\n주소: %s\n\n" % (d.get("title") or "(제목 없음)", d.get("url"))
    return head + (d.get("text") or "")
