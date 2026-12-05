#!/bin/bash
# 방금 요청한 배포의 결과를 '이미 끝났으면 즉시' 돌려준다.
# 절대 160초를 넘기지 않는다(최대 120초). 진행 중이면 WAITING 을 돌려주고,
# 다음 호출에서 이어 본다. 여러 번 불러도 안전하고 같은 배포를 가리킨다.
#
# 판정:
#   락 있음            → 진행 중
#   락 없음 + done     → DONE
#   락 없음 + rolled   → ROLLED_BACK
#   락 없음 + ok=false → FAILED
#   락 없음 + 트리거 남음 → 아직 데몬이 안 집었다, 잠깐 대기
set -uo pipefail
ST="$HOME/agent/deploy/status.json"
LOCK="$HOME/agent/deploy/deploy.lock"
TRIG="$HOME/agent/deploy/trigger.json"

rd() { /usr/bin/python3 -c "
import json
try:
    d=json.load(open('$ST'))
    print('|'.join([d.get('phase','?'),str(d.get('ok')),d.get('slot','')]))
except Exception: print('?|None|')
" 2>/dev/null; }

DEADLINE=$(( $(date +%s) + 120 ))
while [ "$(date +%s)" -lt "$DEADLINE" ]; do
  IFS='|' read -r P OK SLOT <<< "$(rd)"
  if [ -f "$LOCK" ]; then sleep 4; continue; fi
  if [ -f "$TRIG" ]; then sleep 2; continue; fi   # 데몬이 아직 안 집음
  case "$P" in
    done)        echo "DONE $SLOT"; exit 0;;
    rolled_back) echo "ROLLED_BACK $SLOT"; exit 0;;
    compile|build_ui|canary|test:*)
        [ "$OK" = "False" ] && { echo "FAILED $P"; exit 0; };;
  esac
  sleep 3
done
IFS='|' read -r P OK SLOT <<< "$(rd)"
echo "WAITING $P"
