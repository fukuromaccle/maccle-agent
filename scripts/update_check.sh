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

# 저장소가 비공개면 토큰이 있어야 GitHub API 를 읽는다.
# 토큰은 저장소 밖($SHARED/secrets/github_token, 600)에 두고, 없으면 gh 를 쓴다.
TOK="${MACCLE_GH_TOKEN:-}"
if [ -z "$TOK" ] && [ -r "$SHARED/secrets/github_token" ]; then
  TOK=$(head -1 "$SHARED/secrets/github_token" | tr -d '[:space:]')
fi
if [ -z "$TOK" ] && command -v gh >/dev/null 2>&1; then
  TOK=$(gh auth token 2>/dev/null || true)
fi
gh_get() {  # $1 = URL
  if [ -n "$TOK" ]; then
    curl -sS -m 12 -H "Authorization: Bearer $TOK" -H "Accept: application/vnd.github+json" "$1" 2>/dev/null || true
  else
    curl -sS -m 12 -H "Accept: application/vnd.github+json" "$1" 2>/dev/null || true
  fi
}
[ "${1:-}" = "--json" ] && JSON=1

cur=""
[ -f "$STAMP" ] && cur=$(head -1 "$STAMP" | tr -d '[:space:]')
# 같은 커밋인데 길이만 다른 경우(7자 vs 12자)를 같게 보이도록 7자로 맞춘다.
norm() { printf '%s' "${1:0:7}" | tr '[:upper:]' '[:lower:]'; }

latest_json=$(gh_get "https://api.github.com/repos/$REPO/commits/$BRANCH")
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
#   '설치 22:34 · 최신 22:23' 처럼 달라 보였다( 지적).
#   두 값을 같은 뜻(그 버전이 올라온 시각)으로 맞춘다.
cur_at=""
if [ -n "$cur" ]; then
  if [ "$(norm "$cur")" = "$(norm "$latest")" ]; then
    cur_at="$latest_at"
  else
    cj=$(gh_get "https://api.github.com/repos/$REPO/commits/$cur")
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

# 커밋 해시는 크기 비교가 안 된다. '다르다'만 보고 behind 로 판정하면,
# 이 맥에만 있는 커밋(아직 GitHub 에 안 올린 것)을 '뒤처졌다'고 잘못 말하고
# 최신으로 맞추라고 권해 오히려 되돌린다( 신고).
# GitHub compare 로 방향을 확인한다: ahead = 이 맥이 더 새것.
ahead=0
if [ -z "$cur" ]; then
  state="unknown"
elif [ "$(norm "$cur")" = "$(norm "$latest")" ]; then
  state="current"
else
  cmp_json=$(gh_get "https://api.github.com/repos/$REPO/compare/$latest...$cur")
  cmp_status=""
  if [ -n "$cmp_json" ]; then
    cmp_status=$(printf '%s' "$cmp_json" | /usr/bin/python3 -c '
import json,sys
try: d=json.load(sys.stdin)
except Exception: sys.exit(0)
print(d.get("status") or "")
' 2>/dev/null)
  fi
  if [ "$cmp_status" = "ahead" ] || [ "$cmp_status" = "identical" ]; then
    state="current"; ahead=1
  elif [ "$cmp_status" = "diverged" ]; then
    state="diverged"
  else
    state="behind"
  fi
fi

if [ "$JSON" = 1 ]; then
  # 화면에 보이는 해시는 양쪽 다 7자로 맞춘다. 길이가 다르면 같은 커밋도 달라 보인다.
  printf '{"ok":true,"state":"%s","ahead":%s,"installed":"%s","installed_at":"%s","latest":"%s","message":"%s","at":"%s"}\n' \
    "$state" "$ahead" "$(norm "$cur")" "$cur_at" "$(norm "$latest")" "$latest_msg" "$latest_at"
  exit 0
fi

case "$state" in
  current) [ "$ahead" = 1 ] && echo "최신입니다 (이 맥이 GitHub 보다 앞섬: $(norm "$cur"))" || echo "최신입니다 ($(norm "$latest"))";;
  behind)  echo "업데이트 있음: $(norm "$cur") → $(norm "$latest")"; echo "  $latest_msg";;
  diverged) echo "갈래가 나뉘었습니다: 이 맥 $(norm "$cur") · GitHub $(norm "$latest")";;
  *)       echo "설치된 버전을 모릅니다(설치 기록 없음). 최신은 $(norm "$latest") 입니다.";;
esac
