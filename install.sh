#!/bin/bash
# 맥클 설치 스크립트 (macOS)
#
#   bash install.sh
#
# 하는 일
#   1) 필요한 것 확인 (Python 3.11+, Node, Google Chrome)
#   2) ~/agent 폴더와 파이썬 가상환경 만들기
#   3) Gemini API 키를 물어 안전한 파일에 저장
#   4) launchd 서비스 등록 (크롬 CDP, 웹 콘솔, 작업 큐, 예약, 감시, 화면)
#   5) 웹 콘솔 열기
#
# 설치 위치를 바꾸려면 MACCLE_HOME 을 지정한다.  예) MACCLE_HOME=$HOME/maccle bash install.sh
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
AG="${MACCLE_HOME:-$HOME/agent}"
PORT="${MACCLE_PORT:-8765}"
CDP_PORT="${MACCLE_CDP_PORT:-9333}"
GUI_PORT="${MACCLE_GUI_PORT:-8770}"
LA="$HOME/Library/LaunchAgents"
PY="$AG/app/.venv/bin/python"

say() { printf "\033[1;36m▸\033[0m %s\n" "$*"; }
die() { printf "\033[1;31m✗\033[0m %s\n" "$*"; exit 1; }

[[ "$(uname)" == "Darwin" ]] || die "지금은 macOS 만 지원합니다."

say "1/6 필요한 것 확인"
command -v python3 >/dev/null || die "python3 가 없습니다.  brew install python@3.12"
command -v node    >/dev/null || die "node 가 없습니다.  brew install node"
[[ -d "/Applications/Google Chrome.app" ]] || die "Google Chrome 이 없습니다.  https://www.google.com/chrome/"
PYVER=$(python3 -c 'import sys;print("%d.%d"%sys.version_info[:2])')
say "    python $PYVER · node $(node -v) · Chrome 확인됨"

say "2/6 폴더와 가상환경"
mkdir -p "$AG"/{app,secrets,state,queue,done,out,library,waiting,handoff,logs,shots,inbox,miniapps,schedules,chat,memory,skills}
chmod 700 "$AG/secrets"
if [[ ! -x "$PY" ]]; then
  python3 -m venv "$AG/app/.venv" || die "가상환경을 만들지 못했습니다"
fi
"$PY" -m pip install --quiet --upgrade pip
"$PY" -m pip install --quiet -r "$HERE/app/requirements.txt" || die "파이썬 패키지 설치 실패"
say "    패키지 설치 완료"

say "3/6 Gemini API 키"
KEYFILE="$AG/secrets/gemini.key"
if [[ -s "$KEYFILE" ]]; then
  say "    이미 키가 있습니다. 그대로 씁니다."
else
  echo "    https://aistudio.google.com/apikey 에서 키를 만들어 붙여 넣으세요."
  printf "    API 키: "
  read -r KEY
  [[ -n "${KEY:-}" ]] || die "키가 비어 있습니다"
  printf "%s" "$KEY" > "$KEYFILE"
  chmod 600 "$KEYFILE"
  say "    저장했습니다 ($KEYFILE)"
fi

say "4/6 서비스 등록"
mkdir -p "$LA"

plist() {  # label, 실행파일, 인자들...
  local label="$1"; shift
  local out="$AG/logs/${label#com.agent.}.out.log"
  local err="$AG/logs/${label#com.agent.}.err.log"
  local args=""
  for a in "$@"; do args="$args<string>$a</string>"; done
  cat > "$LA/$label.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$label</string>
  <key>ProgramArguments</key><array>$args</array>
  <key>WorkingDirectory</key><string>$AG/app</string>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
    <key>HOME</key><string>$HOME</string>
    <key>MACCLE_HOME</key><string>$AG</string>
    <key>MACCLE_PORT</key><string>$PORT</string>
    <key>MACCLE_CDP</key><string>http://127.0.0.1:$CDP_PORT</string>
    <key>MACCLE_GUI_PORT</key><string>$GUI_PORT</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$out</string>
  <key>StandardErrorPath</key><string>$err</string>
</dict></plist>
EOF
  launchctl unload "$LA/$label.plist" 2>/dev/null
  launchctl load "$LA/$label.plist" && say "    $label"
}

# 크롬: 에이전트 전용 프로필로 CDP 를 연다
cat > "$LA/com.agent.chrome.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.agent.chrome</string>
  <key>ProgramArguments</key><array>
    <string>/Applications/Google Chrome.app/Contents/MacOS/Google Chrome</string>
    <string>--remote-debugging-port=$CDP_PORT</string>
    <string>--remote-debugging-address=127.0.0.1</string>
    <string>--user-data-dir=$HOME/.maccle-chrome</string>
    <string>--no-first-run</string>
    <string>--no-default-browser-check</string>
    <string>--disable-features=ChromeWhatsNewUI</string>
    <string>about:blank</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$AG/logs/chrome.out.log</string>
  <key>StandardErrorPath</key><string>$AG/logs/chrome.err.log</string>
</dict></plist>
EOF
launchctl unload "$LA/com.agent.chrome.plist" 2>/dev/null
launchctl load "$LA/com.agent.chrome.plist" && say "    com.agent.chrome"

# 잠자기 방지
cat > "$LA/com.agent.awake.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.agent.awake</string>
  <key>ProgramArguments</key><array><string>/usr/bin/caffeinate</string><string>-dimsu</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
</dict></plist>
EOF
launchctl unload "$LA/com.agent.awake.plist" 2>/dev/null
launchctl load "$LA/com.agent.awake.plist" && say "    com.agent.awake"

plist com.agent.webui  "$PY" -m uvicorn webui:app --host 0.0.0.0 --port "$PORT"
plist com.agent.queue  "$PY" runqueue.py
plist com.agent.sched  "$PY" scheduler.py
plist com.agent.proactive "$PY" proactive.py
plist com.agent.shotter "$PY" shotter.py
plist com.agent.guibridge "$PY" guibridge.py
plist com.agent.watchdog /bin/bash "$AG/app/watchdog.sh"

# 게스트 체험 모드 (선택) — 데이터·크롬·키체인이 메인과 완전히 갈라진 자리에서 돈다.
GUEST_HOME="${MACCLE_GUEST_HOME:-$AG-guest}"
GUEST_CDP_PORT="${MACCLE_GUEST_CDP_PORT:-9334}"
GUEST_PORT="${MACCLE_GUEST_PORT:-8766}"

plist_env() {  # label, 실행파일, AGENT_HOME, CDP포트, 포트, 키접두어, 인자들...
  local label="$1" home="$2" cdp="$3" port="$4" keypfx="$5"; shift 5
  local out="$AG/logs/${label#com.agent.}.out.log"
  local err="$AG/logs/${label#com.agent.}.err.log"
  local args=""
  for a in "$@"; do args="$args<string>$a</string>"; done
  cat > "$LA/$label.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$label</string>
  <key>ProgramArguments</key><array>$args</array>
  <key>WorkingDirectory</key><string>$AG/app</string>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
    <key>HOME</key><string>$HOME</string>
    <key>AGENT_HOME</key><string>$home</string>
    <key>MACCLE_HOME</key><string>$home</string>
    <key>MACCLE_PORT</key><string>$port</string>
    <key>MACCLE_CDP</key><string>http://127.0.0.1:$cdp</string>
    <key>AGENT_KEY_PREFIX</key><string>$keypfx</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$out</string>
  <key>StandardErrorPath</key><string>$err</string>
</dict></plist>
EOF
  launchctl unload "$LA/$label.plist" 2>/dev/null
  launchctl load "$LA/$label.plist" && say "    $label"
}

mkdir -p "$GUEST_HOME"/{chat,memory,schedules,queue,done,out,waiting,state,logs,handoff}

cat > "$LA/com.agent.chrome-guest.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.agent.chrome-guest</string>
  <key>ProgramArguments</key><array>
    <string>/Applications/Google Chrome.app/Contents/MacOS/Google Chrome</string>
    <string>--remote-debugging-port=$GUEST_CDP_PORT</string>
    <string>--remote-debugging-address=127.0.0.1</string>
    <string>--user-data-dir=$HOME/.maccle-chrome-guest</string>
    <string>--no-first-run</string>
    <string>--no-default-browser-check</string>
    <string>about:blank</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$AG/logs/chrome-guest.out.log</string>
  <key>StandardErrorPath</key><string>$AG/logs/chrome-guest.err.log</string>
</dict></plist>
EOF
launchctl unload "$LA/com.agent.chrome-guest.plist" 2>/dev/null
launchctl load "$LA/com.agent.chrome-guest.plist" && say "    com.agent.chrome-guest"

plist_env com.agent.guest     "$GUEST_HOME" "$GUEST_CDP_PORT" "$GUEST_PORT" "maccle-guest:" \
  "$PY" guest_server.py
plist_env com.agent.guestqueue "$GUEST_HOME" "$GUEST_CDP_PORT" "$GUEST_PORT" "maccle-guest:" \
  "$PY" runqueue.py
plist_env com.agent.guestsched "$GUEST_HOME" "$GUEST_CDP_PORT" "$GUEST_PORT" "maccle-guest:" \
  "$PY" guest_sched.py

say "5/6 처음 화면 만들기"
cd "$AG/app" && "$PY" build_ui.py >/dev/null 2>&1 || say "    (build_ui 생략)"

say "6/6 확인"
# 설치한 커밋을 적어 둔다 — 설정 탭 「맥클 업데이트」가 이 값과 GitHub 최신을 비교한다.
mkdir -p "$AG/state"
if [ -d "$HERE/.git" ]; then
  git -C "$HERE" rev-parse --short=12 HEAD 2>/dev/null | tr -d '\n' > "$AG/state/installed_commit" || true
fi
[ -s "$AG/state/installed_commit" ] && say "    설치 커밋 $(cat "$AG/state/installed_commit")"
sleep 6
curl -s -o /dev/null -w "    웹 콘솔 http://127.0.0.1:$PORT → %{http_code}\n" --max-time 8 "http://127.0.0.1:$PORT/" || true
curl -s --max-time 5 "http://127.0.0.1:$CDP_PORT/json/version" >/dev/null 2>&1 \
  && say "    크롬 CDP 연결됨" || say "    ⚠ 크롬 CDP 가 아직 응답하지 않습니다(잠시 뒤 다시 확인)"

cat <<EOF

✅ 설치 끝.  브라우저에서 http://127.0.0.1:$PORT 를 엽니다.

다음에 할 일
  · 화면 오른쪽 위 「설정」에서 앱 이름을 바꿀 수 있습니다.
  · 맥 앱(메모·캘린더·파인더)을 다루려면
    시스템 설정 → 개인정보 보호 및 보안 → 손쉬운 사용 / 화면 기록 에서
    실행에 쓰는 파이썬을 허용해 주세요.  (GUI 브리지가 이 권한을 물려받습니다)
  · 텔레그램으로도 쓰려면 @BotFather 에서 봇을 만들고
    토큰을 $AG/secrets/telegram.key 에 한 줄로 저장한 뒤
    launchctl kickstart -k gui/\$(id -u)/com.agent.telegram
    (텔레그램 서비스는 install.sh 가 등록하지 않습니다. README 참고)

지우기: bash uninstall.sh
EOF

cat <<'NOTE'

(선택) 자기 코드를 안전하게 고치는 블루-그린 배포를 켜려면:
  bash scripts/setup_bluegreen.sh
  → 코드는 ~/maccle/slots/{blue,green}, 데이터는 ~/agent 그대로.
    검증을 통과한 코드만 운영에 들어가고, 실패하면 자동으로 되돌립니다.
NOTE
