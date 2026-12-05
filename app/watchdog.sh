#!/bin/bash
# 맥미니 에이전트 자가 점검·복구 스크립트
# 15분마다 launchd 가 실행한다. 죽은 서비스만 다시 띄운다.
set -u
AGENT="$HOME/agent"
LOG="$AGENT/logs/watchdog.log"
mkdir -p "$AGENT/logs"

say() { echo "[$(date '+%m-%d %H:%M:%S')] $*" >> "$LOG"; }

# 배포(블루-그린 전환)가 진행 중이면 자동 복구를 멈춘다. 전환 중 재시작이 겹치면
# 새 슬롯이 뜨기도 전에 옛 프로세스가 되살아나 롤백 판정이 틀어진다.
DEPLOY_LOCK="$HOME/agent/deploy/deploy.lock"
if [ -f "$DEPLOY_LOCK" ]; then
  AGE=$(( $(date +%s) - $(stat -f %m "$DEPLOY_LOCK" 2>/dev/null || echo 0) ))
  if [ "$AGE" -lt 1800 ]; then
    say "배포 진행 중(락 ${AGE}초) — 이번 점검은 건너뜀"
    exit 0
  fi
  say "오래된 배포 락(${AGE}초) — 무시하고 계속"
fi

# 로그가 너무 커지지 않게
for f in "$LOG"; do
  if [ -f "$f" ] && [ "$(wc -c < "$f")" -gt 500000 ]; then
    tail -2000 "$f" > "$f.tmp" && mv "$f.tmp" "$f"
  fi
done

reload() {
  local name="$1" plist="$HOME/Library/LaunchAgents/com.agent.$1.plist"
  [ -f "$plist" ] || { say "$name: plist 없음"; return; }
  launchctl unload "$plist" >/dev/null 2>&1
  launchctl load "$plist" >/dev/null 2>&1
  say "$name: 다시 띄움"
}

# 1) 크롬 CDP
if ! curl -s --max-time 4 http://127.0.0.1:9333/json/version >/dev/null 2>&1; then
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
if ! curl -s -o /dev/null --max-time 4 http://127.0.0.1:8765/ 2>/dev/null; then
  say "웹 콘솔 응답 없음"
  reload webui
fi

# 3) launchd 서비스가 목록에 없으면 올린다
for s in queue sched proactive webui; do
  if ! launchctl list 2>/dev/null | grep -q "com.agent.$s"; then
    say "$s: 목록에 없음"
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
for f in "$AGENT/logs"/*.log; do
  [ -f "$f" ] || continue
  if [ "$(wc -c < "$f" 2>/dev/null || echo 0)" -gt 2000000 ]; then
    tail -4000 "$f" > "$f.tmp" 2>/dev/null && mv "$f.tmp" "$f"
  fi
done

# 4-3) 대기 작업·로그인 카드가 짝을 잃고 남으면 정리한다.
# 사람이 로그인을 안 넣고 잊으면 화면이 영원히 "입력 필요"로 굳는다.
cd "$AGENT/app" && .venv/bin/python - >> "$LOG" 2>&1 <<'PYEOF'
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
  cd "$AGENT/app" && .venv/bin/python clean_tabs.py >> "$LOG" 2>&1
fi
