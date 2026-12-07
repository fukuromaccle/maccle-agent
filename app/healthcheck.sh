#!/bin/bash
# 재부팅 뒤 맥미니 에이전트가 제대로 살아났는지 한 번에 점검한다.
# 실행: bash ~/maccle/current/app/healthcheck.sh
# 결과는 ~/agent/logs/health.log 에도 남는다.
set -u
AG="$HOME/agent"
APP="$(cd "$(dirname "$0")" && pwd)"
VPY="$(cd "$APP/.." && pwd)/.venv/bin/python"
LOG="$AG/logs/health.log"
mkdir -p "$AG/logs"
ok=0; bad=0
say() { echo "$*"; echo "[$(date '+%m-%d %H:%M:%S')] $*" >> "$LOG"; }
chk() {
  local name="$1" result="$2"
  if [ "$result" = "0" ]; then say "  ✓ $name"; ok=$((ok+1));
  else say "  ✗ $name"; bad=$((bad+1)); fi
}

say "== 맥미니 점검 $(date '+%Y-%m-%d %H:%M:%S') =="

# 1) launchd 서비스
for s in chrome awake queue sched proactive webui shotter watchdog weekly telegram; do
  launchctl list 2>/dev/null | grep -q "com.agent.$s"; chk "launchd: $s" $?
done

# 2) 크롬 CDP
curl -s --max-time 4 http://127.0.0.1:9333/json/version >/dev/null 2>&1; chk "크롬 CDP 9333" $?

# 3) 웹 콘솔
curl -s -o /dev/null --max-time 4 http://127.0.0.1:8765/ 2>/dev/null; chk "웹 콘솔 8765" $?

# 4) 테일스케일
if [ -x /Applications/Tailscale.app/Contents/MacOS/Tailscale ]; then
  /Applications/Tailscale.app/Contents/MacOS/Tailscale status >/dev/null 2>&1; chk "테일스케일" $?
else
  say "  - 테일스케일 앱 없음(건너뜀)"
fi

# 5) Gemini 키 (있는지만이 아니라 실제로 통하는지도 본다)
[ -s "$AG/secrets/gemini.key" ]; chk "Gemini 키" $?
if [ -s "$AG/secrets/gemini.key" ]; then
  KEYOK=$(cd "$APP" && "$VPY" "$APP/keycheck.py" 2>/dev/null)
  chk "Gemini 응답" "${KEYOK:-1}"
fi

# 6) 남은 작업 표시가 죽어 있지 않은지
if [ -f "$AG/state/running.json" ]; then
  alive=$(python3 - "$AG/state/running.json" <<'PY' 2>/dev/null
import json,os,sys
d=json.load(open(sys.argv[1])); pid=d.get("pid")
try:
    os.kill(int(pid),0); print(0)
except Exception:
    print(1)
PY
)
  chk "실행 표시 일관성" "${alive:-1}"
else
  say "  ✓ 실행 표시 없음(대기 중)"
  ok=$((ok+1))
fi

# 7) 웹 콘솔 접속 보호(같은 와이파이 코드)
[ -s "$AG/access_code.txt" ]; chk "접속 코드 있음" $?

# 8) 키체인 접근(세션 잠김 여부) — 실패해도 치명적이지 않다
if /usr/bin/security find-generic-password -s macmini-agent:probe -w >/dev/null 2>&1; then
  say "  ✓ 키체인 읽기"
  ok=$((ok+1))
else
  rc=$?
  if [ "$rc" = "44" ] || [ "$rc" = "36" ]; then
    say "  - 키체인 잠김(SSH 세션). launchd 작업에서는 정상 동작"
  else
    say "  ✓ 키체인 접근 가능(항목 없음)"
    ok=$((ok+1))
  fi
fi

# 9) 저장 파일이 깨지지 않았는지 (깨진 줄은 조용히 사라져 대화가 없어진 것처럼 보인다)
BADJSON=$(cd "$APP" && "$VPY" "$APP/jsoncheck.py" 2>/dev/null)
if [ -z "$BADJSON" ]; then say "  ✓ 저장 파일 이상 없음"; ok=$((ok+1));
else say "  ✗ 저장 파일 깨짐: $BADJSON"; bad=$((bad+1)); fi

# 10) 디스크 여유 (스크린샷·로그가 쌓이는 기계라 미리 본다)
FREE=$(df -m "$HOME" | awk 'NR==2{print $4}')
if [ "${FREE:-0}" -gt 2000 ]; then say "  ✓ 디스크 여유 ${FREE}MB"; ok=$((ok+1));
else say "  ✗ 디스크 부족 ${FREE}MB"; bad=$((bad+1)); fi

# 11) 텔레그램 다리 (토큰 있고, 받는 대화가 연결돼 있고, 최근 오류 없음)
if [ -s "$AG/secrets/telegram.key" ]; then
  TGOK=$(cd "$APP" && "$VPY" - <<'PY' 2>/dev/null
import json,sys,time
from pathlib import Path
AG=Path.home()/"agent"
st=AG/"state"/"telegram_bridge.json"
try:
    d=json.loads(st.read_text())
except Exception:
    d={}
chat=d.get("chat_id")
if not chat:
    print(2); sys.exit()
log=AG/"logs"/"telegram.log"
bad=0
if log.exists():
    import datetime, re as _re
    now=datetime.datetime.now()
    # 최근 30분 안의 진짜 오류만 센다(옛 로그가 계속 남아 있으면 영원히 '고장'으로 보인다)
    for l in log.read_text().splitlines()[-200:]:
        m=_re.match(r"\[(\d\d)-(\d\d) (\d\d):(\d\d):(\d\d)\]", l)
        if not m: continue
        try:
            t=datetime.datetime(now.year,int(m.group(1)),int(m.group(2)),
                                int(m.group(3)),int(m.group(4)),int(m.group(5)))
        except Exception:
            continue
        if (now-t).total_seconds()>1800: continue
        if "오류" in l and "일시 오류" not in l and "ConnectError" not in l and "Timed out" not in l:
            bad+=1
print(0 if bad<5 else 1)
PY
)
  case "${TGOK:-1}" in
    0) say "  ✓ 텔레그램 연결됨"; ok=$((ok+1));;
    2) say "  - 텔레그램: 아직 대화 연결 전(/start <코드> 필요)";;
    *) say "  ✗ 텔레그램 오류 잦음"; bad=$((bad+1));;
  esac
else
  say "  - 텔레그램 키 없음(건너뜀)"
fi

# 21) 화면 점검 — 페이지가 통째로 깨졌는지(코드가 화면에 찍히는 사고) 본다
if [ -x "$VPY" ] && curl -s -m 3 http://127.0.0.1:8765/ >/dev/null 2>&1; then
  UIJSON=$("$VPY" "$APP/uicheck.py" 2>/dev/null | tail -1)
  case "$UIJSON" in
    *'"ok": true'*) say "  ✓ 화면 정상(오류·빠진 부품 없음)"; ok=$((ok+1));;
    "") say "  - 화면 점검 건너뜀";;
    *) say "  ✗ 화면 이상: $(printf '%s' "$UIJSON" | cut -c1-120)"; bad=$((bad+1));;
  esac
else
  say "  - 화면 점검 건너뜀(웹 콘솔 꺼짐)"
fi

say "== 결과: 정상 $ok / 문제 $bad =="
[ "$bad" -eq 0 ]
