#!/usr/bin/env python3
"""맥 캘린더 — 일정 읽기·쓰기.

macgui(GUI 브리지)의 AppleScript 로 Calendar 앱을 다룬다.
아이클라우드에 동기화된 달력이면 폰에도 그대로 뜬다.
"""
import json
import subprocess
from datetime import datetime, timedelta

import macgui

DEFAULT_CAL = "캘린더"


def _run(code, timeout=60):
    if "my mkdate" in code:
        code = code.rstrip() + "\n" + DATE_HELPER
    r = macgui.applescript(code, timeout)
    if r.get("bridge_down"):
        raise RuntimeError("GUI 브리지가 꺼져 있습니다. 맥에서 launchctl kickstart 로 켜 주세요.")
    if not r.get("ok"):
        raise RuntimeError((r.get("err") or "AppleScript 실패")[:300])
    return r.get("out") or ""


def _q(s):
    """AppleScript 문자열 안전하게 감싸기."""
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


def calendars():
    out = _run('''
tell application "Calendar"
  set o to ""
  repeat with c in calendars
    set o to o & (name of c) & tab & (writable of c) & linefeed
  end repeat
  return o
end tell
''')
    rows = []
    for ln in out.splitlines():
        if not ln.strip():
            continue
        parts = ln.split("\t")
        rows.append({"name": parts[0], "writable": (parts[1] if len(parts) > 1 else "") == "true"})
    return rows


def _parse_when(when):
    """' 14:00' · 'T14:00' · ' 14:00~15:30' 를 받는다."""
    s = (when or "").strip().replace("T", " ")
    end = None
    if "~" in s:
        s, end = [x.strip() for x in s.split("~", 1)]
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H", "%Y-%m-%d"):
        try:
            start = datetime.strptime(s, fmt)
            break
        except ValueError:
            start = None
    if start is None:
        raise ValueError("날짜·시간을 읽지 못했습니다: %s (예: 2026-01-05 14:00)" % when)
    if end:
        for fmt in ("%H:%M", "%H"):
            try:
                e = datetime.strptime(end, fmt)
                end_dt = start.replace(hour=e.hour, minute=e.minute, second=0)
                break
            except ValueError:
                end_dt = None
        if end_dt is None:
            end_dt = start + timedelta(hours=1)
        if end_dt <= start:
            end_dt = start + timedelta(hours=1)
    else:
        end_dt = start + timedelta(hours=1)
    return start, end_dt


MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]


def _as_applescript_date(dt):
    """로케일과 무관하게 날짜를 조립한다.

    date " 15:00:00" 은 맥 언어 설정에 따라 자정으로 떨어진다(실측).
    반드시 성분별로 넣는다. 월을 일보다 먼저 넣어야 31일→다음달 로 넘치지 않는다.
    """
    return ("(my mkdate(%d, %s, %d, %d, %d))"
            % (dt.year, MONTHS[dt.month - 1], dt.day, dt.hour, dt.minute))


DATE_HELPER = '''
on mkdate(y, m, d, hh, mm)
  set out to current date
  set year of out to y
  set month of out to m
  set day of out to 1
  set day of out to d
  set hours of out to hh
  set minutes of out to mm
  set seconds of out to 0
  return out
end mkdate
'''


def add_event(title, when, calendar=None, notes="", location="", all_day=False):
    """일정을 넣는다. when 은 ' 14:00' 또는 ' 14:00~15:30'."""
    title = (title or "").strip()
    if not title:
        raise ValueError("일정 제목이 비어 있습니다.")
    start, end = _parse_when(when)
    # 과거 날짜 방어. 로컬 모델이 "내일 오후 3시"를 로
    # 계산해 과거에 일정을 넣은 사고가 있었다. 조용히 박히는 대신 오류로 돌려주면
    # 모델이 관찰 결과를 보고 오늘 날짜로 다시 계산한다.
    _now = datetime.now()
    if start < _now - timedelta(hours=2):
        raise ValueError(
            "날짜가 이미 지났습니다: %s (지금은 %s). 오늘 기준으로 다시 계산해 넣으세요."
            % (start.strftime("%Y-%m-%d %H:%M"), _now.strftime("%Y-%m-%d %H:%M")))
    cal = calendar or DEFAULT_CAL
    code = '''
tell application "Calendar"
  set targetCal to missing value
  repeat with c in calendars
    if (name of c) is %s then
      if writable of c then
        set targetCal to c
      end if
    end if
  end repeat
  if targetCal is missing value then
    repeat with c in calendars
      if writable of c then
        set targetCal to c
        exit repeat
      end if
    end repeat
  end if
  if targetCal is missing value then
    return "ERR: 쓸 수 있는 달력이 없습니다"
  end if
  set newEv to make new event at end of events of targetCal with properties {summary:%s, start date:%s, end date:%s, description:%s, location:%s, allday event:%s}
  return "OK:" & (name of targetCal) & "|" & (uid of newEv)
end tell
''' % (_q(cal), _q(title), _as_applescript_date(start), _as_applescript_date(end),
       _q(notes or ""), _q(location or ""), "true" if all_day else "false")
    out = _run(code)
    if not out.startswith("OK:"):
        raise RuntimeError(out[:300] or "일정을 넣지 못했습니다")
    body = out[3:]
    used_cal, uid = (body.split("|", 1) + [""])[:2]
    return {"ok": True, "calendar": used_cal, "uid": uid,
            "title": title, "start": start.strftime("%Y-%m-%d %H:%M"),
            "end": end.strftime("%Y-%m-%d %H:%M")}


def list_events(days=7, calendar=None):
    """앞으로 days 일 안의 일정."""
    now = datetime.now()
    until = now + timedelta(days=int(days or 7))
    cal_filter = ""
    if calendar:
        cal_filter = '''
      if (name of c) is not %s then
        set skip to true
      end if''' % _q(calendar)
    code = '''
set t0 to %s
set t1 to %s
set o to ""
tell application "Calendar"
  repeat with c in calendars
    set skip to false%s
    if skip is false then
      repeat with e in (every event of c whose start date is greater than or equal to t0 and start date is less than or equal to t1)
        set o to o & (start date of e as string) & tab & (summary of e) & tab & (name of c) & tab & (allday event of e) & linefeed
      end repeat
    end if
  end repeat
end tell
return o
''' % (_as_applescript_date(now), _as_applescript_date(until), cal_filter)
    out = _run(code, timeout=90)
    rows = []
    for ln in out.splitlines():
        if not ln.strip():
            continue
        p = ln.split("\t")
        if len(p) >= 2:
            rows.append({"when": p[0], "title": p[1],
                         "calendar": p[2] if len(p) > 2 else "",
                         "all_day": (p[3] if len(p) > 3 else "") == "true"})
    rows.sort(key=lambda r: r["when"])
    return rows


if __name__ == "__main__":
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else "list"
    if cmd == "cals":
        for c in calendars():
            print(c)
    elif cmd == "list":
        for r in list_events(int(sys.argv[2]) if len(sys.argv) > 2 else 7):
            print(r["when"], "|", r["title"], "|", r["calendar"])
    else:
        print(json.dumps(add_event(" ".join(sys.argv[2:]), sys.argv[3] if len(sys.argv) > 3 else ""),
                         ensure_ascii=False))
