#!/usr/bin/env python3
"""에이전트 탭의 화면을 2초마다 live.jpg 로 저장한다.

- 엉뚱한 탭(사용자가 열어 둔 사이트)을 찍지 않는다. 에이전트 탭만 찍는다.
- 에이전트 탭이 비어 있으면 흰 화면 대신 안내 그림을 만든다.
"""
import io
import json
import time
import os as _os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import sync_playwright

import browser_page

import paths as _paths
AGENT = _paths.HOME
OUT = AGENT / "out"
OUT.mkdir(parents=True, exist_ok=True)
TARGET = OUT / "live.jpg"


def placeholder(msg="아직 하는 일이 없어요.\n아래에 시키고 싶은 일을 적어 주세요."):
    img = Image.new("RGB", (900, 480), (247, 246, 243))
    d = ImageDraw.Draw(img)
    try:
        f = ImageFont.truetype("/System/Library/Fonts/AppleSDGothicNeo.ttc", 26)
    except Exception:
        f = ImageFont.load_default()
    lines = msg.split("\n")
    y = 200
    for ln in lines:
        try:
            w = d.textlength(ln, font=f)
        except Exception:
            w = 600
        d.text(((900 - w) / 2, y), ln, fill=(150, 145, 138), font=f)
        y += 42
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=80)
    return buf.getvalue()


RUNNING = AGENT / "state" / "running.json"


HANDOFF = AGENT / "handoff"
META = AGENT / "state" / "shotmeta.json"


def _handoff_pending() -> bool:
    """사람 차례를 기다리는 중인가.

    이때는 작업이 '도는 중'은 아니지만, 사용자가 화면을 보면서 직접
    로그인해야 한다. 화면 갱신을 멈추면 사용자는 멈춘 그림을 보게 된다.
    """
    try:
        return any(HANDOFF.glob("req-*.json")) or any(HANDOFF.glob("cred-*.json"))
    except Exception:
        return False


def _waiting_pending() -> bool:
    """사람이 화면을 직접 다루는 중(직접 조작·캡차 답 입력 등)에도 계속 찍는다."""
    try:
        return any((AGENT / "waiting").glob("*.json"))
    except Exception:
        return False


def busy() -> bool:
    """지금 작업이 실제로 도는 중인지. 안 도는데 2초마다 화면을 찍으면
    크롬과 디스크만 계속 쓰게 된다(밤새 켜 두는 기계라 이게 쌓인다)."""
    try:
        if _handoff_pending() or _waiting_pending():
            return True
        if not RUNNING.exists():
            return False
        d = json.loads(RUNNING.read_text())
        return time.time() - float(d.get("ts", 0)) < 30
    except Exception:
        return False


def main():
    last_idle = None
    with sync_playwright() as p:
        browser = None
        while True:
            if not busy():
                # 한가할 때는 안내 그림 한 장만 두고 잠든다
                if last_idle != "idle":
                    try:
                        tmp = OUT / "live.tmp"
                        tmp.write_bytes(placeholder())
                        tmp.replace(TARGET)
                    except Exception:
                        pass
                    last_idle = "idle"
                time.sleep(4)
                continue
            last_idle = None
            try:
                if browser is None or not browser.is_connected():
                    browser_page.ensure_tab()
                    browser = p.chromium.connect_over_cdp(browser_page.CDP)
                page = browser_page.get_page(browser)
                url = page.url
                if url in ("about:blank", ""):
                    # 일하는 중에는 "아직 하는 일이 없어요" 안내를 띄우지 않는다
                    data = placeholder("화면을 준비하는 중이에요.")
                else:
                    data = page.screenshot(type="jpeg", quality=65)
                    try:
                        vp = page.viewport_size or {}
                        META.parent.mkdir(parents=True, exist_ok=True)
                        META.write_text(json.dumps(
                            {"w": vp.get("width"), "h": vp.get("height"),
                             "url": url, "ts": time.time()}, ensure_ascii=False))
                    except Exception:
                        pass
                tmp = OUT / "live.tmp"
                tmp.write_bytes(data)
                tmp.replace(TARGET)
            except Exception as e:
                try:
                    tmp = OUT / "live.tmp"
                    tmp.write_bytes(placeholder("화면을 준비하는 중이에요."))
                    tmp.replace(TARGET)
                except Exception:
                    pass
                browser = None
            time.sleep(2)


if __name__ == "__main__":
    import os as _o, sys as _s
    if _o.environ.get("MACCLE_CANARY_MODE") == "1":
        _s.stderr.write("canary mode: 백그라운드 워커는 실행하지 않습니다\n")
        _s.exit(0)
    main()
