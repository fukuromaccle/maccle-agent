#!/bin/bash
# 맥클을 지운다. 데이터는 남기고 서비스만 내리고 싶으면  bash uninstall.sh --keep-data
set -uo pipefail
AG="${MACCLE_HOME:-$HOME/agent}"
LA="$HOME/Library/LaunchAgents"
KEEP=0
[[ "${1:-}" == "--keep-data" ]] && KEEP=1

echo "서비스 내리기"
for p in "$LA"/com.agent.*.plist; do
  [[ -e "$p" ]] || continue
  launchctl unload "$p" 2>/dev/null && echo "  내림 $(basename "$p")"
  rm -f "$p"
done

if [[ $KEEP -eq 1 ]]; then
  echo "데이터는 그대로 둡니다: $AG"
else
  read -r -p "대화·기억·설정까지 모두 지울까요? ($AG) [y/N] " a
  if [[ "$a" == "y" || "$a" == "Y" ]]; then
    rm -rf "$AG"
    echo "지웠습니다: $AG"
  else
    echo "데이터는 남겨 두었습니다: $AG"
  fi
fi
echo "끝."
