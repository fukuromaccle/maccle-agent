#!/usr/bin/env python3
"""0ms 규칙 기반 모델 라우터.

목표: 값싼 로컬 모델로 충분한 일은 로컬로, 조금이라도 판단이 필요한 일은 API로.
LLM 분류기는 쓰지 않는다(20토큰 판정에 15GB 모델을 깨울 이유가 없다).

판정은 '확실히 로컬이어도 되는 것'만 로컬로 보내고 나머지는 전부 API로 보낸다.
잘못 로컬로 보내면 사용자는 느리고 엉뚱한 답을 받으므로, 기본값은 API다.
"""
import re

# 로컬로 보내도 되는 비브라우저 도구 요청(단어가 있으면 로컬 후보)
LOCAL_TOOL_WORDS = (
    "날씨", "기온", "미세먼지", "우산",
    "일정", "캘린더", "스케줄", "약속 잡아",
    "기억해", "기억해줘", "잊지 마", "메모해",
    "내 예약", "예약 뭐", "예약 목록",
    "누수 점검", "내부 점검", "상태 점검",
)

# 브라우저·웹이 필요한 신호 — 하나라도 있으면 무조건 API
WEB_WORDS = (
    "http://", "https://", "www.", ".com", ".co.kr", ".net", ".org", ".io",
    "사이트", "홈페이지", "페이지", "웹", "인터넷", "검색", "찾아봐", "찾아 줘",
    "열어", "접속", "로그인", "클릭", "누를", "입력해", "다운로드", "업로드",
    "주문", "결제", "구매", "장바구니", "배송", "예약해", "예매", "취소해",
    "캡차", "보안문자", "인증", "공인인증", "본인인증",
    "네이버", "구글", "쿠팡", "유튜브", "인스타", "당근", "카카오",
    "정부24", "홈택스", "고용24", "건보", "민원",
    "크롬", "브라우저", "화면", "스크린샷",
)

# 짧은 답장·단순 대화 신호
_SIMPLE = re.compile(r"^(네|예|아니|아니요|응|웅|고마워|고맙습니다|땡큐|오케이|ok|"
                     r"좋아|좋아요|알겠어|알겠습니다|그래|맞아|맞아요|ㅇㅋ|굿)[.!~]*$",
                     re.I)

SHORT_LIMIT = 30

# 짧은 산수 — 26B 로컬이 "1+5는?" 에 "60" 이라 답한 전례가 있어 중간 티어로 보낸다.
_ARITH = re.compile(r"^\s*[-+*/()\d\s.]+\s*(는|은|이|가)?\s*\??\s*(얼마|뭐야|뭔가요)?\s*\??\s*$")


def _has_any(text, words):
    return any(w in text for w in words)


# 중간 티어(flash-lite) 신호 — 인증·결제·폼 작성이 없는 단순 정보 작업.
# 2026-12-08: 로컬 → 중간 → 메인 3단. 26B 는 "1+5는?" 에 "60" 이라 답한 전례가 있어
# 계산·검색은 로컬로 보내지 않는다.
LITE_WORDS = (
    "번역", "요약", "정리해", "알려줘", "알려 줘", "뭐야", "무엇", "언제", "얼마",
    "계산", "더해", "빼", "곱", "제목",
)
# 반드시 메인으로 — 인증·결제·신청·문서 생성
MAIN_WORDS = (
    "로그인", "인증", "공동인증", "간편인증", "본인인증", "결제", "구매", "주문",
    "신청", "제출", "예약해", "예매", "전자소송", "실손", "민원", "홈택스",
    "정부24", "고용24", "건보", "카드", "송금", "이체",
    "만들어", "작성해", "문서", "보고서", "발표", "미니앱",
)


def decide(goal, has_files=False, engine=None):
    """(mode, reason) 를 돌려준다. mode 는 'local' | 'lite' | 'api'.

    engine 은 engine.json 내용(dict). mode 가 'api'/'local' 로 고정돼 있으면
    라우팅하지 않고 그 값을 따른다.
    """
    eng = engine or {}
    fixed = (eng.get("mode") or "").lower()
    if fixed in ("api", "local"):
        return fixed, "설정에서 고정: " + fixed

    g = (goal or "").strip()
    # 붙은 문서·사진이 있으면 읽고 판단해야 한다 → API
    if has_files:
        return "api", "첨부 파일이 있음"
    if not g:
        return "api", "빈 목표"
    # 지난 대화까지 붙은 목표는 앞부분(이번에 시킨 말)만 본다
    head = g.split("[앞선 대화]")[0].strip()

    if _has_any(head, MAIN_WORDS):
        return "api", "인증·결제·신청·문서 생성"
    if _has_any(head, WEB_WORDS):
        # 단순 조회·읽기·번역·요약이면 중간 티어로 내린다.
        if _has_any(head, LITE_WORDS):
            return "lite", "단순 웹 조회·요약"
        return "api", "웹·브라우저가 필요"
    if "예약" in head and "내 예약" not in head:
        return "api", "예약은 판단이 필요"
    if _SIMPLE.match(head):
        return "local", "짧은 답장"
    if _has_any(head, LOCAL_TOOL_WORDS):
        return "local", "비브라우저 로컬 도구"
    # 짧은 산수·번역·요약은 중간 티어(로컬은 계산을 틀린 전례가 있다)
    if _ARITH.match(head) and any(ch.isdigit() for ch in head):
        return "lite", "짧은 계산"
    if _has_any(head, LITE_WORDS) and len(head) <= 80:
        return "lite", "짧은 질의·계산"
    # '30자 이하면 로컬' 규칙은 없앴다.
    # 2026-12-07 실측: "1+5는?" 이 로컬로 가서 26B 가 "60" 이라고 답했다.
    # 짧다고 쉬운 질문이 아니므로, 확실한 신호(짧은 답장·비브라우저 도구)만 로컬.
    return "api", "그 밖(판단 필요)"


if __name__ == "__main__":
    import json
    import sys
    for s in (sys.argv[1:] or ["아니", "오늘 날씨", "네이버에서 서울 날씨 알려줘",
                               "1+5는?", "지마켓에서 이거 주문해줘",
                               "내 예약 뭐 있어?", "안녕 반가워 오늘 하루 어땠어? 하고 싶은 말"]):
        m, r = decide(s)
        print(json.dumps({"goal": s, "mode": m, "reason": r}, ensure_ascii=False))
