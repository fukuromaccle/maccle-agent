#!/bin/bash
# deploy.sh — 대기 슬롯을 검증하고 활성 슬롯과 원자적으로 바꾼다.
#
#   bash ~/maccle/infra/deploy.sh            직접 실행
#   bash ~/maccle/infra/deploy.sh --from-trigger   배포 데몬이 부른다
#
# 원칙
#   · 전환 전에 실패하면 아무것도 바꾸지 않는다(운영 슬롯 무영향).
#   · 전환 뒤에 실패하면 rollback.sh 로 즉시 되돌린다.
#   · 어느 경우에도 운영은 멈추지 않는다.
set -uo pipefail

ROOT="${MACCLE_ROOT:-$HOME/maccle}"
SHARED="${MACCLE_SHARED_DIR:-$HOME/agent}"
DEP="$SHARED/deploy"
LOG="$SHARED/logs/deploy.log"
RLOG="$SHARED/logs/deploy_rollback.log"
LOCK="$DEP/deploy.lock"
STATUS="$DEP/status.json"
UID_N=$(id -u)
STAMP=$(date '+%Y-%m-%d %H:%M:%S')
PYBIN="/usr/bin/python3"          # 상태 기록용(항상 있다)

mkdir -p "$DEP" "$SHARED/logs"
say() { echo "[$(date '+%H:%M:%S')] [deploy] $*"; }

status() {  # status <phase> <ok> <message> [extra-json]
  "$PYBIN" - "$STATUS" "$1" "$2" "$3" "${4:-{\}}" <<'PY' 2>/dev/null || true
import json, os, sys, time
p, phase, ok, msg, extra = sys.argv[1:6]
d = {}
if os.path.exists(p):
    try:
        d = json.load(open(p))
    except Exception:
        d = {}
if not d:
    d["started"] = time.strftime("%Y-%m-%d %H:%M:%S")
d.pop("rolledBack", None)          # 이전 배포의 롤백 흔적을 물려받지 않는다
d.update({"phase": phase, "ok": ok == "true", "message": msg,
          "at": time.strftime("%Y-%m-%d %H:%M:%S")})
try:
    d.update(json.loads(extra))
except Exception:
    pass
tmp = p + ".tmp"
open(tmp, "w").write(json.dumps(d, ensure_ascii=False, indent=1))
os.replace(tmp, p)
PY
}

fail() {  # 전환 전 실패: 아무것도 바꾸지 않고 끝낸다
  say "중단($1): $2"
  status "$1" false "$2"
  rm -f "$LOCK"
  exit 1
}

# ---------------------------------------------------------------- 1) 락
if [ -f "$LOCK" ]; then
  age=$(( $(date +%s) - $(stat -f %m "$LOCK" 2>/dev/null || echo 0) ))
  if [ "$age" -lt 1800 ]; then
    say "다른 배포가 진행 중(락 ${age}초). 중단"
    exit 2
  fi
  say "오래된 락(${age}초) 정리"
fi
echo "$$ $STAMP" > "$LOCK"
trap 'rm -f "$LOCK"' EXIT

# ---------------------------------------------------------------- 트리거
if [ "${1:-}" = "--from-trigger" ] && [ -f "$DEP/trigger.json" ]; then
  SUMMARY=$("$PYBIN" -c "import json;print(json.load(open('$DEP/trigger.json')).get('summary',''))" 2>/dev/null || echo "")
  say "트리거 확인: ${SUMMARY:0:120}"
fi

# ---------------------------------------------------------------- 대상 슬롯
CUR=$(readlink "$ROOT/current"); CUR_NAME=$(basename "$CUR")
if [ "$CUR_NAME" = "blue" ]; then SB_NAME="green"; else SB_NAME="blue"; fi
SB="$ROOT/slots/$SB_NAME"
[ -d "$SB/app" ] || fail "precheck" "대기 슬롯이 없다: $SB"
[ -f "$SB/app/webui.py" ] || fail "precheck" "대기 슬롯에 webui.py 가 없다"

status "precheck" true "활성=$CUR_NAME → 대기=$SB_NAME" \
       "{\"from\":\"$CUR_NAME\",\"to\":\"$SB_NAME\"}"
say "대상 확정: $CUR_NAME → $SB_NAME"

# ---------------------------------------------------------------- 2) 정적 게이트
say "게이트: py_compile"
if ! "$SB/.venv/bin/python" -m compileall -q "$SB/app" >> "$LOG" 2>&1; then
  fail "compile" "py_compile 실패(문법 오류)"
fi

say "게이트: UI 빌드(node --check 포함)"
if ! ( cd "$SB/app" && PATH="/opt/homebrew/bin:/usr/local/bin:$PATH" \
       "$SB/.venv/bin/python" build_ui.py >> "$LOG" 2>&1 ); then
  fail "build_ui" "build_ui 실패"
fi

# regress.py 는 실제 브라우저로 검색을 돌린다(수 분). 배포 게이트가 아니다.
for t in jsoncheck.py keycheck.py uicheck.py; do
  [ -f "$SB/app/$t" ] || continue
  say "게이트: $t"
  if ! ( cd "$SB/app" && MACCLE_SHARED_DIR="$SHARED" "$SB/.venv/bin/python" "$t" >> "$LOG" 2>&1 ); then
    fail "test:$t" "$t 실패"
  fi
done

# ---------------------------------------------------------------- 3) 카나리
CANARY_PORT="${MACCLE_CANARY_PORT:-18765}"
say "카나리 기동 :$CANARY_PORT (백그라운드 워커 차단)"
( cd "$SB/app" && MACCLE_CANARY_MODE=1 MACCLE_SHARED_DIR="$SHARED" \
    MACCLE_SLOT="$SB_NAME" PYTHONDONTWRITEBYTECODE=1 \
    "$SB/.venv/bin/python" -m uvicorn webui:app --host 127.0.0.1 --port "$CANARY_PORT" \
    >> "$SHARED/logs/canary.log" 2>&1 & echo $! > "$DEP/canary.pid" )
sleep 8
ok=0
for i in 1 2 3 4 5 6; do
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 4 "http://127.0.0.1:$CANARY_PORT/")
  [ "$code" = "200" ] && { ok=1; break; }
  sleep 2
done
kill "$(cat "$DEP/canary.pid" 2>/dev/null)" 2>/dev/null
pkill -f "port $CANARY_PORT" 2>/dev/null
sleep 1
if [ "$ok" -ne 1 ]; then
  tail -20 "$SHARED/logs/canary.log" >> "$LOG" 2>/dev/null
  fail "canary" "카나리 응답 없음"
fi
say "카나리 통과"

# ---------------------------------------------------------------- 4) 큐 드레인
say "작업 큐 드레인 확인"
for i in $(seq 1 30); do
  if [ -f "$SHARED/state/running.json" ]; then
    age=$(( $(date +%s) - $(stat -f %m "$SHARED/state/running.json" 2>/dev/null || echo 0) ))
    [ "$age" -lt 60 ] && { sleep 3; continue; }
  fi
  break
done
say "큐 정리 완료"

mkdir -p "$DEP/snapshots"
tar -czf "$DEP/snapshots/state-$(date +%Y%m%d-%H%M%S).tar.gz" -C "$SHARED" state 2>/dev/null || true

# ---------------------------------------------------------------- 5) 전환
status "cutover" true "심볼릭 교체" "{\"from\":\"$CUR_NAME\",\"to\":\"$SB_NAME\"}"
say "전환: current → $SB_NAME"
# macOS 의 mv -f 는 심볼릭을 따라가 디렉터리로 옮긴다. -h 를 줘야 링크 자체가 바뀐다.
ln -sfn "$SB" "$ROOT/current.new" && mv -fh "$ROOT/current.new" "$ROOT/current"
[ "$(basename "$(readlink "$ROOT/current")")" = "$SB_NAME" ] || fail "cutover" "심볼릭 교체 실패"

# 새 활성 슬롯은 읽기 전용으로, 옛 슬롯은 다음 배포를 위해 쓸 수 있게.
# 서비스가 이미 이 코드를 읽어 메모리에 올렸으므로, 지금 잠가도 영향이 없다.
# 잠금에 실패하면 경고만 남긴다(운영을 멈추지는 않는다).
if ! chmod -R a-w "$SB/app" 2>/dev/null; then
  say "경고: 새 활성 슬롯을 읽기 전용으로 잠그지 못했다"
fi
chmod -R u+w "$CUR/app" 2>/dev/null || true
if [ -w "$SB/app" ]; then
  say "경고: $SB/app 이 아직 쓰기 가능하다(잠금 확인 필요)"
fi

"$SB/.venv/bin/python" "$ROOT/infra/gen_plists.py" "$SB_NAME" >> "$LOG" 2>&1 || true

restart_one() {
  local s="$1" f="$HOME/Library/LaunchAgents/com.agent.$1.plist" out rc i
  [ -f "$f" ] || return 0
  launchctl bootout "gui/$UID_N/com.agent.$s" >/dev/null 2>&1
  # bootout 은 비동기다. 목록에서 사라질 때까지 기다린다.
  for i in $(seq 1 30); do
    launchctl list 2>/dev/null | awk -v L="com.agent.$s" '$3==L' | grep -q . || break
    sleep 1
  done
  for try in 1 2 3 4 5; do
    out=$(launchctl bootstrap "gui/$UID_N" "$f" 2>&1); rc=$?
    [ $rc -eq 0 ] && return 0
    launchctl list 2>/dev/null | awk -v L="com.agent.$s" '$3==L' | grep -q . && return 0
    say "재시작 재시도 $s ($try/5): $out"
    sleep 3
  done
  say "재시작 실패: $s — $out"
  return 1
}

restart_fail=0
for s in webui queue sched proactive telegram shotter guest guestqueue guestsched guibridge watchdog; do
  restart_one "$s" || restart_fail=$((restart_fail+1))
done
say "서비스 재시작 완료(실패 ${restart_fail}개)"

# ---------------------------------------------------------------- 6) 소크
say "안정화 검사 30초 (기동 대기 8초)"
sleep 8
# 데몬 생존 판정은 launchctl list 의 PID 칸으로 한다.
# 라벨 문자열 검색은 'com.agent.queue' 가 'com.agent.guestqueue' 에도 걸려
# 재시작 직후 오탐을 낸다(실제로 이것 때문에 정상 배포가 롤백됐다).
alive() {  # alive <라벨>  → 실행 중이면 0
  launchctl list 2>/dev/null | awk -v L="com.agent.$1" '$3==L && $1!="-" {f=1} END{exit !f}'
}
fails=0
for i in $(seq 1 10); do
  sleep 3
  w=$(curl -s -o /dev/null -w '%{http_code}' --max-time 4 http://127.0.0.1:8765/)
  g=$(curl -s -o /dev/null -w '%{http_code}' --max-time 4 http://127.0.0.1:8766/health)
  miss=""
  for s in queue sched proactive telegram; do
    alive "$s" || miss="$miss $s"
  done
  if [ "$w" != "200" ] || [ "$g" != "200" ] || [ -n "$miss" ]; then
    fails=$((fails+1))
    say "  검사 $i: web=$w guest=$g 없음:$miss"
  fi
done

if [ "$fails" -gt 0 ]; then
  status "soak" false "안정화 실패 ${fails}회 → 자동 롤백" "{\"rolledBack\":true}"
  say "안정화 실패(${fails}회) → 롤백 시작"
  bash "$ROOT/infra/rollback.sh" "$CUR_NAME" 2>&1 | tee -a "$RLOG"
  exit 6
fi

# 설치 커밋 기록을 갱신한다.
#   이걸 빼먹으면 update_check 가 옛 커밋과 GitHub 최신을 비교해,
#   이미 최신 코드를 돌리는데도 '업데이트 있음'이라고 표시한다
#   (2026-12-08 신고: "내 맥클이 제일 최신인데 업데이트가 있다고 뜬다").
PEND="$SHARED/state/deploy_commit.pending"
if [ -f "$PEND" ]; then
  NEWC=$(head -1 "$PEND" | tr -d '[:space:]')
  if [ -n "$NEWC" ]; then
    printf '%s\n' "$NEWC" > "$SHARED/state/installed_commit"
    # ★전환 직후 슬롯은 a-w 로 잠겨 있다. chmod 없이 쓰면 조용히 실패해
    #   version.json 이 옛 커밋에 머문다(2026-12-08 실측).
    "$PYBIN" - "$SB/app/version.json" "$NEWC" <<'PYJSON' 2>&1 | while read -r l; do say "  $l"; done
import json, os, stat, sys, time
p, sha = sys.argv[1], sys.argv[2]
d = {"name": "maccle"}
try:
    d = json.load(open(p))
except Exception:
    pass
d["commit"] = sha
d["at"] = time.strftime("%Y-%m-%d %H:%M:%S")
try:
    m = os.stat(p).st_mode
    os.chmod(p, m | stat.S_IWUSR)
except Exception:
    pass
open(p, "w").write(json.dumps(d, ensure_ascii=False, indent=1))
try:
    os.chmod(p, os.stat(p).st_mode & ~stat.S_IWUSR)
except Exception:
    pass
print("version.json =", sha)
PYJSON
    say "설치 커밋 기록: $NEWC"
  fi
  rm -f "$PEND"
fi

say "배포 완료: $SB_NAME"
status "done" true "전환 완료: $SB_NAME" "{\"slot\":\"$SB_NAME\"}"
rm -f "$DEP/trigger.json"
echo "DEPLOY_OK slot=$SB_NAME"
