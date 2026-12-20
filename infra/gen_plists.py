#!/usr/bin/env python3
"""launchd plist 를 슬롯 구조용으로 다시 만든다.

    python3 gen_plists.py <slot>      (slot = blue | green)

- ProgramArguments 는 항상 <root>/current 를 거친다.
  current 심볼릭이 바뀌면 재시작만으로 새 슬롯 코드가 돈다.
- MACCLE_HOME / MACCLE_SHARED_DIR / MACCLE_SLOT 을 명시 주입한다.
  (config·store 가 이 값으로 데이터 위치를 정한다)
- PYTHONDONTWRITEBYTECODE=1 — 활성 슬롯을 읽기 전용으로 잠가도
  __pycache__ 를 쓰려다 죽지 않게 한다.

원본 plist 는 ~/Library/LaunchAgents/_pre_slot_backup/ 에 남긴다.
"""
import os
import plistlib
import shutil
import sys
from pathlib import Path

HOME = Path.home()
LA = HOME / "Library" / "LaunchAgents"
ROOT = Path(os.environ.get("MACCLE_ROOT") or (HOME / "maccle"))
SHARED = Path(os.environ.get("MACCLE_SHARED_DIR") or (HOME / "agent"))
GUEST = Path(os.environ.get("MACCLE_GUEST_HOME") or str(SHARED) + "-guest")
CUR = ROOT / "current"
SLOT = (sys.argv[1] if len(sys.argv) > 1 else "blue").strip()
PORT = os.environ.get("MACCLE_PORT", "8765")
GUEST_PORT = os.environ.get("MACCLE_GUEST_PORT", "8766")
CDP_PORT = os.environ.get("MACCLE_CDP_PORT", "9333")
GUEST_CDP_PORT = os.environ.get("MACCLE_GUEST_CDP_PORT", "9334")

BAK = LA / "_pre_slot_backup"
BAK.mkdir(parents=True, exist_ok=True)

BASE_ENV = {
    "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin",
    "HOME": str(HOME),
    "MACCLE_HOME": str(SHARED),
    "MACCLE_SHARED_DIR": str(SHARED),
    "MACCLE_SLOT": SLOT,
    "PYTHONDONTWRITEBYTECODE": "1",
}
PY = str(CUR / ".venv" / "bin" / "python")
APPDIR = str(CUR / "app")


def p(label, args, env=None, workdir=APPDIR, keep=True, run_at_load=True,
      interval=None, calendar=None, stdout=None, stderr=None):
    d = {"Label": label, "ProgramArguments": args}
    if workdir:
        d["WorkingDirectory"] = workdir
    e = dict(BASE_ENV)
    if env:
        e.update(env)
    e = {k: v for k, v in e.items() if v != ""}
    d["EnvironmentVariables"] = e
    if run_at_load:
        d["RunAtLoad"] = True
    if keep:
        d["KeepAlive"] = True
    if interval:
        d["StartInterval"] = interval
    if calendar:
        d["StartCalendarInterval"] = calendar
    short = label.split(".")[-1]
    d["StandardOutPath"] = stdout or str(SHARED / "logs" / f"{short}.out.log")
    d["StandardErrorPath"] = stderr or str(SHARED / "logs" / f"{short}.err.log")
    return d


PYW = lambda mod: [PY, str(CUR / "app" / mod)]

# 게스트는 데이터가 따로다. shared 를 넘기면 메인 데이터를 보게 되므로 뺀다.
GUEST_ENV = {"AGENT_HOME": str(GUEST), "MACCLE_HOME": str(GUEST),
             "MACCLE_SHARED_DIR": "", "AGENT_KEY_PREFIX": "maccle-guest:",
             "MACCLE_CDP": f"http://127.0.0.1:{GUEST_CDP_PORT}",
             "CDP_URL": f"http://127.0.0.1:{GUEST_CDP_PORT}"}

SPECS = [
    p("com.agent.webui", [PY, "-m", "uvicorn", "webui:app", "--host", "0.0.0.0", "--port", PORT]),
    p("com.agent.queue", PYW("runqueue.py")),
    p("com.agent.sched", PYW("scheduler.py")),
    p("com.agent.proactive", PYW("proactive.py")),
    p("com.agent.telegram", PYW("telegram_bridge.py")),
    p("com.agent.shotter", PYW("shotter.py")),
    p("com.agent.guest", PYW("guest_server.py"),
      env={**GUEST_ENV, "MACCLE_PORT": GUEST_PORT, "MACCLE_CDP": f"http://127.0.0.1:{GUEST_CDP_PORT}"}),
    p("com.agent.guestqueue", PYW("runqueue.py"), env=dict(GUEST_ENV)),
    p("com.agent.guestsched", PYW("guest_sched.py"),
      env={**GUEST_ENV, "MACCLE_CDP": f"http://127.0.0.1:{GUEST_CDP_PORT}"}),
    p("com.agent.guibridge", [PY, str(CUR / "app" / "guibridge.py")],
      env={"MACCLE_GUI_PORT": os.environ.get("MACCLE_GUI_PORT", "8770")},
      stdout=str(SHARED / "logs" / "guibridge.out"),
      stderr=str(SHARED / "logs" / "guibridge.err")),
    p("com.agent.watchdog", ["/bin/bash", str(CUR / "app" / "watchdog.sh")],
      keep=False, interval=900),
    p("com.agent.boot", ["/bin/bash", str(CUR / "app" / "boot_check.sh")], keep=False),
    p("com.agent.morning", PYW("morning_report.py"), keep=False,
      calendar={"Hour": 5, "Minute": 55}),
    p("com.agent.weekly", PYW("weekly_regress.py"), keep=False,
      calendar={"Weekday": 1, "Hour": 4, "Minute": 30}),
    p("com.agent.chrome",
      ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
       f"--remote-debugging-port={CDP_PORT}", "--remote-debugging-address=127.0.0.1",
       f"--user-data-dir={HOME}/.maccle-chrome", "--no-first-run",
       "--no-default-browser-check", "--disable-features=ChromeWhatsNewUI",
       "about:blank"], workdir=None),
    p("com.agent.chrome-guest",
      ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
       f"--remote-debugging-port={GUEST_CDP_PORT}", "--remote-debugging-address=127.0.0.1",
       f"--user-data-dir={HOME}/.maccle-chrome-guest", "--no-first-run",
       "--no-default-browser-check", "about:blank"], workdir=None),
    p("com.agent.awake", ["/usr/bin/caffeinate", "-dimsu"], workdir=None),
]

for d in SPECS:
    f = LA / (d["Label"] + ".plist")
    if f.exists() and not (BAK / f.name).exists():
        shutil.copy2(f, BAK / f.name)
    with f.open("wb") as fh:
        plistlib.dump(d, fh)

print(f"plist {len(SPECS)}개 생성 (MACCLE_SLOT={SLOT})")
