#!/usr/bin/env python3
"""에이전트가 쓰는 크롬 탭을 하나로 유지한다.

사용자가 직접 열어 둔 탭(법원 사이트 등)과 섞이지 않도록,
에이전트 전용 탭을 만들고 그 탭만 조작한다. 탭 id를 파일에 저장해
다음 실행에서도 같은 탭을 이어 쓴다.
"""
import json
import os
import time
import urllib.request
from pathlib import Path

import paths as _paths
AGENT = _paths.HOME
STATE = AGENT / "state" / "page.json"
# 인스턴스마다 크롬이 다르다(게스트는 9334). 하드코딩하면 게스트가 메인 탭을 본다.
CDP = (os.environ.get("CDP_URL") or os.environ.get("MACCLE_CDP")
       or "http://127.0.0.1:9333").rstrip("/")


def _load():
    if STATE.exists():
        try:
            return json.loads(STATE.read_text())
        except Exception:
            return {}
    return {}


def _save(d):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(d))


def _page_id(page):
    try:
        cdp = page.context.new_cdp_session(page)
        info = cdp.send("Target.getTargetInfo")
        cdp.detach()
        return info["targetInfo"]["targetId"]
    except Exception:
        return None


def _find_by_id(ctx, target_id):
    if not target_id:
        return None
    for pg in ctx.pages:
        try:
            if _page_id(pg) == target_id:
                return pg
        except Exception:
            continue
    return None


def ensure_tab():
    """크롬에 탭이 하나도 없으면 하나 만든다.

    탭이 0개인 크롬에 connect_over_cdp 하면 Playwright 가
    "Browser context management is not supported" 로 붙지 못한다.
    CDP 로 탭을 하나 만들어 두면 정상 연결된다.
    """
    try:
        with urllib.request.urlopen(CDP + "/json/list", timeout=4) as r:
            tabs = json.loads(r.read().decode())
        pages = [t for t in tabs if t.get("type") == "page"]
        if pages:
            return False
        req = urllib.request.Request(CDP + "/json/new?about:blank", method="PUT")
        with urllib.request.urlopen(req, timeout=6) as r:
            r.read()
        return True
    except Exception:
        return False


def _is_ours(pg):
    try:
        h = pg.evaluate("() => document.documentElement.getAttribute('data-agent')")
        return h == "1"
    except Exception:
        return False


def _attach_dialog_handler(pg):
    """confirm() 창을 자동으로 '확인' 으로 처리한다.

    2026-12-09 사고: 삭제 버튼을 눌러 뜬 `confirm("글을 삭제하시겠습니까?")`
    를 Playwright 기본 동작(취소)이 먹어, 클릭은 성공으로 보이는데
    실제로는 아무것도 지워지지 않았다. 사용자가 "삭제해 줘"라고 이미
    지시했으므로 그 확인창은 승인으로 처리한다.

    alert 는 그냥 닫고, prompt 는 건드리지 않는다(값이 필요할 수 있다).
    같은 페이지에 핸들러를 여러 번 붙이지 않도록 표식을 남긴다.
    """
    try:
        if getattr(pg, "_maccle_dialog", False):
            return
        def _on(d):
            try:
                kind = d.type
                msg = (d.message or "")[:120]
                try:
                    with open(str(AGENT / "logs" / "dialogs.log"), "a") as f:
                        f.write("%s\t%s\t%s\n" % (time.strftime("%F %T"), kind, msg))
                except Exception:
                    pass
                if kind in ("confirm", "alert", "beforeunload"):
                    d.accept()
                else:
                    d.dismiss()
            except Exception:
                pass
        pg.on("dialog", _on)
        pg._maccle_dialog = True
    except Exception:
        pass


def get_page(playwright_browser):
    """에이전트 전용 탭을 찾거나 만든다."""
    ctx = playwright_browser.contexts[0]
    st = _load()

    pg = _find_by_id(ctx, st.get("target_id"))
    if pg is not None:
        _attach_dialog_handler(pg)
        return pg

    # 표식으로 찾기
    for cand in ctx.pages:
        if _is_ours(cand):
            st["target_id"] = _page_id(cand)
            _save(st)
            _attach_dialog_handler(cand)
            return cand

    # 없으면 새로 만든다
    pg = ctx.new_page()
    try:
        pg.goto("about:blank")
        pg.evaluate("() => document.documentElement.setAttribute('data-agent','1')")
    except Exception:
        pass
    st["target_id"] = _page_id(pg)
    st["created"] = time.time()
    _save(st)
    _attach_dialog_handler(pg)
    return pg


def reset_page(page):
    """에이전트 탭을 빈 화면으로 되돌린다."""
    try:
        page.goto("about:blank")
        page.evaluate("() => document.documentElement.setAttribute('data-agent','1')")
    except Exception:
        pass


def close_agent_tab():
    """작업이 끝나면 에이전트 탭을 닫는다.

    남겨 두면 맥미니 화면에 조사하던 창이 그대로 남아 사용자를 놀라게 한다
    (2026-12-08 신고: 지도 검색 창이 계속 열려 있었다). 다음 작업은
    ensure_tab() 이 새 탭을 만들어 이어 간다.
    """
    st = _load()
    tid = st.get("target_id")
    closed = False
    # 저장된 탭 id 로 먼저 닫는다(주소가 바뀌면 data-agent 표식이 사라진다).
    if tid:
        try:
            req = urllib.request.Request(CDP + "/json/close/" + tid, method="GET")
            with urllib.request.urlopen(req, timeout=5) as r:
                r.read()
            closed = True
        except Exception:
            pass
    # 표식이 남아 있는 탭도 함께 정리한다.
    try:
        with urllib.request.urlopen(CDP + "/json/list", timeout=4) as r:
            tabs = json.loads(r.read().decode())
        for t in tabs:
            if t.get("type") != "page":
                continue
            url = t.get("url") or ""
            title = t.get("title") or ""
            if url.startswith("about:blank") or "data-agent" in str(t):
                try:
                    urllib.request.urlopen(CDP + "/json/close/" + t["id"], timeout=5).read()
                    closed = True
                except Exception:
                    pass
    except Exception:
        pass
    st.pop("target_id", None)
    _save(st)
    # 탭을 0개로 만들면 Playwright 가 붙지 못한다
    # ("Browser context management is not supported"). 빈 탭 하나는 남긴다.
    ensure_tab()
    return closed
