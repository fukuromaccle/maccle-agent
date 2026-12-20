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
# 로그는 부르는 쪽에서 리다이렉트한다. 여기서 tee 로 또 쓰면 두 줄씩 찍힌다.
say() { echo "[$(date '+%H:%M:%S')] [update] $*"; }
mkdir -p "$SHARED/logs" "$SHARED/state" "$SHARED/deploy"

# 저장소가 비공개면 clone 에도 토큰이 필요하다(저장소 밖 파일 또는 gh).
TOK="${MACCLE_GH_TOKEN:-}"
if [ -z "$TOK" ] && [ -r "$SHARED/secrets/github_token" ]; then
  TOK=$(head -1 "$SHARED/secrets/github_token" | tr -d '[:space:]')
fi
if [ -z "$TOK" ] && command -v gh >/dev/null 2>&1; then
  TOK=$(gh auth token 2>/dev/null || true)
fi
REPO_URL="https://github.com/$REPO.git"
if [ -n "$TOK" ]; then
  REPO_URL="https://x-access-token:${TOK}@github.com/$REPO.git"
fi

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
      "$REPO_URL" "$TMP/src" >> "$LOG" 2>&1; then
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
/usr/bin/python3 - "$SBA" "$GOT" <<'PY' >> "$LOG" 2>&1 || true
import json, sys, time
from pathlib import Path
app, sha = Path(sys.argv[1]), sys.argv[2]
pkg = {}
try:
    pkg = json.loads((app / "version.json").read_text())
except Exception:
    pass
pkg.update({"commit": sha, "at": time.strftime("%Y-%m-%d %H:%M:%S")})
(app / "version.json").write_text(json.dumps(pkg, ensure_ascii=False, indent=1))
print("[update] version.json =", sha)
PY

# 5-1) 배포가 설치 커밋을 기록하도록 넘긴다.
#   deploy.sh 가 이 파일을 읽어 $SHARED/state/installed_commit 과
#   활성 슬롯 version.json 을 갱신한다. 예전엔 update_apply 만 기록해서,
#   맥클이 직접 배포(deploy_request.sh)한 경우 기록이 낡은 채로 남아
#   "최신인데 업데이트 있음"이 떴다( 신고).
printf '%s\n' "$GOT" > "$SHARED/state/deploy_commit.pending" || true

# 6) 배포(검사 → 전환 → 실패하면 롤백)
say "배포 요청"
# 이전 배포의 status.json 을 지운다. 안 지우면 데몬이 '바뀐 것 없음'으로
# 건너뛸 때 옛 DONE 을 이번 결과로 잘못 읽는다( 실제 사고).
rm -f "$SHARED/deploy/status.json"
# deploy_request.sh 는 설치마다 위치가 다르다($ROOT/scripts 또는 $SHARED/bin).
REQ=""
for c in "$SHARED/bin/deploy_request.sh" "$ROOT/scripts/deploy_request.sh" \
         "$ROOT/infra/deploy_request.sh"; do
  [ -x "$c" ] && { REQ="$c"; break; }
done
if [ -z "$REQ" ]; then
  say "deploy_request.sh 를 찾지 못했습니다. 배포를 요청할 수 없습니다."
  rm -rf "$TMP"; echo "NO_DEPLOYER"; exit 9
fi
bash "$REQ" "GitHub 업데이트 $GOT" >> "$LOG" 2>&1

# deploy_result.sh 는 최대 120초를 붙잡고 있으므로 여기서는 쓰지 않는다.
# status.json 을 직접 읽어 phase 가 done/failed 로 끝날 때까지 짧게 기다린다.
STATUSF="$SHARED/deploy/status.json"
TRIGF="$SHARED/deploy/trigger.json"
RES="TIMEOUT"
for i in $(seq 1 60); do
  sleep 3
  if [ -f "$TRIGF" ]; then continue; fi          # 아직 데몬이 안 집었다
  SNAP=$(/usr/bin/python3 -c '
import json,sys
try: d=json.load(open(sys.argv[1]))
except Exception: print("?|None|"); raise SystemExit
print("%s|%s|%s" % (d.get("phase","?"), d.get("ok"), d.get("slot","")))
' "$STATUSF" 2>/dev/null)
  IFS='|' read -r PH OK SL <<< "${SNAP:-?|None|}"
  case "$PH" in
    done)      [ "$OK" = "True" ] && RES="DONE $SL" || RES="FAILED"; break;;
    failed)    RES="FAILED"; break;;
    rolledback|rolled_back) RES="ROLLED_BACK"; break;;
  esac
done

case "$RES" in
  DONE*)
    # 정말 새 코드가 활성 슬롯에 있는지 확인한다(건너뜀·오독 방지).
    ACT=$(readlink "$ROOT/current")
    HAVE=$(/usr/bin/python3 -c '
import json,sys
try: print(json.load(open(sys.argv[1])).get("commit",""))
except Exception: print("")
' "$ACT/app/version.json" 2>/dev/null)
    if [ "$HAVE" != "$GOT" ]; then
      say "배포는 끝났지만 활성 코드가 $GOT 가 아닙니다(지금: ${HAVE:-모름})."
      echo "MISMATCH ${HAVE:-}"
      rm -rf "$TMP"; exit 8
    fi
    printf '%s\n' "$GOT" > "$STAMP"
    say "업데이트 완료: $GOT ($RES)"
    echo "UPDATED $GOT";;
  ROLLED_BACK*)
    say "검사 실패로 되돌렸습니다. 이전 버전 그대로입니다."
    echo "ROLLED_BACK";;
  FAILED)
    say "배포 검사에서 멈췄습니다. 이전 버전으로 되돌렸거나 그대로입니다."
    echo "FAILED";;
  *)
    say "배포가 아직 끝나지 않았습니다. 잠시 뒤 설정에서 다시 확인해 주세요."
    echo "PENDING";;
esac
rm -rf "$TMP"
