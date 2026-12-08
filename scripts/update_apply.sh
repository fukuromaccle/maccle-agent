#!/bin/bash
# update_apply.sh — GitHub 최신본을 받아 이 맥의 맥클에 적용한다.
#
#   bash ~/maccle/scripts/update_apply.sh            최신으로 업데이트
#   bash ~/maccle/scripts/update_apply.sh --check     확인만
#
# 안전 원칙 (deploy.sh 와 같은 생각)
#   · 받은 코드는 **대기 슬롯에만** 먼저 넣는다. 지금 도는 코드는 안 건드린다.
#   · 그다음 deploy.sh 가 검사(py_compile·UI 빌드·jsoncheck·keycheck·uicheck)를
#     통과한 것만 활성으로 바꾼다. 실패하면 자동 롤백된다.
#   · 사용자 데이터($HOME/agent)는 건드리지 않는다. 코드만 바뀐다.
#   · 설치 기록($HOME/agent/state/installed_commit)에 적용한 커밋을 적는다.
set -uo pipefail
REPO="${MACCLE_REPO:-fukuromaccle/maccle-agent}"
BRANCH="${MACCLE_BRANCH:-main}"
ROOT="${MACCLE_ROOT:-$HOME/maccle}"
SHARED="${MACCLE_SHARED_DIR:-$HOME/agent}"
LOG="$SHARED/logs/update.log"
STAMP="$SHARED/state/installed_commit"
TMP="$SHARED/deploy/update-$$"
say() { echo "[$(date '+%H:%M:%S')] [update] $*" | tee -a "$LOG"; }
mkdir -p "$SHARED/logs" "$SHARED/state" "$SHARED/deploy"

if [ "${1:-}" = "--check" ]; then
  exec bash "$ROOT/scripts/update_check.sh" --json
fi

# 1) 배포가 이미 돌고 있으면 멈춘다
if [ -f "$SHARED/deploy/deploy.lock" ]; then
  say "배포가 진행 중이다. 잠시 뒤 다시 해 주세요."
  exit 3
fi

say "최신 확인 ($REPO@$BRANCH)"
CHK=$(bash "$ROOT/scripts/update_check.sh" --json) || { say "GitHub 확인 실패"; exit 4; }
STATE=$(printf '%s' "$CHK" | /usr/bin/python3 -c 'import json,sys;print(json.load(sys.stdin).get("state",""))' 2>/dev/null)
LATEST=$(printf '%s' "$CHK" | /usr/bin/python3 -c 'import json,sys;print(json.load(sys.stdin).get("latest",""))' 2>/dev/null)
if [ "$STATE" = "current" ]; then
  say "이미 최신입니다 ($LATEST)"
  echo "ALREADY_CURRENT $LATEST"
  exit 0
fi
say "받을 커밋: ${LATEST:-?}"

# 2) 받기 (얇은 clone — 이력 없이 최신 한 벌만)
rm -rf "$TMP"; mkdir -p "$TMP"
if ! git clone --depth 1 --branch "$BRANCH" \
      "https://github.com/$REPO.git" "$TMP/src" >> "$LOG" 2>&1; then
  say "내려받기 실패"; rm -rf "$TMP"; exit 5
fi
GOT=$(git -C "$TMP/src" rev-parse --short=12 HEAD)
say "받음: $GOT"

# 3) 대기 슬롯 준비(활성 코드로 깨끗이 맞춘 뒤 받은 코드로 덮는다)
if ! bash "$ROOT/infra/prepare_standby.sh" >> "$LOG" 2>&1; then
  say "대기 슬롯 준비 실패"; rm -rf "$TMP"; exit 6
fi
CUR=$(basename "$(readlink "$ROOT/current")")
if [ "$CUR" = "blue" ]; then SB=green; else SB=blue; fi
SBA="$ROOT/slots/$SB/app"
say "대기 슬롯: $SB"

# 4) 받은 코드를 대기 슬롯에 반영.
#    저장소에 없는 파일(맥별 plist·백업 등)은 지우지 않는다.
#    저장소에서 지워진 .py 는 --delete 로 정리한다(코드만).
chmod -R u+w "$SBA" 2>/dev/null || true
if ! rsync -a \
      --exclude='.venv' --exclude='__pycache__' --exclude='*.pyc' \
      --exclude='*.bak-*' --exclude='morning.md' \
      --exclude='com.agent.*.plist' --exclude='see_chat.py' --exclude='guestui_test.py' \
      "$TMP/src/app/" "$SBA/" >> "$LOG" 2>&1; then
  say "코드 반영 실패"; rm -rf "$TMP"; exit 7
fi

# 저장소에 없는 슬롯 전용 파일은 그대로 두되, 저장소가 관리하는 .py 중
# 사라진 것은 지운다(고아 파일이 남아 import 를 흔들지 않게).
if ! /usr/bin/python3 - "$TMP/src/app" "$SBA" >> "$LOG" 2>&1 <<'PY'
import sys
from pathlib import Path
src, dst = Path(sys.argv[1]), Path(sys.argv[2])
keep = {"see_chat.py", "guestui_test.py"}
for p in dst.glob("*.py"):
    if p.name in keep:
        continue
    if not (src / p.name).exists():
        p.rename(p.with_suffix(".py.removed"))
        print("[update] 저장소에 없는 파일 치움:", p.name)
PY
then
  say "정리 단계 경고(계속 진행)"
fi

# 5) 버전 표시(화면에 보여 줄 값)
printf '%s\n' "$GOT" > "$SHARED/state/installed_commit.pending"
"$SBA/../.venv/bin/python" - "$SBA" "$GOT" >> "$LOG" 2>&1 <<'PY' || true
import json, sys, time
from pathlib import Path
app, sha = Path(sys.argv[1]), sys.argv[2]
try:
    pkg = json.loads((app / "version.json").read_text()) if (app / "version.json").exists() else {}
except Exception:
    pkg = {}
pkg.update({"commit": sha, "at": time.strftime("%Y-%m-%d %H:%M:%S")})
(app / "version.json").write_text(json.dumps(pkg, ensure_ascii=False, indent=1))
PY

# 6) 배포(검사 → 전환 → 실패하면 롤백)
say "배포 요청"
bash "$ROOT/scripts/deploy_request.sh" "GitHub 업데이트 $GOT" >> "$LOG" 2>&1
RES=""
for i in $(seq 1 40); do
  sleep 4
  [ -f "$SHARED/deploy/deploy.lock" ] && continue
  RES=$(bash "$ROOT/scripts/deploy_result.sh" 2>/dev/null | head -1)
  case "$RES" in DONE*|FAILED*|ROLLED_BACK*) break;; esac
done

case "$RES" in
  DONE*)
    printf '%s\n' "$GOT" > "$STAMP"
    rm -f "$SHARED/state/installed_commit.pending"
    say "업데이트 완료: $GOT"
    echo "UPDATED $GOT";;
  ROLLED_BACK*)
    say "검사 실패로 되돌렸습니다. 이전 버전 그대로입니다."
    echo "ROLLED_BACK";;
  *)
    say "배포 결과를 확인하지 못했습니다 ($RES)"
    echo "UNKNOWN ${RES:-}";;
esac
rm -rf "$TMP"
