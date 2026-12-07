#!/bin/bash
# 맥미니 에이전트 자가 점검·복구 스크립트
# 15분마다 launchd 가 실행한다. 죽은 서비스만 다시 띄운다.
set -u
AGENT="$HOME/agent"
APPDIR="$(cd "$(dirname "$0")" && pwd)"
VENVPY="$(cd "$APPDIR/.." && pwd)/.venv/bin/python"
LOG="$AGENT/logs/watchdog.log"
mkdir -p "$AGENT/logs"

say() { echo "[$(date '+%m-%d %H:%M:%S')] $*" >> "$LOG"; }

# 배포(블루-그린 전환)가 진행 중이면 자동 복구를 멈춘다. 전환 중 재시작이 겹치면
# 새 슬롯이 뜨기도 전에 옛 프로세스가 되살아나 롤백 판정이 틀어진다.
DEPLOY_LOCK="$HOME/agent/deploy/deploy.lock"
DEPLOYING=0
if [ -f "$DEPLOY_LOCK" ]; then
  AGE=$(( $(date +%s) - $(stat -f %m "$DEPLOY_LOCK" 2>/dev/null || echo 0) ))
  if [ "$AGE" -lt 1800 ]; then
    # 예전엔 여기서 exit 0 이라 점검을 통째로 건너뛰었다. 배포가 하루에 몇 번만
    # 돌아도 그 시간대 점검이 영영 비었다(2026-12-05 에 4번, 12-06 00:16 에 1번).
    # 재시작이 겹치면 안 되니 '다시 띄우기'만 미루고, 읽기·정리 점검은 그대로 한다.
    say "배포 진행 중(락 ${AGE}초) — 재시작 점검만 건너뜀"
    DEPLOYING=1
  else
    say "오래된 배포 락(${AGE}초) — 무시하고 계속"
  fi
fi

# 로그 크기 제한은 이 파일 맨 끝(8번) 한 곳에서만 한다.
# 예전엔 500KB/2MB/5MB 세 곳에 서로 다른 기준으로 있어 서로 싸웠다(2026-12-06).

reload() {
  local name="$1" plist="$HOME/Library/LaunchAgents/com.agent.$1.plist"
  [ -f "$plist" ] || { say "$name: plist 없음"; return; }
  launchctl unload "$plist" >/dev/null 2>&1
  launchctl load "$plist" >/dev/null 2>&1
  say "$name: 다시 띄움"
}

# 1) 크롬 CDP
if [ "$DEPLOYING" = "1" ]; then
  :
elif ! curl -s --max-time 4 http://127.0.0.1:9333/json/version >/dev/null 2>&1; then
  say "크롬 CDP 응답 없음"
  pkill -f "remote-debugging-port=9333" 2>/dev/null
  sleep 2
  reload chrome
  sleep 8
  if curl -s --max-time 4 http://127.0.0.1:9333/json/version >/dev/null 2>&1; then
    say "크롬 복구됨"
  else
    say "크롬 복구 실패"
  fi
fi

# 2) 웹 콘솔
if [ "$DEPLOYING" = "1" ]; then
  :
elif ! curl -s -o /dev/null --max-time 4 http://127.0.0.1:8765/ 2>/dev/null; then
  say "웹 콘솔 응답 없음"
  reload webui
fi

# 3) launchd 서비스가 목록에 없거나 죽어 있으면 올린다
#    grep -q 는 부분 문자열이라 com.agent.queue 가 com.agent.guestqueue 를 덮는다
#    (2026-12-06 실제: guestqueue 가 죽어도 queue 가 살아 있으면 통과했다).
#    PID 칸으로 정확히 판정한다.
alive_svc() {
  launchctl list 2>/dev/null | awk -v L="com.agent.$1" '$3==L && $1!="-" {found=1} END{exit !found}'
}
for s in queue guestqueue sched proactive webui telegram guest guibridge; do
  if [ "$DEPLOYING" = "1" ]; then
    continue
  fi
  if ! alive_svc "$s"; then
    say "$s: 목록에 없거나 종료 상태"
    reload "$s"
  fi
done

# 4) 작업 큐가 오래 멈춰 있으면 알린다(강제로 죽이지는 않는다)
RUN="$AGENT/state/running.json"
if [ -f "$RUN" ]; then
  AGE=$(python3 - "$RUN" <<'PY' 2>/dev/null
import json,sys,time
try:
    d=json.load(open(sys.argv[1]))
    print(int(time.time()-float(d.get("ts",0))))
except Exception:
    print(-1)
PY
)
  if [ "${AGE:-0}" -gt 900 ]; then
    say "경고: 작업이 ${AGE}초째 갱신 없음 (running.json)"
  fi
fi

# 4-2) 오래된 작업 산출물·이벤트 정리 (디스크가 조용히 차지 않게)
find "$AGENT/out" -name 'events-*.jsonl' -mtime +3 -delete 2>/dev/null
find "$AGENT/out" -name 'result-*.txt' -mtime +3 -delete 2>/dev/null
find "$AGENT/logs" -name 'regress-*.json' -mtime +14 -delete 2>/dev/null
# 검증용 스크린샷이 쌓이면 조용히 수백 MB 가 된다(밤새 찍은 것만 14MB 였다)
find "$AGENT/shots" -name '*.png' -mtime +2 -delete 2>/dev/null

# 4-3) 대기 작업·로그인 카드가 짝을 잃고 남으면 정리한다.
# 사람이 로그인을 안 넣고 잊으면 화면이 영원히 "입력 필요"로 굳는다.
cd "$APPDIR" && "$VENVPY" - >> "$LOG" 2>&1 <<'PYEOF'
import json, time, sys
from pathlib import Path
A = Path.home() / "agent"
W, H = A / "waiting", A / "handoff"
waits = {}
for f in list(W.glob("*.json")):
    try:
        waits[f.stem] = json.loads(f.read_text())
    except Exception:
        f.unlink()
for f in list(H.glob("cred-*.json")):
    svc = f.stem.replace("cred-", "")
    alive = [w for w in waits.values() if (w.get("service") or "") == svc]
    if not alive and time.time() - f.stat().st_mtime > 120:
        f.unlink()
        print("[watchdog] 짝 잃은 로그인 카드 정리: " + svc)
sys.path.insert(0, str(A / "app"))
for jid in list(waits):
    f = W / (jid + ".json")
    if time.time() - f.stat().st_mtime > 3 * 86400:
        try:
            import store
            store.update_message(jid, "로그인을 기다리다 멈췄어요. 다시 시키면 이어서 할게요.")
        except Exception:
            pass
        f.unlink()
        print("[watchdog] 오래된 대기 작업 정리: " + jid)
PYEOF

# 5) 안 쓰는 탭이 너무 많으면 정리 (에이전트 탭·사용자 탭은 남긴다)
# 실제 탭(page)만 센다. service_worker·iframe 까지 세면 늘 많은 것처럼 보인다.
TABS=$(curl -s --max-time 4 http://127.0.0.1:9333/json/list 2>/dev/null | python3 -c "import json,sys;print(sum(1 for x in json.load(sys.stdin) if x.get('type')=='page'))" 2>/dev/null || echo 0)
if [ "${TABS:-0}" -gt 12 ]; then
  say "탭 $TABS개 → 정리"
  cd "$APPDIR" && "$VENVPY" clean_tabs.py >> "$LOG" 2>&1
fi

# 6) 정밀 점검(healthcheck.sh)을 한 시간에 한 번 돌린다.
# 이 스크립트는 프로세스가 '살아 있나'만 본다. 대화 JSON 이 깨졌는지, Gemini 키가
# 실제로 통하는지, 화면이 통째로 깨졌는지는 healthcheck.sh 만 본다.
# 그런데 아무도 부르지 않아 12-04 이후 이틀 반째 안 돌았다(2026-12-06 발견).
MINUTE=$(date +%M)
if [ $((10#$MINUTE)) -lt 15 ]; then
  HC_OUT=$(bash "$APPDIR/healthcheck.sh" 2>&1)
  echo "$HC_OUT" >> "$AGENT/logs/health.log"
  PROBLEMS=$(echo "$HC_OUT" | grep -c "✗" || true)
  if [ "${PROBLEMS:-0}" -gt 0 ]; then
    say "정밀 점검 문제 ${PROBLEMS}건"
    echo "$HC_OUT" | grep "✗" >> "$LOG"
    # 사용자에게도 한 번 알린다(같은 내용 반복은 6시간에 한 번만).
    HCMARK="$AGENT/state/health_warn.ts"
    NOWS=$(date +%s)
    LASTS=$(cat "$HCMARK" 2>/dev/null || echo 0)
    if [ $((NOWS - LASTS)) -gt 21600 ]; then
      echo "$NOWS" > "$HCMARK"
      "$VENVPY" - "$HC_OUT" "$APPDIR" "$VENVPY" <<'PYEOF' >> "$LOG" 2>&1 || true
import sys, subprocess, os
out, appdir, venvpy = sys.argv[1], sys.argv[2], sys.argv[3]
bad = [l for l in out.splitlines() if "✗" in l]
msg = "맥클 정밀 점검에서 문제 %d건\n%s" % (len(bad), "\n".join(bad[:8]))
subprocess.run([venvpy, os.path.join(appdir, "notify.py"), msg], timeout=30)
PYEOF
    fi
  fi
fi

# 7) 쌓이기만 하는 상태 파일 정리
# state/job-*.json 은 끝난 작업의 흔적이다. 3일 넘은 것은 archive 로.
mkdir -p "$AGENT/state/archive"
find "$AGENT/state" -maxdepth 1 -name "job-*.json" -mtime +3 \
  -exec mv {} "$AGENT/state/archive/" \; 2>/dev/null || true
# done/ 은 완료 기록. 30일 넘은 것만 지운다.
find "$AGENT/done" -maxdepth 1 -name "*.json" -mtime +30 -delete 2>/dev/null || true
# shots/ 는 검증용 화면 캡처. 7일 넘은 png 만 지운다.
find "$AGENT/shots" -maxdepth 1 -name "*.png" -mtime +7 -delete 2>/dev/null || true

# 8) 로그 크기 제한 — 이 파일에서 유일한 곳.
#    launchd 는 덧붙이기만 하므로 한 달이면 수백 MB 가 된다. 지우지 않고 줄인다.
for f in "$AGENT"/logs/*.log "$LOG"; do
  [ -f "$f" ] || continue
  LIMIT=1000000
  case "$f" in
    *webui.out.log|*guest.out.log|*queue.out.log) LIMIT=3000000 ;;
  esac
  sz=$(wc -c < "$f" 2>/dev/null | tr -d ' ')
  [ -n "$sz" ] && [ "$sz" -gt "$LIMIT" ] || continue
  tail -n 3000 "$f" > "$f.tmp" 2>/dev/null && mv "$f.tmp" "$f" 2>/dev/null || rm -f "$f.tmp"
done

