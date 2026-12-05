#!/bin/bash
# 로그인(재부팅) 직후 한 번 돌아 서비스가 살아났는지 확인하고 알린다.
set -u
AG="$HOME/agent"
LOG="$AG/logs/boot.log"
mkdir -p "$AG/logs"
say() { echo "[$(date '+%m-%d %H:%M:%S')] $*" >> "$LOG"; }

say "부팅 점검 시작"
sleep 25   # 로그인 직후엔 launchd 가 아직 다 올라오지 않았다

ok=0; bad=0
missing=""
for s in chrome awake queue sched proactive webui shotter watchdog weekly; do
  if launchctl list 2>/dev/null | grep -q "com.agent.$s"; then
    ok=$((ok+1))
  else
    bad=$((bad+1)); missing="$missing $s"
    launchctl load "$HOME/Library/LaunchAgents/com.agent.$s.plist" >/dev/null 2>&1
  fi
done

# 크롬 CDP 가 늦게 뜨는 경우가 있어 조금 기다린다
for i in 1 2 3 4 5 6; do
  if curl -s --max-time 3 http://127.0.0.1:9333/json/version >/dev/null 2>&1; then break; fi
  sleep 5
done
curl -s --max-time 3 http://127.0.0.1:9333/json/version >/dev/null 2>&1 || { bad=$((bad+1)); missing="$missing chrome-cdp"; }

say "결과: 정상 $ok / 문제 $bad / 빠진 것:${missing:- 없음}"

cd "$AG/app" 2>/dev/null && .venv/bin/python - <<'PY' >> "$LOG" 2>&1
try:
    import notify
    notify.notify("맥미니", "부팅 점검을 마쳤어요. 웹 콘솔 http://127.0.0.1:8765", "시작")
except Exception as e:
    print("알림 실패:", e)
PY
