#!/bin/bash
# deployer.sh — 독립 배포 데몬. launchd WatchPaths 가 trigger.json 변경을 감지하면 부른다.
# 맥클과 프로세스 그룹이 분리돼 있어 deploy 중 자기 재시작에 죽지 않는다.
# (macOS 에는 flock 이 없다 → mkdir 로 원자적 락)
set -uo pipefail
R="$HOME/maccle"
SHARED="$HOME/agent"
DEP="$SHARED/deploy"
LOG="$SHARED/logs/deploy.log"
PYBIN=/usr/bin/python3
stamp() { date '+%Y-%m-%d %H:%M:%S'; }

echo "[$(stamp)] [deployer] 깨어남" >> "$LOG"

if [ ! -f "$DEP/trigger.json" ]; then
  echo "[$(stamp)] [deployer] 트리거 없음 — 종료" >> "$LOG"
  exit 0
fi

# ── 중복 배포 차단 ─────────────────────────────────────────────
# 맥클이 같은 변경을 여러 번 요청하면(예: WAITING 을 실패로 오해하고 재시도)
# 대기 슬롯 코드가 같아도 매번 새로 배포해 슬롯을 계속 뒤집는다.
# 활성 슬롯 코드와 대기 슬롯 코드가 '완전히 같으면' 배포할 것이 없다 → 건너뛴다.
hash_slot() {  # hash_slot <슬롯이름>
  local d="$R/slots/$1/app"
  [ -d "$d" ] || { echo ""; return; }
  ( cd "$d" && find . \( -name '*.py' -o -name '*.html' -o -name '*.sh' -o -name '*.json' \) -type f 2>/dev/null \
      | sort | xargs cat 2>/dev/null | shasum -a 256 | cut -d' ' -f1 )
}
CUR_NAME=$(basename "$(readlink "$R/current")")
if [ "$CUR_NAME" = "blue" ]; then SB_NAME=green; else SB_NAME=blue; fi
CUR_H=$(hash_slot "$CUR_NAME")
SB_H=$(hash_slot "$SB_NAME")
if [ -n "$CUR_H" ] && [ "$CUR_H" = "$SB_H" ]; then
  echo "[$(stamp)] [deployer] 활성($CUR_NAME)과 대기($SB_NAME) 코드가 같다 — 배포할 변경 없음, 건너뜀" >> "$LOG"
  rm -f "$DEP/trigger.json"
  exit 0
fi

# 중복 실행 방지 (mkdir 은 원자적이다)
LOCKDIR="$DEP/deployer.lockdir"
if ! mkdir "$LOCKDIR" 2>/dev/null; then
  age=$(( $(date +%s) - $(stat -f %m "$LOCKDIR" 2>/dev/null || echo 0) ))
  if [ "$age" -lt 900 ]; then
    echo "[$(stamp)] [deployer] 이미 실행 중(${age}초) — 종료" >> "$LOG"
    exit 0
  fi
  echo "[$(stamp)] [deployer] 오래된 락(${age}초) 정리" >> "$LOG"
  rmdir "$LOCKDIR" 2>/dev/null
  mkdir "$LOCKDIR" 2>/dev/null || exit 0
fi
trap 'rmdir "$LOCKDIR" 2>/dev/null' EXIT

bash "$R/infra/deploy.sh" --from-trigger >> "$LOG" 2>&1
rc=$?
echo "[$(stamp)] [deployer] deploy.sh 종료코드=$rc" >> "$LOG"
exit 0
