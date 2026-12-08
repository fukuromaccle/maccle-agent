#!/usr/bin/env python3
"""아침 보고를 정해진 시각에 대화에 남긴다.

원칙
  1) 매일 내용이 달라야 한다. 오늘 날씨·오늘 예약·밤새 실제로 돈 것·야간 감사를
     그날 데이터로 새로 만든다. 고정 문구를 그대로 복사하지 않는다(2026-12-09 신고:
     morning.md 를 매일 그대로 붙여서 7일 내리 같은 글이 나갔다).
  2) 모델을 부르지 않는다. 수집한 사실만 적으므로 Gemini 가 죽어 있어도 도착한다.
  3) ~/agent/morning.md 를 '오늘' 고쳐 두면 그 글을 그대로 쓴다(수동 덮어쓰기).
     고치지 않았으면 자동 생성한다.
  4) 하루에 한 번만 남긴다(같은 날 두 번 돌아도 중복되지 않는다).
"""
import datetime
import json
import subprocess
import sys
import time
from pathlib import Path

import paths as _paths

AGENT = _paths.HOME
MSG = AGENT / "chat" / "messages.jsonl"
REPORT = AGENT / "morning.md"
PLIST = Path.home() / "Library/LaunchAgents/com.agent.morning.plist"
WD = ["월", "화", "수", "목", "금", "토", "일"]


def notify(title, body):
    try:
        subprocess.run(
            ["osascript", "-e",
             f'display notification {json.dumps(body)[:400]} with title {json.dumps(title)}'],
            capture_output=True, timeout=10)
    except Exception:
        pass


# ── 1. 오늘 날씨 ─────────────────────────────────────────────
def part_weather():
    try:
        import weather as _w
        d = _w.report(None, 2)
        n = d.get("now") or {}
        days = d.get("days") or []
        s = "**오늘 날씨 · %s** — 지금 %s %s°C (체감 %s°C)" % (
            d.get("place", ""), n.get("sky", ""), n.get("temp"), n.get("feels"))
        if days:
            t = days[0]
            s += ", 오늘 %s %s~%s°C, 비 올 확률 %s%%" % (
                t.get("sky", ""), t.get("min"), t.get("max"), t.get("rain"))
            try:
                if int(t.get("rain") or 0) >= 40:
                    s += ". 우산 챙기세요"
            except Exception:
                pass
            if len(days) > 1:
                t2 = days[1]
                s += ". 내일 %s %s~%s°C, 비 %s%%" % (
                    t2.get("sky", ""), t2.get("min"), t2.get("max"), t2.get("rain"))
        return s + "."
    except Exception:
        return "**오늘 날씨** — 지금 확인하지 못했어요."


# ── 2. 오늘 자동으로 도는 예약 ───────────────────────────────
def part_schedules():
    try:
        import store as _st
        now = datetime.datetime.now()
        rows = []
        for j in _st.read_schedules():
            if j.get("enabled") is False:
                continue
            title = (j.get("title") or j.get("goal") or "")[:60]
            once = j.get("once")
            if once:
                try:
                    w = datetime.datetime.fromisoformat(str(once))
                except Exception:
                    continue
                if w.date() == now.date():
                    rows.append((w.strftime("%H:%M"), title))
                continue
            days = j.get("days")
            if days is not None:
                try:
                    if now.weekday() not in [int(x) for x in days]:
                        continue
                except Exception:
                    pass
            at = j.get("at") or ""
            every = j.get("every")
            if every:
                at = "%s~%s, %s분마다" % (j.get("from") or at, j.get("until") or "", every)
            rows.append((at or "시간 미지정", title))
        rows.sort()
        if not rows:
            return None
        lines = ["**오늘 자동으로 도는 것**"]
        for at, title in rows:
            lines.append("- %s %s" % (at, title))
        return "\n".join(lines)
    except Exception:
        return None


# ── 3. 밤새 실제로 돈 것 ─────────────────────────────────────
def part_overnight(hours=None):
    try:
        if not MSG.exists():
            return None
        now = datetime.datetime.now()
        start = (now - datetime.timedelta(days=1)).replace(
            hour=22, minute=0, second=0, microsecond=0) if now.hour < 8 else \
            now.replace(hour=0, minute=0, second=0, microsecond=0)
        since = start.timestamp()
        ok, bad = [], []
        for line in MSG.read_text(errors="ignore").splitlines():
            try:
                d = json.loads(line)
            except Exception:
                continue
            if (d.get("ts") or 0) < since:
                continue
            if d.get("role") != "assistant" or d.get("origin") != "예약":
                continue
            text = (d.get("text") or "").strip()
            head = (d.get("title") or d.get("job_title") or "").strip()
            if not head:
                head = text.split("\n")[0][:50]
            when = time.strftime("%H:%M", time.localtime(d.get("ts", 0)))
            if any(k in text for k in ("실패", "못했", "단계 한도", "⚠️", "확인 필요")):
                bad.append("%s %s" % (when, head))
            else:
                ok.append("%s %s" % (when, head))
        if not ok and not bad:
            return None
        lines = ["**밤사이 자동으로 돈 것** — %d건 완료%s" % (
            len(ok), (", %d건 확인 필요" % len(bad)) if bad else "")]
        for x in ok[:8]:
            lines.append("- " + x)
        for x in bad[:5]:
            lines.append("- ⚠️ " + x)
        return "\n".join(lines)
    except Exception:
        return None


# ── 4. 야간 감사 요약 ────────────────────────────────────────
def part_audit():
    """야간 감사의 '고칠 것'만 사람 말로 줄인다. 원문 마크다운은 붙이지 않는다."""
    audit = AGENT / "audit" / (datetime.date.today().isoformat() + ".md")
    if not audit.exists():
        return None
    try:
        body = audit.read_text(encoding="utf-8")
    except Exception:
        return None
    sec = body.split("## A.")[-1].split("## F.")[0] if "## A." in body else ""
    items = []
    for line in sec.splitlines():
        if not line.startswith("- ["):
            continue
        why = ""
        if " — `" in line:
            why = line.split(" — `")[0].split("] ", 1)[-1].strip()
        if why and why not in items:
            items.append(why)
    if not items:
        return None
    out = ["**밤새 자체 점검** — 고칠 것 %d개" % len(items)]
    for w in items[:5]:
        out.append("- " + w)
    return "\n".join(out)


def manual_today():
    """morning.md 를 오늘 고쳤으면 그 글을 쓴다."""
    if not REPORT.exists():
        return None
    try:
        mt = datetime.date.fromtimestamp(REPORT.stat().st_mtime)
        if mt != datetime.date.today():
            return None
        t = REPORT.read_text(encoding="utf-8").strip()
        return t or None
    except Exception:
        return None


def build():
    text = manual_today()
    if text:
        return text
    now = datetime.datetime.now()
    head = "좋은 아침이에요, 원섭님. %d월 %d일 %s요일이에요." % (
        now.month, now.day, WD[now.weekday()])
    parts = [head]
    for f in (part_weather, part_schedules, part_overnight, part_audit):
        try:
            p = f()
        except Exception:
            p = None
        if p:
            parts.append(p)
    if len(parts) == 1:
        parts.append("오늘 새로 확인된 것은 없어요. 필요하시면 말씀해 주세요.")
    return "\n\n".join(parts)


def main():
    done = AGENT / "state" / ("morning-" + datetime.date.today().isoformat() + ".done")
    if done.exists():
        print("이미 오늘 보고를 남겼다", flush=True)
        return
    text = build()
    if not text:
        print("보고 내용 없음", flush=True)
        return
    rec = {"role": "assistant", "text": text, "ts": time.time(),
           "unread": True, "origin": "아침 보고", "title": ""}
    MSG.parent.mkdir(parents=True, exist_ok=True)
    with MSG.open("a") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    notify("맥클 아침 보고", "오늘 챙길 것 정리해서 대화에 남겼어요.")
    done.parent.mkdir(parents=True, exist_ok=True)
    done.write_text(datetime.datetime.now().isoformat(timespec="seconds"))
    print("보고 남김", flush=True)


if __name__ == "__main__":
    import os as _o, sys as _s
    if _o.environ.get("MACCLE_CANARY_MODE") == "1":
        _s.stderr.write("canary mode: 백그라운드 워커는 실행하지 않습니다\n")
        _s.exit(0)
    if "--dry" in sys.argv:
        print(build())
        sys.exit(0)
    main()
