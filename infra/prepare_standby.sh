#!/bin/bash
# prepare_standby.sh — 대기 슬롯을 활성 슬롯의 최신 코드로 깨끗하게 맞춘다.
#
# 맥클이 자기 코드를 고칠 때 가장 먼저 부르는 스크립트다.
# 활성 슬롯은 건드리지 않고, 대기 슬롯만 손댈 수 있게 준비한다.
#
#   bash ~/maccle/infra/prepare_standby.sh
#
# 출력 마지막 줄의 STANDBY= 가 고쳐야 할 경로다.
set -uo pipefail

ROOT="${MACCLE_ROOT:-$HOME/maccle}"
SHARED="${MACCLE_SHARED_DIR:-$HOME/agent}"
LOG="$SHARED/logs/deploy.log"
STAMP=$(date '+%Y-%m-%d %H:%M:%S')

mkdir -p "$SHARED/logs" "$SHARED/deploy"
say() { echo "[$(date '+%H:%M:%S')] [prepare] $*" | tee -a "$LOG"; }

cur=$(readlink "$ROOT/current" 2>/dev/null || true)
[ -n "$cur" ] || { say "current 심볼릭이 없다. 블루-그린이 설치되지 않았다"; exit 2; }
cur_name=$(basename "$cur")
if [ "$cur_name" = "blue" ]; then standby="green"; else standby="blue"; fi
SB="$ROOT/slots/$standby"

say "활성=$cur_name → 대기=$standby 준비 시작"

# 1) 배포가 이미 돌고 있으면 중단
if [ -f "$SHARED/deploy/deploy.lock" ]; then
  say "배포가 진행 중이다(deploy.lock). 중단"
  exit 3
fi

# 2) 대기 슬롯 쓰기 권한 열기
chmod -R u+w "$SB/app" 2>/dev/null || true

# 3) 활성 슬롯 코드를 대기 슬롯으로 깨끗하게 동기화
#    .venv·__pycache__·백업 파일은 복사하지 않는다.
if ! rsync -a --delete \
      --exclude='.venv' --exclude='__pycache__' --exclude='*.bak-*' --exclude='*.pyc' \
      "$cur/app/" "$SB/app/" >> "$LOG" 2>&1; then
  say "rsync 실패. 중단"
  exit 4
fi

# 4) 스냅샷: 지금 대기 슬롯 상태를 기록한다(롤백 때 근거가 된다)
mkdir -p "$SHARED/deploy/snapshots"
"$SB/.venv/bin/python" - "$cur" "$SB" "$STAMP" "$SHARED" >> "$LOG" 2>&1 <<'PY'
import hashlib, json, os, sys
from pathlib import Path
cur, sb, stamp, shared = sys.argv[1:5]
def digest(root):
    out = {}
    for p in sorted(Path(root, "app").rglob("*.py")):
        if "__pycache__" in str(p):
            continue
        out[str(p.relative_to(root))] = hashlib.sha256(p.read_bytes()).hexdigest()[:16]
    return out
snap = {"at": stamp, "from": cur, "to": sb, "before": digest(sb)}
name = "standby-" + stamp.replace(" ", "_").replace(":", "") + ".json"
Path(shared, "deploy", "snapshots", name).write_text(
    json.dumps(snap, ensure_ascii=False, indent=1))
print("[prepare] 스냅샷 기록", len(snap["before"]), "파일")
PY

# 5) requirements.txt 가 바뀌었으면 대기 슬롯 venv 에만 설치한다.
#    슬롯마다 venv 가 따로 있어야 롤백할 때 옛 의존성으로 정확히 돌아간다.
if ! diff -q "$cur/app/requirements.txt" "$SB/app/requirements.txt" >/dev/null 2>&1; then
  say "requirements.txt 변경 감지 → 대기 venv 에 설치"
  UV="$(command -v uv || echo "$HOME/.local/bin/uv")"
  if ! VIRTUAL_ENV="$SB/.venv" "$UV" pip install -q -r "$SB/app/requirements.txt" >> "$LOG" 2>&1; then
    say "의존성 설치 실패. 중단"
    exit 5
  fi
fi

chmod -R u+w "$SB/app" 2>/dev/null || true
say "준비 완료: $SB/app (수정 가능)"
echo "STANDBY=$SB"
