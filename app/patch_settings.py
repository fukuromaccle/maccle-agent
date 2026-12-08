import re

p = '/home/hatch/workspace/maccle/app/ui.html'
s = open(p, encoding='utf-8').read()

start = s.index("    pageview.innerHTML=\n      '<h2 class=\"page-h\">설정</h2>'+")
end = s.index("    renderUpdate(d.update||null);   // 화면을 그린 뒤에 불러야 카드가 있다")
old = s[start:end]

new = r'''    pageview.innerHTML=
      '<h2 class="page-h">설정</h2>'+
      '<p class="page-sub">맥클이 쓰는 키와 로그인, 대화 기록을 관리합니다.</p>'+

      // ── 한눈에 ──
      setSec('한눈에','지금 상태와 연결')+
      // 토큰 사용량: 숫자가 여섯 줄이라 늘 펼쳐 두면 화면을 다 먹는다. 접어 둔다.
      '<details class="card kcard" id="tok-card"><summary class="ksum">'+
        '<span class="card-t">토큰 사용량</span>'+
        '<span class="svc-count" id="tok-count">확인 중…</span></summary>'+
        '<div class="card-m">오늘과 최근 7일. 로컬 모델은 무료로 셉니다.</div>'+
        '<div id="tok-body"><div class="empty" style="padding:14px 0">불러오는 중…</div></div>'+
      '</details>'+
      '<div class="card" id="svc-card">'+
        '<div class="card-h svc-head"><div class="card-t">연결된 서비스</div>'+
          '<span class="svc-count" id="svc-count">확인 중…</span></div>'+
        '<div class="svc-grid" id="svc-grid"></div>'+
        '<div id="svc-meta" class="svc-meta"></div>'+
        '<div id="svc-fix"></div>'+
        '<button class="idea-refresh" onclick="loadServices()" style="margin-top:10px">'+
          '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 5v6h-6"/></svg>'+
          '다시 확인</button>'+
      '</div>'+

      // ── 꾸미기: 카드 셋을 하나로 합쳐 세 줄로 ──
      setSec('꾸미기','테마와 화면')+
      '<div class="card" id="look-card">'+
        '<div class="setrow">'+
          '<div class="setrow-l">테마</div>'+
          '<div class="seg">'+
            '<button class="'+(curSkin()==='maccle'?'on':'')+'" onclick="setSkin(\'maccle\')">맥클</button>'+
            '<button class="'+(curSkin()==='pickle'?'on':'')+'" onclick="setSkin(\'pickle\')">피클</button>'+
          '</div>'+
        '</div>'+
        '<div class="setrow">'+
          '<div class="setrow-l">밝기</div>'+
          '<div class="seg">'+
            '<button class="'+(curTheme()==='auto'?'on':'')+'" onclick="setTheme(\'auto\')">기기</button>'+
            '<button class="'+(curTheme()==='light'?'on':'')+'" onclick="setTheme(\'light\')">밝게</button>'+
            '<button class="'+(curTheme()==='dark'?'on':'')+'" onclick="setTheme(\'dark\')">어둡게</button>'+
          '</div>'+
        '</div>'+
        '<div class="setrow">'+
          '<div class="setrow-l">탭 위치</div>'+
          '<div class="seg">'+
            '<button class="'+(curTabPos()==='auto'?'on':'')+'" onclick="setTabPos(\'auto\')">자동</button>'+
            '<button class="'+(curTabPos()==='bottom'?'on':'')+'" onclick="setTabPos(\'bottom\')">하단</button>'+
            '<button class="'+(curTabPos()==='right'?'on':'')+'" onclick="setTabPos(\'right\')">오른쪽</button>'+
          '</div>'+
        '</div>'+
      '</div>'+

      // ── AI와 알림 ──
      setSec('AI와 알림','두뇌·키·알림')+
      '<details class="card kcard" id="engine-card"><summary class="ksum">'+
        '<span class="card-t">두뇌</span>'+
        '<span class="tag" id="engine-tag">확인 중…</span></summary>'+
        '<div class="card-m">API(제미나이)로 돌릴지, 이 맥에 설치된 로컬 LLM으로 돌릴지 고릅니다.</div>'+
        '<div class="btn-row">'+
          '<button class="btn ghost" style="margin-top:0;width:auto;flex:1" id="eng-auto" onclick="setEngine(\'auto\')">자동</button>'+
          '<button class="btn ghost" style="margin-top:0;width:auto;flex:1" id="eng-api" onclick="engTab(\'api\')">API</button>'+
          '<button class="btn ghost" style="margin-top:0;width:auto;flex:1" id="eng-local" onclick="engTab(\'local\')">로컬</button>'+
        '</div>'+
        '<div class="card-m dim" id="auto-note" style="margin-top:8px;display:none">'+
          '가벼운 대화·짧은 답장·날씨/일정/기억 같은 비브라우저 일은 <b>로컬</b>, '+
          '웹·브라우저·첨부·복잡한 판단은 <b>API</b> 로 자동으로 보냅니다. '+
          '(0ms 규칙, LLM 분류기 없음)</div>'+
        '<div id="api-box" style="display:none">'+
          '<div class="card-m" style="margin-top:12px">모델을 <b>고르기만</b> 하면 아직 안 바뀝니다. 고른 뒤 아래 <b>적용</b>을 눌러야 다음 작업부터 그 모델로 돕니다.</div>'+'<div id="api-pick-info" class="card-m" style="margin-top:6px"></div>'+
          '<div id="api-list" style="max-height:360px;overflow-y:auto;margin-top:6px;-webkit-overflow-scrolling:touch"></div>'+
          '<div class="btn-row"><button class="btn primary" id="api-apply" style="margin-top:10px" onclick="applyApiModel()">적용</button></div>'+
          '<div class="card-m dim" style="margin-top:8px">적용을 눌러야 다음 작업부터 바뀝니다.</div>'+
        '</div>'+
        '<div id="local-box" style="display:none">'+
          '<div class="card-m" style="margin-top:12px">이 맥에 받아 둔 모델입니다. 도구 호출이 되는 모델을 위에 둡니다.</div>'+
          '<div id="local-list"><div class="card-m dim">찾는 중…</div></div>'+
          '<div style="margin-top:16px;padding-top:14px;border-top:1px solid var(--line)">'+
            '<div class="card-t" style="font-size:14px">로컬용 기억 (짧게)</div>'+
            '<div class="card-m" id="lm-info">불러오는 중…</div>'+
            '<textarea id="lm-text" aria-label="로컬 모델 기억" style="width:100%;min-height:120px;margin-top:8px;padding:10px;border-radius:10px;border:1px solid var(--line);background:transparent;color:inherit;font-size:13px;line-height:1.6;font-family:inherit"></textarea>'+
            '<div class="btn-row">'+
              '<button class="btn ghost" style="margin-top:8px;width:auto;flex:1" onclick="lmReset()">자동 압축으로 되돌리기</button>'+
              '<button class="btn primary" style="margin-top:8px;width:auto;flex:1" onclick="lmSave()">저장</button>'+
            '</div>'+
            '<div class="card-m dim" style="margin-top:8px">로컬 모델일 때만 이 내용이 들어갑니다. 짧을수록 빠릅니다. 비워 두면 자동 압축본을 씁니다.</div>'+
          '</div>'+
        '</div>'+
      '</details>'+
      (d.keyOk
        ? '<details class="card kcard"><summary class="ksum">'+
            '<span class="card-t">Gemini API 키</span>'+
            '<span class="tag on">등록됨</span></summary>'+
            '<div class="card-m">키를 바꾸려면 새 값을 넣어 주세요. 맥 안에만 저장되고 채팅에는 남지 않습니다.</div>'+
            '<form method="post" action="/key" class="field">'+
              '<input type="password" name="key" placeholder="AIza...">'+
              '<button class="btn primary">키 바꾸기</button>'+
            '</form></details>'
        : '<details class="card kcard"><summary class="ksum">'+
            '<span class="card-t">Gemini API 키</span>'+
            '<span class="tag off">없음</span></summary>'+
            '<div class="card-m">일을 시키려면 키가 필요합니다. 맥 안에만 저장되고 채팅에는 남지 않습니다.</div>'+
            '<form method="post" action="/key" class="field">'+
              '<input type="password" name="key" placeholder="AIza...">'+
              '<button class="btn primary">키 저장</button>'+
            '</form></details>')+
      '<details class="card kcard" id="line-card"><summary class="ksum">'+
        '<span class="card-t">라인 알림</span>'+
        '<span class="tag '+((d.line&&d.line.ready)?'on':'off')+'">'+((d.line&&d.line.ready)?'연결됨':'없음')+'</span></summary>'+
        '<div class="card-m">텔레그램으로 가는 알림을 라인으로도 받습니다. '+
          '공식 계정의 채널 액세스 토큰과 채널 시크릿을 넣고, 그 계정에 말을 걸면 받는 사람이 자동으로 등록됩니다. '+
          '값은 맥 안에만 저장되고 채팅에는 남지 않아요.</div>'+
        '<form method="post" action="/line_key" class="field">'+
          '<input type="password" name="token" placeholder="채널 액세스 토큰">'+
          '<input type="password" name="secret" placeholder="채널 시크릿">'+
          '<button class="btn primary">저장</button>'+
        '</form>'+
        '<div class="card-m dim" id="line-state">'+
          ((d.line&&d.line.ready)?'받는 사람까지 등록됐어요.'
            :(d.line&&d.line.token)?'토큰은 있는데 받는 사람이 아직 없어요. 공식 계정에 말을 걸어 주세요.'
            :'아직 설정 전이에요.')+
        '</div>'+
        '<button class="btn ghost" style="margin-top:8px;width:auto" onclick="lineTest()">연결 확인</button>'+
      '</details>'+

      // ── 관리 ──
      setSec('관리','업데이트·기록·게스트')+
      '<div class="card" id="upd-card">'+
        '<div class="card-h"><div class="card-t">맥클 업데이트</div>'+
          '<span class="tag" id="upd-tag">확인 중…</span></div>'+
        '<div class="card-m" id="upd-body">GitHub 최신본과 비교하고 있어요.</div>'+
        '<div class="field" style="gap:8px;margin-top:10px">'+
          '<button class="btn primary" id="upd-btn" style="width:auto" onclick="updateAsk()" disabled>업데이트</button>'+
          '<button class="btn ghost" style="width:auto" onclick="updateCheck(true)">다시 확인</button>'+
        '</div>'+
      '</div>'+
      '<details class="card kcard" id="guest-card"><summary class="ksum">'+
        '<span class="card-t">게스트 체험</span>'+
        '<span class="tag" id="guest-funnel-tag">확인 중…</span></summary>'+
        '<div class="card-m">외부 사람이 잠깐 써 볼 링크를 만듭니다. 별도 폴더·별도 크롬으로 돌아서 내 데이터·로그인에는 손대지 못해요.</div>'+
        '<div id="guest-body"><div class="card-m dim">불러오는 중…</div></div>'+
      '</details>'+
      '<details class="card kcard" id="sec-card"><summary class="ksum">'+
        '<span class="card-t">접속 보안</span><span class="tag">보기</span></summary>'+
        '<div class="card-m" id="sec-body">확인 중…</div>'+
      '</details>'+
      '<details class="card kcard"><summary class="ksum">'+
        '<span class="card-t">자주 쓰는 절차</span><span class="tag">보기</span></summary>'+
        '<div class="card-m">사이트마다 요령을 적어 두면 맥클이 그 일을 할 때 참고합니다.</div>'+
        '<div id="skills-box"><div class="card-m dim">불러오는 중…</div></div>'+
        '<button class="btn ghost addbtn" style="margin-top:10px" onclick="skillForm()">+ 절차 추가</button>'+
      '</details>'+
      '<details class="card kcard" id="shot-card"><summary class="ksum">'+
        '<span class="card-t">맥클 화면</span><span class="tag">보기</span></summary>'+
        '<div class="card-m">에이전트가 조작하는 크롬 탭만 보입니다. 직접 연 탭은 건드리지 않아요.</div>'+
        '<img id="shot-img" alt="맥클 화면 미리보기" src="/shot.png?t='+Date.now()+'" class="shot" style="margin:12px 0 16px">'+
      '</details>'+

      // ── 연결과 보안 ──
      setSec('연결과 보안','로그인·기록')+
      '<details class="card kcard"><summary class="ksum">'+
        '<span class="card-t">저장된 로그인</span><span class="svc-count">'+d.logins.length+'개</span></summary>'+
        '<div class="card-m">macOS 키체인에 있는 것만 보입니다. 비밀번호는 표시되지 않아요.</div>'+
        logins+
      '</details>'+
      '<div class="card">'+
        '<div class="card-h"><div class="card-t">대화 기록</div></div>'+
        '<div class="card-m">'+d.msgCount+'개 메시지가 저장돼 있어요. 지워도 기억은 남고, 지운 대화는 사본으로 남겨 둡니다.</div>'+
        '<div class="btn-row"><button class="btn danger" onclick="clearChat()">대화 기록 지우기</button></div>'+
      '</div>';
'''
s = s[:start] + new + s[end:]

# setrow/seg 스타일
old_css = ".setsec{display:flex;align-items:baseline;gap:8px;margin:22px 2px 9px}"
new_css = '''/* 설정 한 줄: 이름 + 고르는 단추. 카드 셋을 한 카드 세 줄로 접었다(2026-12-08). */
.setrow{display:flex;align-items:center;gap:10px;padding:9px 0;flex-wrap:nowrap}
.setrow+.setrow{border-top:1px solid var(--line-soft)}
.setrow-l{flex:0 0 auto;width:58px;font-size:13px;font-weight:700;color:var(--ink-2)}
.seg{display:flex;gap:4px;flex:1;min-width:0;padding:3px;border-radius:11px;background:var(--surface-2)}
.seg button{
  flex:1;min-width:0;border:0;background:none;color:var(--ink-3);
  font-family:inherit;font-size:12.5px;font-weight:700;
  padding:7px 4px;border-radius:8px;cursor:pointer;white-space:nowrap;
}
.seg button.on{background:var(--surface);color:var(--ink);box-shadow:var(--shadow-sm)}
.setsec{display:flex;align-items:baseline;gap:8px;margin:22px 2px 9px}'''
assert old_css in s
s = s.replace(old_css, new_css, 1)

# 접힌 카드의 summary 화살표
old_ksum = None
m = re.search(r"\.ksum\{[^}]*\}", s)
print("ksum:", m.group(0) if m else "없음")

open(p, 'w', encoding='utf-8').write(s)
print("written", len(s))
