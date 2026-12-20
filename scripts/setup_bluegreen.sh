#!/bin/bash
# setup_bluegreen.sh — 기존 설치를 블루-그린 구조로 바꾼다.
#
#   bash scripts/setup_bluegreen.sh
#
# 하는 일
#   1) 지금 코드를 slots/blue 로 복사하고 슬롯마다 독립 .venv 를 만든다
#   2) current 심볼릭을 blue 로 건다
#   3) infra 스크립트를 읽기 전용으로 설치한다
#   4) plist 를 current 경유로 다시 쓰고 서비스를 재시작한다
#   5) com.agent.deployer 등록
#
# 되돌리기: bash scripts/setup_bluegreen.sh --undo
set -uo pipefail

HERE="$(cd "$(dirname "$0")/.." && pwd)"
ROOT="${MACCLE_ROOT:-$HOME/maccle}"
SHARED="${MACCLE_SHARED_DIR:-$HOME/agent}"
AG="$SHARED"
LA="$HOME/Library/LaunchAgents"
UID_N=$(id -u)

say() { printf "\033[1;36m▸\033[0m %s\n" "$*"; }
die() { printf "\033[1;31m✗\033[0m %s\n" "$*"; exit 1; }

if [ "${1:-}" = "--undo" ]; then
  say "블루-그린 해제"
  launchctl bootout "gui/$UID_N/com.agent.deployer" 2>/dev/null
  rm -f "$LA/com.agent.deployer.plist"
  if [ -d "$LA/_pre_slot_backup" ]; then
    cp -f "$LA/_pre_slot_backup"/*.plist "$LA/" 2>/dev/null
    say "옛 plist 복원"
  fi
  rm -f "$ROOT/current"
  say "current 심볼릭 제거. 코드는 $ROOT/slots 에 남아 있습니다(직접 지우세요)."
  say "서비스는 옛 경로($AG/app)를 봅니다. 재시작하려면:"
  echo "  for s in webui queue sched proactive telegram shotter guest guestqueue guestsched guibridge watchdog; do"
  echo "    launchctl kickstart -k gui/\$(id -u)/com.agent.\$s 2>/dev/null"
  echo "  done"
  exit 0
fi

[ -d "$AG/app" ] || die "설치된 앱이 없습니다: $AG/app  (먼저 bash install.sh)"

say "1/6 폴더"
mkdir -p "$ROOT/slots/blue" "$ROOT/slots/green" "$ROOT/infra" "$SHARED/deploy" "$SHARED/logs"
[ -L "$ROOT/shared" ] || ln -sfn "$AG" "$ROOT/shared"

say "2/6 blue 슬롯에 코드 복사"
if [ ! -f "$ROOT/slots/blue/app/webui.py" ]; then
  rsync -a --exclude='.venv' --exclude='__pycache__' --exclude='*.bak-*' \
        "$AG/app/" "$ROOT/slots/blue/app/"
fi

say "3/6 requirements.txt · 슬롯별 venv"
if [ ! -f "$ROOT/slots/blue/app/requirements.txt" ]; then
  "$AG/app/.venv/bin/python" -m pip freeze --exclude-editable \
    > "$ROOT/slots/blue/app/requirements.txt" 2>/dev/null || \
  "$AG/app/.venv/bin/python" -m pip list --format=freeze \
    > "$ROOT/slots/blue/app/requirements.txt"
fi
UV="$(command -v uv || echo "$HOME/.local/bin/uv")"
[ -x "$UV" ] || die "uv 가 없습니다.  brew install uv"
for s in blue green; do
  if [ ! -x "$ROOT/slots/$s/.venv/bin/python" ]; then
    "$UV" venv --python 3.12 "$ROOT/slots/$s/.venv" >/dev/null 2>&1
    VIRTUAL_ENV="$ROOT/slots/$s/.venv" "$UV" pip install -q \
      -r "$ROOT/slots/blue/app/requirements.txt" 2>&1 | tail -2
  fi
done
[ -f "$ROOT/slots/green/app/webui.py" ] || \
  rsync -a --exclude='.venv' --exclude='__pycache__' --exclude='*.bak-*' \
        "$ROOT/slots/blue/app/" "$ROOT/slots/green/app/"
[ -L "$ROOT/current" ] || ln -sfn "$ROOT/slots/blue" "$ROOT/current"
say "    current → $(readlink "$ROOT/current")"

say "4/6 infra 설치 (읽기 전용)"
for f in prepare_standby.sh deploy.sh rollback.sh deployer.sh; do
  cp "$HERE/infra/$f" "$ROOT/infra/$f"
done
cp "$HERE/infra/gen_plists.py" "$ROOT/infra/gen_plists.py"
chmod 755 "$ROOT/infra"/*.sh
chmod 644 "$ROOT/infra/gen_plists.py"
chmod 555 "$ROOT/infra"/*.sh "$ROOT/infra"
say "    infra 잠금 완료"

say "5/6 plist 다시 쓰고 서비스 재시작"
MACCLE_ROOT="$ROOT" MACCLE_SHARED_DIR="$SHARED" \
  "$ROOT/slots/blue/.venv/bin/python" "$ROOT/infra/gen_plists.py" blue
for s in webui queue sched proactive telegram shotter guest guestqueue guestsched guibridge watchdog; do
  f="$LA/com.agent.$s.plist"
  [ -f "$f" ] || continue
  launchctl bootout "gui/$UID_N/com.agent.$s" >/dev/null 2>&1
  for i in $(seq 1 30); do
    launchctl list 2>/dev/null | grep -q "com.agent.$s" || break
    sleep 1
  done
  launchctl bootstrap "gui/$UID_N" "$f" >/dev/null 2>&1 && say "    $s"
done

say "6/6 배포 데몬 등록"
cat > "$LA/com.agent.deployer.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.agent.deployer</string>
  <key>ProgramArguments</key><array>
    <string>/bin/bash</string><string>$ROOT/infra/deployer.sh</string>
  </array>
  <key>WatchPaths</key><array>
    <string>$SHARED/deploy/trigger.json</string>
  </array>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
    <key>HOME</key><string>$HOME</string>
    <key>MACCLE_ROOT</key><string>$ROOT</string>
    <key>MACCLE_SHARED_DIR</key><string>$SHARED</string>
  </dict>
  <key>RunAtLoad</key><false/>
  <key>StandardOutPath</key><string>$SHARED/logs/deployer.out.log</string>
  <key>StandardErrorPath</key><string>$SHARED/logs/deployer.err.log</string>
</dict></plist>
PLIST
launchctl bootout "gui/$UID_N/com.agent.deployer" >/dev/null 2>&1
launchctl bootstrap "gui/$UID_N" "$LA/com.agent.deployer.plist" && say "    com.agent.deployer"

sleep 10
w=$(curl -s -o /dev/null -w '%{http_code}' --max-time 6 http://127.0.0.1:"${MACCLE_PORT:-8765}/")
cat <<EOF

✅ 블루-그린 설치 끝.

  활성 슬롯   $ROOT/current → $(readlink "$ROOT/current")
  대기 슬롯   $( [ "$(basename "$(readlink "$ROOT/current")")" = blue ] && echo "$ROOT/slots/green" || echo "$ROOT/slots/blue" )
  웹 콘솔     http://127.0.0.1:${MACCLE_PORT:-8765} → $w

  자기 코드 고치기
    1) bash $ROOT/infra/prepare_standby.sh
    2) 대기 슬롯의 app/ 만 수정
    3) $SHARED/deploy/trigger.json 작성 (임시파일 → mv)
    4) $SHARED/deploy/status.json 확인

  긴급 롤백
    bash $ROOT/infra/rollback.sh

  되돌리기(블루-그린 해제)
    bash scripts/setup_bluegreen.sh --undo
EOF
