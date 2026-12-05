#!/usr/bin/env python3
"""저장 파일이 깨졌는지 본다. 깨진 곳이 있으면 '파일:줄' 을 공백으로 잇고, 없으면 빈 줄.

대화·예약·목표 파일은 한 줄씩 읽어 깨진 줄을 건너뛰게 되어 있다.
그래서 파일이 깨지면 오류 없이 내용이 조용히 사라진 것처럼 보인다.
점검에서 이걸 미리 잡는다.
"""
import json
import pathlib

home = pathlib.Path.home()
bad = []

msg = home / "agent/chat/messages.jsonl"
if msg.exists():
    for i, ln in enumerate(msg.read_text().splitlines(), 1):
        if not ln.strip():
            continue
        try:
            json.loads(ln)
        except Exception:
            bad.append(f"{msg.name}:{i}")

for d, pat in (("agent/schedules", "*.json"), ("agent/goals", "*.json")):
    for f in sorted((home / d).glob(pat)):
        try:
            json.loads(f.read_text())
        except Exception:
            bad.append(f.name)

print(" ".join(bad))
