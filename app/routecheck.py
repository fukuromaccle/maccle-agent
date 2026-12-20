import router

CASES = [
    ("뉴스 요약해줘", None, "lite"),
    ("지난주 대화 요약해줘", None, "main"),
    ("법인 세무 비교표 만들어줘", None, "pro"),
    ("이거 표로 다시 정리해줘", "pro", "pro"),
    ("쿠팡에서 주문해줘", None, "main"),
    ("인스타그램 링크 열어서 알려줘", None, "lite"),
    ("오늘 날씨", None, "local"),
    ("1+5는?", None, "nano"),
    ("영어로 번역해줘: 내일 뵙겠습니다", None, "nano"),
]
ok = 0
for g, pt, want in CASES:
    m, r = router.decide(g, prev_tier=pt, prev_age=60 if pt else None)
    hit = (m == want)
    ok += hit
    mark = "OK  " if hit else "MISS"
    print("  [%s] %-5s %-18s | %s" % (mark, m, r, g))
print("  => %d/%d 일치" % (ok, len(CASES)))
