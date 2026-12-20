#!/usr/bin/env python3
"""탭이 너무 많을 때 정리한다.

남길 탭: 에이전트 전용 탭(data-agent=1)과 사용자가 처음 보던 탭.
에이전트 탭이 없으면 새로 만들어 표식을 심는다.
"""
import sys
from playwright.sync_api import sync_playwright


def is_agent(pg):
    try:
        return pg.evaluate("() => document.documentElement.getAttribute('data-agent')") == "1"
    except Exception:
        return False


with sync_playwright() as p:
    b = p.chromium.connect_over_cdp("http://127.0.0.1:9333")
    ctx = b.contexts[0]
    pages = list(ctx.pages)

    keep = []
    for pg in pages:
        if is_agent(pg):
            keep.append(pg)
            break
    if pages and pages[0] not in keep:
        keep.append(pages[0])

    for pg in pages:
        if pg in keep:
            continue
        try:
            pg.close()
        except Exception:
            pass

    left = list(ctx.pages)
    agent_tab = any(is_agent(pg) for pg in left)
    if not agent_tab:
        try:
            pg = ctx.new_page()
            pg.goto("about:blank")
            pg.evaluate("() => document.documentElement.setAttribute('data-agent','1')")
            print("에이전트 탭 새로 만듦")
        except Exception as e:
            print("에이전트 탭 생성 실패:", str(e)[:100])
    print("정리 후:", len(list(ctx.pages)), "| 에이전트 탭:", any(is_agent(pg) for pg in ctx.pages))
    b.close()
