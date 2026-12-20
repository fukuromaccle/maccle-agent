#!/usr/bin/env python3
"""미니앱 — 맥클 콘솔 안에서 쓰는 작은 웹앱.

- 앱 하나 = 폴더 하나: ~/agent/miniapps/<slug>/
    meta.json  {"slug","title","desc","created","updated","icon"}
    index.html 화면(한 파일, 인라인 CSS·JS)
    data.json  사용자가 넣은 기록(앱이 저장)
- 앱은 window.Maccle.load() / Maccle.save(obj) 로 기록을 남긴다(아래 HELPERS 를 자동 주입).
- 만든 앱은 /app/<slug> 로 열린다. 같은 오리진이라 인증 쿠키를 그대로 쓴다.
"""
import json
import re
import time
import unicodedata
from pathlib import Path

import httpx

import os as _os
# 인스턴스마다 데이터 자리가 다르다(게스트는 AGENT_HOME 을 따로 받는다).
import paths as _paths
import config as _cfg
AGENT = _paths.HOME
APPS = AGENT / "miniapps"
SECRETS = AGENT / "secrets"
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
MODEL = None  # 실행 시점의 설정을 따른다(config.model_main)


def _mini_model():
    """미니앱 생성은 완성도가 중요해 pro 를 쓴다. 없으면 main 으로 내려온다."""
    try:
        m = _cfg.model_pro()
        return m or _cfg.model_main()
    except Exception:
        return _cfg.model_main()

HELPERS = """<script>
/* 맥클이 넣어 주는 저장 도우미. 앱은 이걸로 기록을 남긴다. */
window.Maccle = {
  slug: "__SLUG__",
  async load(){
    try{
      const r = await fetch('/api/apps/'+this.slug+'/data');
      if(!r.ok) return null;
      const j = await r.json();
      return j.data ?? null;
    }catch(e){ return null; }
  },
  async save(data){
    const r = await fetch('/api/apps/'+this.slug+'/data', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({data})
    });
    return r.ok;
  },
  back(){ location.href = '/'; }
};
</script>
"""


def _slugify(title: str) -> str:
    s = unicodedata.normalize("NFKD", title or "")
    s = re.sub(r"[^0-9a-zA-Z가-힣]+", "-", s).strip("-").lower()
    if not s:
        s = "app-" + time.strftime("%m%d%H%M%S")
    s = s[:40]
    base, n = s, 2
    while (APPS / s).exists():
        s = f"{base}-{n}"
        n += 1
    return s


def list_apps() -> list:
    out = []
    if not APPS.exists():
        return out
    for d in sorted(APPS.iterdir()):
        if not d.is_dir():
            continue
        meta = d / "meta.json"
        if not meta.exists():
            continue
        try:
            m = json.loads(meta.read_text())
        except Exception:
            continue
        m["slug"] = d.name
        m["has_data"] = (d / "data.json").exists()
        out.append(m)
    out.sort(key=lambda x: x.get("updated") or x.get("created") or 0, reverse=True)
    return out


def get_app(slug: str):
    d = APPS / (slug or "")
    if not re.fullmatch(r"[0-9a-zA-Z가-힣\-]{1,60}", slug or ""):
        return None
    if not (d / "index.html").exists():
        return None
    try:
        meta = json.loads((d / "meta.json").read_text())
    except Exception:
        meta = {"title": slug, "desc": ""}
    meta["slug"] = slug
    return meta


def app_html(slug: str) -> str:
    """저장된 화면에 저장 도우미를 넣어 돌려준다."""
    p = APPS / slug / "index.html"
    html = p.read_text(errors="replace")
    if "window.Maccle" not in html:
        helper = HELPERS.replace("__SLUG__", slug)
        if "</head>" in html:
            html = html.replace("</head>", helper + "</head>", 1)
        else:
            html = helper + html
    return html


def save_app(title: str, desc: str, html: str, icon: str = "🧩", slug: str = "") -> dict:
    slug = slug or _slugify(title)
    d = APPS / slug
    d.mkdir(parents=True, exist_ok=True)
    now = time.time()
    meta_p = d / "meta.json"
    created = now
    if meta_p.exists():
        try:
            created = json.loads(meta_p.read_text()).get("created") or now
        except Exception:
            pass
    meta = {"title": title or slug, "desc": desc or "", "icon": icon or "🧩",
            "created": created, "updated": now}
    meta_p.write_text(json.dumps(meta, ensure_ascii=False, indent=2))
    (d / "index.html").write_text(html)
    if not (d / "data.json").exists():
        (d / "data.json").write_text("{}")
    meta["slug"] = slug
    return meta


def delete_app(slug: str) -> bool:
    import shutil
    d = APPS / (slug or "")
    if not re.fullmatch(r"[0-9a-zA-Z가-힣\-]{1,60}", slug or ""):
        return False
    if not d.exists() or not d.is_dir():
        return False
    shutil.rmtree(d, ignore_errors=True)
    return True


def get_data(slug: str):
    p = APPS / (slug or "") / "data.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text())
    except Exception:
        return None


def set_data(slug: str, data) -> bool:
    d = APPS / (slug or "")
    if not (d / "index.html").exists():
        return False
    (d / "data.json").write_text(json.dumps(data, ensure_ascii=False))
    return True


# ---------- 새 앱 만들기 ----------

PROMPT = """사용자가 원하는 작은 웹앱을 **한 파일 HTML**로 만들어라.
설명: {req}

규칙:
- `<!doctype html>` 로 시작하는 완전한 HTML 한 덩어리만 출력한다. 설명·코드펜스 없이.
- 인라인 <style> 과 <script> 만 쓴다. 외부 라이브러리·CDN·이미지 파일 금지.
- 모바일 우선: 폭 100%, 큰 터치 영역, 폰트 16px 이상, 스크롤 자연스럽게.
- 한국어로 쓴다. 색은 따뜻한 크림(#f5f3ef) 배경 + 검정 글자(#171614) + 강조색 하나.
- **기록 저장**: `await window.Maccle.load()` 로 이전 기록(객체 또는 null)을 읽고,
  바꿀 때마다 `await window.Maccle.save(객체)` 로 저장한다. 앱을 다시 열어도 남아야 한다.
  (window.Maccle 은 맥클이 자동으로 넣어 준다. 직접 fetch 하지 마라.)
- 저장 구조는 단순한 JSON 객체로. 예: {{"items":[{{"id","date","memo","amount"}}]}}
- 삭제·수정이 자연스럽게 되게 만든다. 확인 없이 지우지 말고 한 번 물어라.
- 상단에 앱 제목과 아주 짧은 설명. 하단에 입력 폼 또는 ＋ 단추.
- 빈 상태에는 무엇을 하면 되는지 한 줄 안내.
- 접근성: <label>, 버튼에 aria-label.
"""


def _key():
    try:
        return (SECRETS / "gemini.key").read_text().strip()
    except Exception:
        return ""


def generate(req: str) -> dict:
    key = _key()
    if not key:
        return {"ok": False, "reason": "Gemini 키가 없어요"}
    payload = {
        "contents": [{"role": "user", "parts": [{"text": PROMPT.format(req=req[:800])}]}],
        "generationConfig": {"temperature": 0.4, "maxOutputTokens": 8000},
    }
    try:
        with httpx.Client(timeout=180) as c:
            r = c.post(f"{GEMINI_BASE}/{_mini_model()}:generateContent",
                       params={"key": key}, json=payload)
        if r.status_code != 200:
            return {"ok": False, "reason": f"모델 오류 {r.status_code}"}
        _j = r.json()
        try:
            import telemetry
            telemetry.log_gemini(_j, _mini_model(), caller="miniapps")
        except Exception:
            pass
        cand = (_j.get("candidates") or [{}])[0]
        txt = "".join(p.get("text", "") for p in
                      ((cand.get("content") or {}).get("parts") or []))
    except Exception as e:
        return {"ok": False, "reason": f"{type(e).__name__}"}
    txt = re.sub(r"^```(?:html)?\s*|```\s*$", "", txt.strip(), flags=re.M).strip()
    if "<html" not in txt.lower():
        return {"ok": False, "reason": "화면을 만들지 못했어요"}
    # 제목 뽑기: <title> 또는 첫 h1
    m = re.search(r"<title>(.*?)</title>", txt, re.S | re.I)
    title = (m.group(1).strip() if m else "") or req[:24]
    d = re.search(r"<h1[^>]*>(.*?)</h1>", txt, re.S | re.I)
    if not m and d:
        title = re.sub(r"<[^>]+>", "", d.group(1)).strip()[:24] or title
    title = re.sub(r"\s+", " ", title)[:30]
    meta = save_app(title, req[:120], txt, icon="🧩")
    return {"ok": True, "app": meta}
