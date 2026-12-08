#!/usr/bin/env python3
"""0ms 규칙 기반 모델 라우터 — 의도 신호(Signal) 조합 방식.

2026-12-09 개편: 단순 낱말 순서 매칭에서 '7가지 신호 추출 → 조합 규칙'으로 바꿨다.
LLM 분류기는 여전히 쓰지 않는다(20토큰 판정에 15GB 모델을 깨울 이유가 없다).

핵심 원칙
  · 확실히 가벼운 일만 싼 계층으로 보낸다. 애매하면 위(비싼 쪽)로 올린다.
  · 잘못 싼 계층으로 보내면 사용자는 느리거나 지어낸 답을 받는다.
  · 신호를 먼저 뽑고, 그 조합으로 계층을 정한다. 순서 의존을 없앤다.
"""
import re

# ────────────────────────────────────────────────────────────
# 신호 사전
# ────────────────────────────────────────────────────────────

# 외부 최신 정보가 필요한 '강한' 신호 — 이게 있으면 로컬로 보내면 안 된다.
STRONG_FRESH = (
    "뉴스", "속보", "최신", "요즘", "현재", "실시간", "시세", "환율", "주가",
    "검색", "찾아봐", "찾아 줘", "찾아줘", "알아봐", "알아 봐",
    "열어", "사이트", "홈페이지", "페이지", "웹", "인터넷", "링크", "유튜브",
    "네이버", "구글", "쿠팡", "인스타", "당근", "카카오", "크롬", "브라우저",
    "다운로드", "업로드",
)
# '조회·확인' 정도의 약한 신호. 로컬 개인 도구보다 우선하지 않는다.
WEAK_FRESH = ("조회", "확인해", "확인해줘", "몇 시", "언제", "얼마", "무엇", "뭐야")

# 상태를 바꾸거나 사람 계정·돈이 걸린 실행.
ACTION_WORDS = (
    "로그인", "인증", "공동인증", "간편인증", "본인인증", "결제", "구매", "주문",
    "신청", "제출", "예약 걸", "예약해", "예매", "취소해", "해지", "보내줘",
    "보내 줘", "전송", "등록해", "수정해", "삭제해", "올려줘", "올려 줘",
    "그림 그려", "앱 만들어", "미니앱", "셀프 업데이트", "업데이트해",
    "전자소송", "실손", "민원", "홈택스", "정부24", "고용24", "건보",
    "송금", "이체", "장바구니", "배송",
)

# 과거 대화·저장된 기억을 뒤져야 하는 일.
MEMORY_WORDS = (
    "지난", "어제", "아까", "이전", "대화", "기록", "기억", "메모",
    "예약 목록", "내 예약", "목표", "저번", "전에 말한", "앞서",
)

# 고난도 추론·작성·분석.
DEEP_WORDS = (
    "보고서", "기획안", "심층", "심층분석", "분석", "비교 분석", "비교분석",
    "비교표", "비교 보고서", "설계", "아키텍처", "코드 짜", "코드 작성",
    "리팩터링", "디버깅", "알고리즘", "법률", "법적", "세무", "부가세",
    "세금 계산", "절세", "계약서", "약관 검토", "소송", "전략", "제안서",
    "백서", "문서 만들어",
)

# 로컬 개인 도구로 끝나는 일(브라우저 불필요).
LOCAL_TOOL_WORDS = (
    "날씨", "기온", "미세먼지", "우산", "캘린더", "일정", "스케줄",
    "기억해", "기억해줘", "잊지 마", "메모해", "누수 점검", "내부 점검",
    "상태 점검", "약속 잡아",
)

# 단순 읽기·조회성 — 웹이 필요해도 lite 로 충분한 낱말.
READ_ONLY = (
    "요약", "번역", "제목", "뉴스", "속보", "환율", "시세", "주가",
    "검색", "알려줘", "알려 줘", "뭐야", "무엇", "읽어", "보여줘",
)

# 짧은 맞장구.
_SIMPLE = re.compile(
    r"^(네|예|아니|아니요|응|웅|고마워|고맙습니다|땡큐|오케이|ok|"
    r"좋아|좋아요|알겠어|알겠습니다|그래|맞아|맞아요|ㅇㅋ|굿|수고했어|수고|잘했어|"
    r"됐어|됐어요|괜찮아|괜찮아요|아냐|아니에요)"
    r"[.!~]*$", re.I)

# 짧은 인사·마무리. 도구도 기억도 필요 없다.
#   2026-12-09: "아냐 와이프가 직접 찾아보겠데. 땡큐" 가 신호 0개라
#   fallback 으로 비싼 main 에 배정됐다. 4초면 끝나는 잡담이었다.
_CLOSER = re.compile(r"(땡큐|고마워|고맙|수고했|수고하|잘했|굿잡|ㄱㅅ)")

# 순수 산수. 기호뿐 아니라 한국어 셈말도 받는다.
#   2026-12-09 신고: "7 곱하기 8은?" 이 산수로 안 잡혀 main(3.8-flash)으로 갔다.
_KW_ARITH = re.compile(
    r"(곱하기|나누기|더하기|빼기|곱한|나눈|더한|뺀|제곱|퍼센트|프로)"
    r"|(\d+\s*(곱하기|나누기|더하기|빼기)\s*\d+)")
_ARITH = re.compile(r"^\s*[-+*/()\d\s.]+?\s*(는|은|이|가)?\s*\??\s*"
                    r"(얼마|뭐야|뭔가요|계산해줘)?\s*\??\s*$")

# 후속 지시(직전 맥락을 잇는 짧은 말).
_FOLLOWUP = re.compile(
    r"^(이거|그거|저거|이걸|그걸|방금|아까|위에|그 내용|그거를|"
    r"더 |좀 더|다시 |표로|목록으로|짧게|길게|자세히|풀어서|"
    r"반말로|존댓말로|영어로|한국어로|두 번째|세 번째|첫 번째)")


def _has(text, words):
    return any(w in text for w in words)


def signals(text, has_files=False, resume=False):
    """문장에서 의도 신호를 뽑는다. 0ms."""
    t = (text or "").strip()
    head = t.split("[앞선 대화]")[0].strip()
    low = head.lower()

    has_url = bool(re.search(r"https?://|www\.|\.(com|co\.kr|go\.kr|net|org|io)\b", low))
    strong_fresh = _has(head, STRONG_FRESH)
    weak_fresh = _has(head, WEAK_FRESH)
    return {
        "has_file": bool(has_files),
        "resume": bool(resume),
        "has_url": has_url,
        "need_fresh": strong_fresh or weak_fresh,
        "fresh_strong": strong_fresh,
        "need_action": _has(head, ACTION_WORDS),
        "need_memory": _has(head, MEMORY_WORDS),
        "need_deep": _has(head, DEEP_WORDS),
        "local_tool": _has(head, LOCAL_TOOL_WORDS) or bool(_SIMPLE.match(head)),
        "read_only": _has(head, READ_ONLY),
        "arith": ((bool(_ARITH.match(head)) and any(c.isdigit() for c in head))
                  or (bool(_KW_ARITH.search(head)) and any(c.isdigit() for c in head))),
        "followup": bool(_FOLLOWUP.match(head)) and len(head) <= 40,
        "closer": bool(_CLOSER.search(head)) and len(head) <= 40,
        "simple": bool(_SIMPLE.match(head)),
        "len": len(head),
    }


def decide(goal, has_files=False, engine=None, resume=False,
           prev_tier=None, prev_age=None):
    """(tier, reason) 를 돌려준다.

    tier 는 5계층: 'local' | 'nano' | 'lite' | 'main' | 'pro'.
    reason 은 '무엇으로 판정했는지'를 남기는 짧은 표식이다(로그·추적용).

    prev_tier/prev_age 는 직전 어시스턴트 턴의 계층과 경과 초.
    짧은 후속 발화는 그 계층을 물려받는다(맥락 상속).
    """
    eng = engine or {}
    fixed = (eng.get("mode") or "").lower()
    if fixed in ("api", "local"):
        return fixed, "고정:" + fixed

    s = signals(goal, has_files=has_files, resume=resume)

    # ① 첨부·재개 → main. 읽고 판단해야 한다.
    if s["has_file"]:
        return "main", "file->main"
    if s["resume"]:
        return "main", "resume->main"

    # ② 실제 실행 → main. 돈·계정이 걸린 일은 위험한 모델로 보내지 않는다.
    if s["need_action"]:
        return "main", "action->main"

    # ③ 고난도 작성·분석 → pro. 실행이 섞이지 않았을 때만.
    if s["need_deep"]:
        return "pro", "deep->pro"

    # ④ 기억·대화 조회 → main. 절대 nano 로 떨어지면 안 된다.
    if s["need_memory"]:
        return "main", "memory->main"

    # ④-b 순수 산수 → nano. '얼마'가 약한 웹 신호라 웹 판정에 먼저 걸리면
    #   "12 빼기 4는 얼마야?" 가 main 으로 새어 비싼 모델을 쓴다(2026-12-09).
    #   셈말과 숫자가 함께 있으면 웹보다 산수를 먼저 본다.
    if s["arith"] and not s["has_url"] and not s["fresh_strong"]:
        return "nano", "pure_text"

    # ⑤ 웹 신호.
    if s["has_url"] or s["need_fresh"]:
        # 로컬 개인 도구가 '강한' 웹 신호 없이 함께 있으면 로컬이 맞다.
        #   예: "내일 일정 언제야?" → '언제'(약) 뿐이므로 local.
        if s["local_tool"] and not s["fresh_strong"] and not s["has_url"]:
            return "local", "local_tool"
        # 단순 읽기·조회면 lite(읽기 전용 웹 도구 허용).
        if s["read_only"]:
            tag = "url+fresh->lite" if s["has_url"] else "fresh->lite"
            return "lite", tag
        return "main", "web->main"

    # ⑥-b 순수 맞장구("응", "좋아요")는 도구가 필요 없다.
    #   local_tool 로 잡히면 느린 로컬 모델을 깨워 10초 넘게 기다린다.
    if s["simple"]:
        return "nano", "pure_text"
    # ⑥ 로컬 개인 도구.
    if s["local_tool"]:
        return "local", "local_tool"

    # ⑦ 짧은 후속 발화 — 직전 계층 상속(5분 이내, pro/main 한정).
    #   짧은 말은 대개 앞 턴에 대한 반응이라, 그 턴을 감당한 계층이 그대로
    #   받는 게 맞다. 예전엔 pro/main 만 상속해서, lite 로 답한 뒤
    #   "원형으로" 같은 후속이 비싼 main 으로 올라갔다(2026-12-09 확인).
    if (s["followup"] and prev_tier in ("local", "nano", "lite", "main", "pro")
            and prev_age is not None and prev_age <= 300):
        return prev_tier, "inherit:" + prev_tier
    # 신호가 하나도 없는 아주 짧은 말(12자 이하)도 직전 계층을 잇는다.
    #   실행·기억·웹·로컬도구 신호가 하나라도 있으면 위에서 이미 처리됐다.
    if (s["len"] <= 12 and prev_tier in ("nano", "lite", "main", "pro")
            and prev_age is not None and prev_age <= 300
            and not any(s[k] for k in ("need_action", "need_memory",
                                       "need_fresh", "has_url", "local_tool",
                                       "arith", "has_file", "resume"))):
        return prev_tier, "inherit:" + prev_tier
    # 인사·마무리 잡담 — 도구 없이.
    if s["closer"] and not any(s[k] for k in ("need_action", "need_memory",
                                             "need_fresh", "has_url",
                                             "local_tool", "has_file", "resume")):
        return "nano", "pure_text"

    # ⑧ 순수 텍스트 — 산수·번역·주어진 글 요약. 도구 없이 답한다.
    if s["arith"]:
        return "nano", "pure_text"
    if s["read_only"] and s["len"] <= 80:
        return "nano", "pure_text"

    # ⑨ 그 밖 — 판단이 필요하다. 비싼 pro 를 기본값으로 두지 않는다.
    return "main", "fallback->main"


if __name__ == "__main__":
    import json
    import sys
    for a in (sys.argv[1:] or ["오늘 날씨", "1+5는?", "뉴스 요약해줘",
                               "지난주 대화 요약해줘", "법인 세무 비교표 만들어줘",
                               "쿠팡에서 주문해줘", "인스타그램 링크 열어서 알려줘"]):
        m, r = decide(a)
        print(json.dumps({"goal": a, "mode": m, "reason": r}, ensure_ascii=False))
