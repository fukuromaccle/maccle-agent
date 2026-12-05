#!/usr/bin/env python3
"""사람이 쓰는 브라우저처럼 마우스·키보드를 움직이는 보조 함수.

주의: 사이트의 자동화 탐지를 속이거나 차단을 우회하는 코드는 넣지 않는다.
      차단을 당하면 그 사이트에 다시 접속하지 않고 사용자에게 알린다.
"""
import random
import time


def human_pause(a=0.25, b=0.9):
    time.sleep(random.uniform(a, b))


def human_click(page, x, y):
    """마우스를 조금 움직인 뒤 누른다(한 번에 튀지 않게)."""
    try:
        page.mouse.move(x - random.randint(2, 6), y - random.randint(2, 6))
        time.sleep(random.uniform(0.03, 0.08))
        page.mouse.move(x, y)
        time.sleep(random.uniform(0.02, 0.06))
        page.mouse.click(x, y)
    except Exception:
        page.mouse.click(x, y)


def human_type(page, text):
    """글자를 조금씩 친다(입력란 자동완성·스크립트 판별에 덜 걸리게)."""
    for ch in text:
        page.keyboard.type(ch)
        time.sleep(random.uniform(0.03, 0.09))


def human_scroll(page, dy):
    remain = dy
    while abs(remain) > 0:
        step = int(min(remain, 160) if remain > 0 else max(remain, -160))
        page.mouse.wheel(0, step)
        remain -= step
        time.sleep(random.uniform(0.05, 0.14))
