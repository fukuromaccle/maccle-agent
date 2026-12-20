#!/bin/bash
# rollback.sh — 이전 안정 슬롯으로 즉시 되돌린다.
#
#   bash ~/maccle/infra/rollback.sh            반대편 슬롯으로
#   bash ~/maccle/infra/rollback.sh green      지정한 슬롯으로
#
# 긴급할 때 쓰는 한 줄이다. deploy.sh 가 실패하면 자동으로도 불린다.
set -uo pipefail

ROOT="${MACCLE_ROOT:-$HOME/maccle}"
SHARED="${MACCLE_SHARED_DIR:-$HOME/agent}"
DEP="$SHARED/deploy"
LOG="$SHARED/logs/deploy.log"
RLOG="$SHARED/logs/deploy_rollback.log"
UID_N=$(id -u)

mkdir -p "$SHARED/logs"
say() { echo "[$(date '+%H:%M:%S')] [rollback] $*" | tee -a "$RLOG"; }

TARGET="${1:-}"
if [ -z "$TARGET" ]; then
  now=$(basename "$(readlink "$ROOT/current")")
  if [ "$now" = "blue" ]; then TARGET="green"; else TARGET="blue"; fi
fi
SB="$ROOT/slots/$TARGET"
if [ ! -d "$SB/app" ]; then
  say "롤백 대상 없음: $TARGET"
  exit 2
fi

PREV=$(basename "$(readlink "$ROOT/current")")
say "롤백: current → $TARGET (이전 활성=$PREV)"
ln -sfn "$SB" "$ROOT/current.new" && mv -fh "$ROOT/current.new" "$ROOT/current"
chmod -R u+w "$SB/app" 2>/dev/null || true
# 되돌린 뒤에는 새 활성(=$SB)을 잠그고, 방금까지 활성이던 슬롯은 열어 둔다.
if [ "$PREV" != "$TARGET" ] && [ -d "$ROOT/slots/$PREV/app" ]; then
  chmod -R u+w "$ROOT/slots/$PREV/app" 2>/dev/null || true
fi

"$SB/.venv/bin/python" "$ROOT/infra/gen_plists.py" "$TARGET" >> "$LOG" 2>&1 || true

for s in webui queue sched proactive telegram shotter guest guestqueue guestsched guibridge watchdog; do
  f="$HOME/Library/LaunchAgents/com.agent.$s.plist"
  [ -f "$f" ] || continue
  launchctl bootout "gui/$UID_N/com.agent.$s" >/dev/null 2>&1
  for i in $(seq 1 30); do
    launchctl list 2>/dev/null | awk -v L="com.agent.$s" '$3==L' | grep -q . || break
    sleep 1
  done
  for try in 1 2 3 4 5; do
    launchctl bootstrap "gui/$UID_N" "$f" >/dev/null 2>&1 && break
    launchctl list 2>/dev/null | awk -v L="com.agent.$s" '$3==L' | grep -q . && break
    sleep 3
  done
done

sleep 10
w=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 http://127.0.0.1:8765/)
g=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 http://127.0.0.1:8766/health)
say "롤백 후 확인: web=$w guest=$g"

"/usr/bin/python3" - "$DEP/status.json" "$TARGET" "$w" "$g" <<'PY'
import json, os, sys, time
p, slot, w, g = sys.argv[1:5]
d = {}
if os.path.exists(p):
    try:
        d = json.load(open(p))
    except Exception:
        d = {}
d.update({"phase": "rolled_back", "ok": False,
          "message": f"롤백 완료 → {slot} (web={w} guest={g})",
          "rolledBack": True, "slot": slot,
          "at": time.strftime("%Y-%m-%d %H:%M:%S")})
open(p + ".tmp", "w").write(json.dumps(d, ensure_ascii=False, indent=1))
os.replace(p + ".tmp", p)
PY

# 새 활성 슬롯 잠그기(서비스가 이미 메모리에 올린 뒤)
if ! chmod -R a-w "$SB/app" 2>/dev/null; then
  say "경고: 롤백한 활성 슬롯을 잠그지 못했다"
fi

rm -f "$DEP/deploy.lock"
say "롤백 끝"
