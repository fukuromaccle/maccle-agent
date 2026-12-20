#!/usr/bin/env bash
# 공개 저장소에 개인정보·키·계정 흔적이 섞였는지 검사한다.
#
#   bash scripts/privacy_check.sh            현재 파일만 검사
#   bash scripts/privacy_check.sh --history  git 기록 전체(모든 blob)까지 검사
#
# pre-push 훅(.githooks/pre-push)이 push 직전에 --history 로 부른다.
# 걸리는 것이 있으면 종료 코드 1 로 끝나 push 를 막는다.

set -uo pipefail
cd "$(dirname "$0")/.." || exit 2

MODE="${1:-tree}"
FAIL=0
say() { printf '%s\n' "$*"; }

# 1) 값이 그대로 있으면 안 되는 패턴 (키·토큰·개인 식별자)
PATTERNS=(
  'AIza[0-9A-Za-z_-]{30,}'            # Google API 키
  'sk-[A-Za-z0-9]{24,}'               # OpenAI 류 비밀 키
  'gh[pousr]_[A-Za-z0-9]{20,}'        # GitHub 토큰
  'github_pat_[A-Za-z0-9_]{20,}'
  'xox[baprs]-[A-Za-z0-9-]{10,}'      # Slack 토큰
  'AKIA[0-9A-Z]{16}'                  # AWS 액세스 키
  '-----BEGIN [A-Z ]*PRIVATE KEY-----'
  '[0-9]{6,}:[A-Za-z0-9_-]{30,}'      # 텔레그램 봇 토큰
  '01[016789][-. ]?[0-9]{3,4}[-. ]?[0-9]{4}'   # 휴대폰 번호
  '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.(com|net|co\.kr|kr|org)'  # 이메일
  '/(Users|home)/[A-Za-z0-9._-]+'     # 개인 홈 경로(맥·리눅스 공통)
  '100\.(6[4-9]|[7-9][0-9]|1[0-2][0-9])\.'   # 테일스케일 대역
  '(^|[^0-9])(19|20)[0-9]{2}(0[1-9]|1[0-2])(0[1-9]|[12][0-9]|3[01])([^0-9]|$)'  # 생년월일 8자리
  '[0-9]{4}(가소|가합|가단|카합|카단|구합|구단)[0-9]{2,6}'        # 사건번호
)

# 2) 이 저장소에서 실제로 쓰던 개인 흔적.
#    여기에 실제 이름·계정을 적으면 이 파일 자체가 개인정보가 된다.
#    그래서 값은 저장소 밖 환경변수로 받고, 없으면 아무것도 검사하지 않는다.
#      export MACCLE_PRIVATE_WORDS='계정명 이름 호스트명'
LOCAL_WORDS=()
if [ -n "${MACCLE_PRIVATE_WORDS:-}" ]; then
  read -r -a LOCAL_WORDS <<< "$MACCLE_PRIVATE_WORDS"
elif [ -r "${HOME}/.config/maccle/privacy_words" ]; then
  # 저장소 밖 파일에 개인 단어를 둔다(공개되지 않음). 한 줄에 하나 또는 공백 구분.
  read -r -a LOCAL_WORDS < <(tr '\n' ' ' < "${HOME}/.config/maccle/privacy_words")
fi

# 설명용으로 일부러 쓰는 예시값 — 걸러도 되는 것들
EXAMPLES='abc@naver.com|example@example.com|01012345678|010-1234-5678|user@example.com|someone@example.com|19900101|20200101|2026가소000000'

scan_text() {  # $1 = 라벨, stdin = 내용
  local label="$1" hits=0 p
  local body; body=$(cat)
  # 예시값은 지운 뒤 검사한다
  body=$(printf '%s' "$body" | sed -E "s/(${EXAMPLES})//g")
  for p in "${PATTERNS[@]}" "${LOCAL_WORDS[@]}"; do
    local m; m=$(printf '%s' "$body" | grep -aoE -- "$p" 2>/dev/null | sort -u | head -3)
    if [ -n "$m" ]; then
      say "  ⚠ $label — /$p/"
      printf '%s\n' "$m" | sed 's/^/      /'
      hits=1
    fi
  done
  return $hits
}

scan_text_warn() {  # 히트만 돌려주고 실패로 치지 않는다
  local body; body=$(cat)
  body=$(printf '%s' "$body" | sed -E "s/(${EXAMPLES})//g")
  local p out=""
  for p in "${LOCAL_WORDS[@]}"; do
    local m; m=$(printf '%s' "$body" | grep -aoE -- "$p" 2>/dev/null | sort -u | head -2)
    [ -n "$m" ] && out="$out$(printf '%s' "$m" | tr '\n' ' ')\n"
  done
  printf '%s' "$out"
}

say "== 공개 저장소 개인정보 검사 ($MODE)"
if [ ${#LOCAL_WORDS[@]} -eq 0 ]; then
  say "  참고: 실명·계정·호스트명 검사는 건너뜁니다 (MACCLE_PRIVATE_WORDS 없음)."
else
  say "  개인 단어 ${#LOCAL_WORDS[@]}개로 실명·계정도 함께 검사합니다."
fi

if [ "$MODE" = "--history" ]; then
  TMP=$(mktemp)
  : > "$TMP"
  while read -r o; do
    [ "$(git cat-file -t "$o" 2>/dev/null)" = blob ] || continue
    git cat-file -p "$o" >> "$TMP" 2>/dev/null
    printf '\n===BLOB %s===\n' "$o" >> "$TMP"
  done < <(git rev-list --objects --all | awk '{print $1}' | sort -u)
  # 옛 기록은 경고만 한다(이력 재작성은 사용자 결정 사항). MACCLE_STRICT_HISTORY=1 이면 실패 처리.
  HIST_OUT=$(scan_text "git 기록(키·토큰·개인 식별자)" < "$TMP" 2>/dev/null; echo "rc=$?")
  printf '%s\n' "$HIST_OUT" | grep -v '^rc=' | grep -v '^$'
  hist_rc=$(printf '%s\n' "$HIST_OUT" | sed -n 's/^rc=//p' | tail -1)
  if [ "${hist_rc:-0}" = "1" ]; then
    say "  → 옛 기록에 남은 값입니다. 지우려면 이력 재작성(force-push)+GitHub Support 캐시 삭제가 필요합니다."
    [ "${MACCLE_STRICT_HISTORY:-0}" = "1" ] && FAIL=1
  fi
  rm -f "$TMP"
else
  while IFS= read -r f; do
    [ -f "$f" ] || continue
    case "$f" in *.png|*.jpg|*.jpeg|*.gif|*.ico|*.woff*|*.pdf) continue;; esac
    scan_text "$f" < "$f" || FAIL=1
  done < <(git ls-files)
fi

# 3) 올리면 안 되는 파일이 추적되고 있는지
say "== 추적하면 안 되는 파일"
BAD=$(git ls-files | grep -E '(^|/)(secrets?|\.env|state|chat|memory|logs?|queue|done|handoff|shots|waiting)/|\.(key|pem|p12|pfx)$|(^|/)\.DS_Store$' || true)
if [ -n "$BAD" ]; then
  say "  ⚠ 이런 파일이 추적되고 있습니다:"; printf '%s\n' "$BAD" | sed 's/^/      /'; FAIL=1
else
  say "  없음"
fi

if [ $FAIL -eq 0 ]; then
  say "✅ 걸리는 것 없음"
else
  say "❌ 위 항목을 지우거나 가린 뒤 다시 올리세요."
fi
exit $FAIL
