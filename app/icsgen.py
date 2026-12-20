#!/usr/bin/env python3
"""일정을 .ics 파일로 만든다.

맥미니에 iCloud 로그인이 안 되어 있으면 맥 캘린더에 넣어도 폰에 안 뜬다.
그럴 때 이 파일을 만들어 사용자에게 보내면, 폰에서 눌러 캘린더에 바로 추가된다.
"""
import re
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

try:
    import config
    OUT = config.LIB
except Exception:
    import os
    OUT = Path(os.environ.get("AGENT_HOME") or (Path.home() / "agent")).expanduser() / "library"


def _dt(dt):
    return dt.strftime("%Y%m%dT%H%M%S")


def _esc(s):
    return (str(s or "").replace("\\", "\\\\").replace(";", "\\;")
            .replace(",", "\\,").replace("\n", "\\n"))


def _fold(line):
    """RFC5545: 75옥텟 넘으면 접는다."""
    out = []
    while len(line.encode("utf-8")) > 74:
        cut = 74
        while len(line[:cut].encode("utf-8")) > 74:
            cut -= 1
        out.append(line[:cut])
        line = " " + line[cut:]
    out.append(line)
    return "\r\n".join(out)


def make(events, name="일정"):
    """events: [{title, start(datetime), end(datetime), notes, location}]"""
    if not events:
        raise ValueError("일정이 비어 있습니다.")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Maccle//KO",
             "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
             "X-WR-CALNAME:" + _esc(name)]
    stamp = _dt(datetime.now())
    for e in events:
        lines += ["BEGIN:VEVENT",
                  "UID:%s@maccle" % uuid.uuid4().hex,
                  "DTSTAMP:" + stamp,
                  "DTSTART:" + _dt(e["start"]),
                  "DTEND:" + _dt(e["end"]),
                  "SUMMARY:" + _esc(e.get("title") or "일정")]
        if e.get("notes"):
            lines.append("DESCRIPTION:" + _esc(e["notes"]))
        if e.get("location"):
            lines.append("LOCATION:" + _esc(e["location"]))
        lines += ["BEGIN:VALARM", "TRIGGER:-PT30M", "ACTION:DISPLAY",
                  "DESCRIPTION:" + _esc(e.get("title") or "일정"), "END:VALARM",
                  "END:VEVENT"]
    lines.append("END:VCALENDAR")
    body = "\r\n".join(_fold(l) for l in lines) + "\r\n"
    safe = re.sub(r"[^\w가-힣\-_. ]+", "", name).strip()[:40] or "일정"
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / ("%s_%s.ics" % (safe, time.strftime("%m%d-%H%M%S")))
    path.write_text(body, encoding="utf-8")
    return path
