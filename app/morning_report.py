#!/usr/bin/env python3
"""아침 보고를 정해진 시각에 대화에 남긴다.

모델을 부르지 않는다. 내가 쓴 글을 그대로 남기므로 내용이 흔들리지 않고,
Gemini 가 죽어 있어도 반드시 도착한다. 맥 알림도 함께 띄운다.
하루에 한 번만 남긴다(같은 날 두 번 돌아도 중복되지 않는다).
"""
import datetime
import json
import os
import subprocess
import sys
import os as _os
from pathlib import Path

import paths as _paths
AGENT = _paths.HOME
MSG = AGENT / "chat" / "messages.jsonl"
REPORT = AGENT / "morning.md"
PLIST = Path.home() / "Library/LaunchAgents/com.agent.morning.plist"


def notify(title, body):
    try:
        subprocess.run(
            ["osascript", "-e",
             f'display notification {json.dumps(body)[:400]} with title {json.dumps(title)}'],
            capture_output=True, timeout=10)
    except Exception:
        pass


def main():
    done = AGENT / "state" / ("morning-" + datetime.date.today().isoformat() + ".done")
    if done.exists():
        print("이미 오늘 보고를 남겼다", flush=True)
        return
    if not REPORT.exists():
        print("보고 파일 없음", flush=True)
        return
    text = REPORT.read_text().strip()
    if not text:
        return
    # 야간 감사 결과가 있으면 보고 끝에 붙인다(따로 파일을 열지 않아도 보이게).
    audit = AGENT / "audit" / (datetime.date.today().isoformat() + ".md")
    if audit.exists():
        try:
            body = audit.read_text(encoding="utf-8")
            # '## F. 모델 분석' 부터는 길어서 앞부분만.
            keep = body.split("## F.")[0]
            text = text + "\n\n---\n\n" + keep.strip()
        except Exception:
            pass
    # 라벨은 "먼저 알려드려요 · 아침 보고" 로 읽히게. origin 에 제목을 겹쳐 넣지 않는다.
    rec = {"role": "assistant", "text": text, "ts": __import__("time").time(),
           "unread": True, "origin": "아침 보고", "title": ""}
    MSG.parent.mkdir(parents=True, exist_ok=True)
    with MSG.open("a") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    notify("맥클 밤새 작업 보고", "다 끝났어요. 앱을 열어 확인해 주세요.")
    done.parent.mkdir(parents=True, exist_ok=True)
    done.write_text(datetime.datetime.now().isoformat(timespec="seconds"))
    print("보고 남김", flush=True)


if __name__ == "__main__":
    import os as _o, sys as _s
    if _o.environ.get("MACCLE_CANARY_MODE") == "1":
        _s.stderr.write("canary mode: 백그라운드 워커는 실행하지 않습니다\n")
        _s.exit(0)
    main()
