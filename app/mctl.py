"""mctl — 화이트리스트 CLI 래퍼.

에이전트(LLM)에게 임의 셸을 열어 주지 않으면서, 자주 쓰는 조회를
LLM 없이 짧은 텍스트로 끝내기 위한 도구다. 두 진입점이 같은 코드를 쓴다.

  터미널:  python3 app/mctl.py <domain> <action> [args...]
  에이전트: mctl(cmd="sys status")

보안 원칙 (2026-12-09 도입)
  · subprocess 에 shell=True 를 절대 쓰지 않는다. argv 리스트로만 실행한다.
  · 도메인·액션은 아래 DISPATCH 화이트리스트에 있는 것만 돈다.
  · ~/agent/secrets/ 를 비롯한 비밀 경로는 읽지 않는다. 경로 문자열이
    들어오면 먼저 검사해서 거부한다.
  · 모든 반환 문자열은 MAX_OUT(3,500자)에서 자른다.

새 도메인을 추가하려면 _d_<domain>() 함수를 만들고 DISPATCH 에 등록한다.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

MAX_OUT = 3500
HOME = Path.home()
AGENT = HOME / "agent"
MACCLE = HOME / "maccle"

# 절대 건드리면 안 되는 경로 조각. 경로류 인자에 이게 있으면 거부한다.
DENY_PARTS = ("secrets", ".ssh", "id_rsa", "id_ed25519", "keychain",
              ".env", "credentials", "token", ".netrc")

# 위험한 셸 메타문자. web fetch 의 url 말고는 어디에도 허용하지 않는다.
SHELL_META = re.compile(r"[;&|`$><\n\r\\]")


def _cut(s: str) -> str:
    s = s if isinstance(s, str) else str(s)
    if len(s) <= MAX_OUT:
        return s
    return s[:MAX_OUT] + "\n… (잘림: %d자 중 %d자만)" % (len(s), MAX_OUT)


def _denied(text: str) -> str:
    low = text.lower()
    for d in DENY_PARTS:
        if d in low:
            return "거부: '%s' 가 들어간 경로는 다루지 않는다" % d
    return ""


def _run(argv, timeout=25, cwd=None):
    """셸 없이 argv 로만 실행한다."""
    if not isinstance(argv, list) or not all(isinstance(a, str) for a in argv):
        return {"ok": False, "err": "argv 는 문자열 리스트여야 한다"}
    if not argv:
        return {"ok": False, "err": "빈 명령"}
    try:
        p = subprocess.run(argv, capture_output=True, text=True,
                           timeout=timeout, cwd=str(cwd) if cwd else None)
        return {"ok": p.returncode == 0, "code": p.returncode,
                "out": p.stdout or "", "err": p.stderr or ""}
    except subprocess.TimeoutExpired:
        return {"ok": False, "err": "시간 초과(%d초)" % timeout}
    except FileNotFoundError as e:
        return {"ok": False, "err": "실행 파일 없음: %s" % e}
    except Exception as e:
        return {"ok": False, "err": "%s: %s" % (type(e).__name__, e)}


# ---------------------------------------------------------------- sys
def _d_sys(action: str, args: list[str]) -> str:
    if action == "status":
        lines = []
        cur = ""
        try:
            cur = os.readlink(MACCLE / "current")
        except Exception:
            pass
        lines.append("활성 슬롯: %s" % (os.path.basename(cur) or "?"))
        # 스왑·디스크
        r = _run(["sysctl", "-n", "vm.swapusage"])
        if r.get("ok"):
            lines.append("스왑: " + r["out"].strip())
        r = _run(["df", "-h", str(HOME)])
        if r.get("ok"):
            tail = [x for x in r["out"].splitlines() if x.strip()]
            if len(tail) >= 2:
                f = tail[-1].split()
                if len(f) >= 4:
                    lines.append("디스크: %s 사용 / %s 여유 (%s)" % (f[2], f[3], f[4]))
        # 데몬 PID
        r = _run(["launchctl", "list"])
        alive, dead = [], []
        if r.get("ok"):
            for ln in r["out"].splitlines():
                f = ln.split()
                if len(f) >= 3 and f[2].startswith("com.agent."):
                    (alive if f[0] not in ("-", "0") else dead).append(f[2])
        lines.append("데몬 살아 있음 %d개: %s" % (len(alive), ", ".join(sorted(alive)) or "없음"))
        if dead:
            lines.append("데몬 멈춤: " + ", ".join(sorted(dead)))
        return "\n".join(lines)

    if action == "tokens":
        days = "1"
        if args:
            d = re.sub(r"[^0-9]", "", args[0])
            if d:
                days = str(min(int(d), 30))
        script = AGENT / "scripts" / "token_stats.py"
        if not script.exists():
            return "token_stats.py 를 찾지 못했다: %s" % script
        py = MACCLE / "current" / ".venv" / "bin" / "python"
        exe = str(py) if py.exists() else sys.executable
        r = _run([exe, str(script), "--days", days, "--by", "caller"], timeout=40)
        if not r.get("ok"):
            return "토큰 통계 실패: " + (r.get("err") or r.get("out") or "")[:400]
        out = r["out"].strip()
        # 표를 짧게 줄인다 — 합계 줄과 상위 6줄만
        lines = [ln for ln in out.splitlines() if ln.strip()]
        if len(lines) > 9:
            lines = lines[:9] + ["…"]
        return "\n".join(lines)
    return "모르는 sys 동작: %s (status|tokens)" % action


# -------------------------------------------------------------- sched
def _d_sched(action: str, args: list[str]) -> str:
    if action != "list":
        return "모르는 sched 동작: %s (list)" % action
    d = AGENT / "schedules"
    if not d.exists():
        return "예약 폴더가 없다: %s" % d
    rows = []
    for f in sorted(d.glob("*.json")):
        if f.name.endswith(".bak") or ".bak-" in f.name:
            continue
        try:
            j = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(j, dict):
            continue
        on = "켜짐" if j.get("enabled") else "꺼짐"
        when = j.get("at") or ("%s분마다" % j.get("every") if j.get("every") else
                               ("%s" % j.get("once") if j.get("once") else "-"))
        rows.append("%s | %s | %s | %s | %s | 마지막 %s" % (
            j.get("id", f.stem), on, when,
            (j.get("model") or "기본"),
            (j.get("title") or "")[:34],
            (j.get("last_run") or "-")[:16]))
    if not rows:
        return "예약 없음"
    return "예약 %d개\n" % len(rows) + "\n".join(rows)


# ---------------------------------------------------------------- web
def _d_web(action: str, args: list[str]) -> str:
    import mctl_web
    if action != "fetch":
        return "모르는 web 동작: %s (fetch)" % action
    if not args:
        return "쓸 주소를 줘라: web fetch <url>"
    url = args[0].strip()
    d = _denied(url)
    if d:
        return d
    return _cut(mctl_web.as_text(url))


# -------------------------------------------------------------- check
def _d_check(action: str, args: list[str]) -> str:
    """mctl check <target> [--precheck]

    target 은 예약 JSON 의 "precheck" 값과 같은 이름이다.
    지금은 이름별로 '무엇을 볼지'를 _CHECK_TARGETS 에 적어 둔다.
    """
    import mctl_check
    if not action:
        return "확인할 대상을 줘라. 있는 것: %s" % ", ".join(sorted(mctl_check.TARGETS))
    target = action
    pre = "--precheck" in args
    return _cut(mctl_check.check(target, precheck=pre))


# -------------------------------------------------------------- media
def _d_media(action: str, args: list[str]) -> str:
    import mctl_media
    return mctl_media.run(action, args)


DISPATCH = {
    "sys": _d_sys,
    "sched": _d_sched,
    "web": _d_web,
    "check": _d_check,
    "media": _d_media,
}


def run(argv: list[str]) -> str:
    if not argv:
        return ("mctl — 화이트리스트 조회 도구\n"
                "쓰는 법: mctl <domain> <action> [args]\n"
                "도메인: sys(status|tokens) · sched(list) · web(fetch) · check(<target> [--precheck]) · media(image|analyze)")
    dom = (argv[0] or "").strip().lower()
    fn = DISPATCH.get(dom)
    if not fn:
        return "모르는 도메인: %s\n쓸 수 있는 것: %s" % (dom, ", ".join(sorted(DISPATCH)))
    action = (argv[1] if len(argv) > 1 else "").strip()
    args = argv[2:]
    # 셸 메타문자가 섞인 인자는 거부한다(web fetch 의 url 만 예외).
    for a in args:
        # web·media 는 프롬프트/주소에 문장부호가 들어간다. 다만 파이프·세미콜론·역따옴표는 막는다.
        pat = (re.compile(r"[;`]|\|\||&&") if dom in ("web", "media") else SHELL_META)
        if pat.search(a or ""):
            return "거부: 인자에 셸 문자(%s)가 들어 있다" % a[:40]
    try:
        return _cut(fn(action, args))
    except Exception as e:
        return "mctl 오류: %s: %s" % (type(e).__name__, str(e)[:300])


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    print(run(argv))


if __name__ == "__main__":
    main()
