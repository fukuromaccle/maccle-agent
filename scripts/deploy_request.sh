#!/bin/bash
# 배포를 요청한다. 즉시 돌아온다(배포는 launchd deployer 가 따로 돌린다).
# 쓰는 법: bash ~/maccle/shared/bin/deploy_request.sh "<한 줄 요약>"
# 출력: REQUESTED <slot> <at>
set -uo pipefail
ROOT="$HOME/maccle"
SUM="${1:-코드 수정}"
CUR=$(basename "$(readlink "$ROOT/current")")
if [ "$CUR" = "blue" ]; then SB=green; else SB=blue; fi
AT=$(date '+%Y-%m-%d %H:%M:%S')
JSON=$(printf '{"at":"%s","slot":"%s","summary":"%s","by":"맥클"}' "$AT" "$SB" "$SUM")
printf '%s' "$JSON" > "$HOME/agent/deploy/trigger.json.tmp" && \
  mv "$HOME/agent/deploy/trigger.json.tmp" "$HOME/agent/deploy/trigger.json"
echo "REQUESTED $SB $AT"
