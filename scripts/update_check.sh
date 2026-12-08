#!/bin/bash
# update_check.sh — 이 맥의 맥클이 GitHub 최신본보다 뒤처졌는지 본다.
#
#   bash ~/maccle/scripts/update_check.sh          사람이 읽는 요약
#   bash ~/maccle/scripts/update_check.sh --json   기계용
#
# 원칙: 아무것도 바꾸지 않는다. 읽기만 한다.
#   · 지금 도는 코드의 커밋은 $HOME/agent/state/installed_commit 에 적혀 있다.
#     (install.sh·update.sh 가 설치할 때 적는다. 없으면 '모른다'고 답한다.)
#   · 최신 커밋은 GitHub API 로 확인한다(토큰 없이 공개 저장소).
set -uo pipefail
REPO="${MACCLE_REPO:-fukuromaccle/maccle-agent}"
BRANCH="${MACCLE_BRANCH:-main}"
SHARED="${MACCLE_SHARED_DIR:-$HOME/agent}"
STAMP="$SHARED/state/installed_commit"
JSON=0
[ "${1:-}" = "--json" ] && JSON=1

cur=""
[ -f "$STAMP" ] && cur=$(head -1 "$STAMP" | tr -d '[:space:]')

latest_json=$(curl -sS -m 12 "https://api.github.com/repos/$REPO/commits/$BRANCH" 2>/dev/null || true)
latest=""; latest_msg=""; latest_at=""
if [ -n "$latest_json" ]; then
  eval "$(printf '%s' "$latest_json" | /usr/bin/python3 -c '
import json,sys,shlex
try: d=json.load(sys.stdin)
except Exception: sys.exit(0)
c=(d.get("commit") or {})
print("latest="+shlex.quote(d.get("sha","")[:12]))
print("latest_msg="+shlex.quote((c.get("message") or "").split("\n")[0][:80]))
print("latest_at="+shlex.quote(((c.get("committer") or {}).get("date") or "")))
' 2>/dev/null)"
fi

if [ -z "$latest" ]; then
  if [ "$JSON" = 1 ]; then
    printf '{"ok":false,"reason":"github_unreachable","installed":"%s"}\n' "$cur"
  else
    echo "GitHub 확인 실패 — 인터넷이나 주소를 확인해 주세요."
  fi
  exit 1
fi

# 설치된 커밋이 언제 올라온 것인지도 GitHub 에서 본다.
#   예전엔 설치 시각(version.json 의 at)을 보여 줘서, 같은 커밋인데
#   '설치 22:34 · 최신 22:23' 처럼 달라 보였다(2026-12-08 지적).
#   두 값을 같은 뜻(그 버전이 올라온 시각)으로 맞춘다.
cur_at=""
if [ -n "$cur" ]; then
  if [ "$cur" = "$latest" ]; then
    cur_at="$latest_at"
  else
    cj=$(curl -sS -m 12 "https://api.github.com/repos/$REPO/commits/$cur" 2>/dev/null || true)
    if [ -n "$cj" ]; then
      cur_at=$(printf '%s' "$cj" | /usr/bin/python3 -c '
import json,sys
try: d=json.load(sys.stdin)
except Exception: sys.exit(0)
print(((d.get("commit") or {}).get("committer") or {}).get("date") or "")
' 2>/dev/null)
    fi
  fi
fi

if [ -z "$cur" ]; then
  state="unknown"
elif [ "$cur" = "$latest" ]; then
  state="current"
else
  state="behind"
fi

if [ "$JSON" = 1 ]; then
  printf '{"ok":true,"state":"%s","installed":"%s","installed_at":"%s","latest":"%s","message":"%s","at":"%s"}\n' \
    "$state" "$cur" "$cur_at" "$latest" "$latest_msg" "$latest_at"
  exit 0
fi

case "$state" in
  current) echo "최신입니다 ($latest)";;
  behind)  echo "업데이트 있음: $cur → $latest"; echo "  $latest_msg";;
  *)       echo "설치된 버전을 모릅니다(설치 기록 없음). 최신은 $latest 입니다.";;
esac
