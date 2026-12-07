# 맥클 (Maccle)

내 맥에서 24시간 도는 개인 AI 비서. 브라우저를 직접 열어 확인하고, 맥 앱(메모·캘린더·리마인더·파인더)을 다루고, 로그인이 필요하면 나에게 물어본다. 웹 콘솔과 텔레그램으로 시킨다.

- **브라우저를 쓴다** — 크롬을 CDP 로 붙잡아 실제로 클릭하고 읽는다. 화면 요소에 번호를 찍어 그 번호로 누르기 때문에 CSS 선택자에 기대지 않는다.
- **맥 앱을 쓴다** — AppleScript/JXA 를 사용자 로그인 세션의 작은 브리지(`guibridge.py`)로 보낸다. SSH 로 붙어 있어도 앱을 조작할 수 있다.
- **로그인은 사람이 넣는다** — 비밀번호는 화면의 보안 입력창으로 받아 macOS 키체인에 저장한다. 채팅·로그·기억에 남기지 않는다.
- **사람 차례는 화면째 넘긴다** — 로그인·간편인증·공동인증서처럼 내가 직접 해야 할 때, 웹 콘솔 카드에 그 크롬 화면이 실시간으로 뜬다. 폰에서 그 화면을 그냥 누르면 내 크롬이 눌린다. 마치면 「다 했어요」 한 번으로 맥클이 이어서 한다.
- **먼저 알려준다** — 예약(매일 아침 날씨), 감시(페이지가 바뀌면), 브리핑(오늘 챙길 것)이 정해진 때에 돈다.
- **대화·기억이 쌓인다** — 새로고침해도 남고, 사이드 대화로 주제를 나눌 수 있다.

> 개인 서버에서 혼자 쓰는 도구입니다. 인터넷에 그대로 열지 마세요. 기본은 로컬·테일넷만 통과하고, 같은 와이파이에서는 1회 접속 코드를 묻습니다.

## 화면

| | |
|---|---|
| <img src="docs/screenshots/chat.png" width="260"> | <img src="docs/screenshots/ideas.png" width="260"> |
| **대화** — 시키면 브라우저로 실제 확인하고 결과를 남깁니다 | **제안** — 상황을 보고 미리 준비해 둔 일 |
| <img src="docs/screenshots/goals.png" width="260"> | <img src="docs/screenshots/schedules.png" width="260"> |
| **목표** — 오래 가는 일을 적어 두면 방향을 기억합니다 | **예약** — 정해진 때에 알아서 돌고 결과를 남깁니다 |
| <img src="docs/screenshots/memory.png" width="260"> | <img src="docs/screenshots/settings.png" width="260"> |
| **기억** — 대화에서 배운 것을 쌓고 직접 고칠 수 있습니다 | **설정** — 키·연결 상태·토큰 사용량을 한눈에 |

PC 에서는 왼쪽에 메뉴가 서고 본문이 넓게 펼쳐집니다.

<img src="docs/screenshots/desktop.png" width="760">

> 화면은 모두 **예시 데이터**로 찍었습니다. 실제 대화·기억·계정 정보는 들어 있지 않습니다.

### 스킨과 테마

- 스킨 두 가지 — 기본(단정한 흰 바탕)과 **피클**(부드러운 색감). 설정에서 바로 바꿉니다.
- 테마 — 밝게 / 어둡게 / 기기 설정 따르기.
- 좁은 화면에서는 하단 탭바, 넓은 화면에서는 왼쪽 세로 메뉴. 설정에서 오른쪽 레일로도 바꿀 수 있습니다.

<img src="docs/screenshots/chat-dark.png" width="260"> <img src="docs/screenshots/settings-dark.png" width="260">

## 필요한 것

- macOS (Apple Silicon 권장)
- Python 3.11 이상, Node 18 이상, Google Chrome
- Gemini API 키 — https://aistudio.google.com/apikey

```bash
brew install python@3.12 node
```

## 설치

이 저장소를 클론한 뒤 그 폴더에서 실행합니다.

```bash
bash install.sh
```

설치 스크립트가 하는 일:

1. 필요한 것 확인
2. `~/agent` 폴더와 파이썬 가상환경, 패키지 설치
3. Gemini API 키를 물어 `~/agent/secrets/gemini.key` 에 600 권한으로 저장
4. launchd 서비스 등록 — 크롬 CDP, 웹 콘솔, 작업 큐, 예약, 감시, 화면 캡처, GUI 브리지, 워치독, 잠자기 방지
5. `http://127.0.0.1:8765` 확인

설치 위치·포트·모델은 환경변수로 바꿉니다.

```bash
MACCLE_HOME=$HOME/maccle MACCLE_PORT=9000 bash install.sh
```

| 변수 | 기본값 | 뜻 |
|---|---|---|
| `MACCLE_HOME` | `~/agent` | 데이터 폴더 (대화·기억·예약·키) |
| `MACCLE_PORT` | `8765` | 웹 콘솔 포트 |
| `MACCLE_CDP` | `http://127.0.0.1:9333` | 크롬 CDP 주소 |
| `MACCLE_GUI_PORT` | `8770` | 맥 앱 브리지 포트 |
| `MACCLE_MODEL` | `gemini-3.8-flash` | 기본 모델 |
| `MACCLE_NAME` | `맥클` | 앱 이름 |

## 화면 다루기

- **대화** — 하고 싶은 일을 한 줄로 적으면 됩니다. 진행 상황은 진행 카드에 단계별로 뜨고, 브라우저를 실제로 건드리는 작업이면 화면 미리보기가 함께 뜹니다.
- **보관함** — 맥클이 만들어 준 문서·표·그림이 쌓입니다. 누르면 앱 안에서 바로 열립니다.
- **제안** — 지금까지의 대화를 보고 맡길 만한 일을 카드로 준비해 둡니다. 「시작」을 누르면 그대로 진행합니다.
- **앱** — 말로 만든 작은 앱(기록장·보드·트래커)이 여기에 모입니다.
- **기억** — 맥클이 다음 대화에 참고하는 내용입니다. 항목을 눌러 바로 고치거나 지울 수 있습니다.
- **목표** — 오래 가는 일을 적어 두면 지시를 해석할 때 방향을 참고합니다.
- **예약** — 정해진 때에 도는 일. 「지금 실행」으로 한 번만 돌려 볼 수도 있습니다.
- **설정** — 키·연결 상태·토큰 사용량·접속 보안·게스트 체험을 한곳에서 관리합니다.

머리글에는 **캐시까지 지우는 새로고침**이 있습니다. 화면이 예전 모습 그대로일 때 이 버튼을 누르면 저장된 캐시와 서비스워커를 비우고 새로 불러옵니다(대화·기억은 그대로).

## 맥 앱을 다루려면 (선택)

메모·캘린더·리마인더·파인더를 조작하려면 권한이 필요합니다.

**시스템 설정 → 개인정보 보호 및 보안**에서
- **손쉬운 사용**
- **화면 기록**

에 `~/agent/app/.venv/bin/python` 을 추가하고 켜 주세요. GUI 브리지(`com.agent.guibridge`)가 이 권한으로 돌면서 앱을 대신 다룹니다.

> macOS 는 파이썬 바이너리 경로 단위로 권한을 기억합니다. 가상환경을 다시 만들면 권한을 다시 줘야 할 수 있습니다.

## 본인인증 자동 입력

정부24·고용24 같은 곳은 간편인증(카카오톡·PASS·네이버) 창에서 매번 같은 값을 묻습니다.
맥클은 그 창의 칸을 찾아 **이름·생년월일·휴대폰·전체동의**를 채우고, 인증서비스를 고른 뒤
**인증 요청**까지 누릅니다. 사용자는 폰에 뜬 승인만 하면 됩니다.

- 본인 정보는 **한 번만** 넣습니다. 사람 차례 카드의 「내 정보로 채우기」를 처음 누르면 입력 폼이 뜹니다.
- 값은 `~/agent/state/identity.json` (권한 600)에만 저장하고, 채팅·대화 기록·기억에는 남기지 않습니다.
- 사이트마다 칸 이름이 달라도, 화면에 보이는 **라벨 글자**로 칸을 찾기 때문에 대체로 그대로 됩니다.
- 인증수단을 고르면 사이트가 동의 체크를 늦게 풀어버립니다. 맥클은 그걸 감지해 다시 채우고 요청합니다.
- 마지막 한 단계(폰에서 승인 → 화면의 「인증 완료」)는 사람이 해야 합니다. 그건 대신할 수 없습니다.

## 텔레그램 (선택)

1. 텔레그램에서 **@BotFather** → `/newbot` → 토큰 받기
2. 토큰을 `~/agent/secrets/telegram.key` 에 한 줄로 저장
3. 서비스 등록

```bash
sed "s|__HOME__|$HOME|g" app/templates/com.agent.telegram.plist \
  > ~/Library/LaunchAgents/com.agent.telegram.plist
launchctl load ~/Library/LaunchAgents/com.agent.telegram.plist
```

처음 한 번 봇에게 `/start <접속코드>` 를 보내야 연결됩니다. 접속 코드는 앱의 **설정 → 접속 보안**에 있습니다.

## 접속 보안

기본은 **이 맥 안(로컬)과 테일넷**에서만 열립니다. 같은 와이파이의 다른 기기에서 열려면 8자리 접속 코드를 한 번 넣어야 하고, 코드는 앱의 **설정 → 접속 보안** 카드에 있습니다.

- 밖에서 쓰려면 **테일스케일**을 권합니다. 퍼널을 한 번 허용하면 `https://<기기>.<테일넷>.ts.net` 으로 안전하게 열립니다.
- 「인터넷에 열기」는 정말 필요할 때만 쓰세요. 켜면 같은 네트워크에서 코드 없이 열립니다.

## 게스트 체험 (선택)

외부 사람에게 잠깐 시험해 볼 링크를 줄 수 있습니다. **설정 탭 → 게스트 체험** 에서 기간(5분~1시간)을 고르고 링크를 만들면 됩니다. 만들 때마다 주소 뒤 토큰이 새로 생기고, 정한 시간이 지나면 막힙니다.

게스트는 **내 것과 완전히 갈라진 자리**에서 돕니다.

| | 내 것 | 게스트 |
|---|---|---|
| 데이터·대화 | `~/agent` | `~/agent-guest` |
| 크롬 프로필 | `~/agent-profile` | `~/guest-profile` |
| 크롬 CDP 포트 | 9333 | 9334 |
| 키체인 접두어 | `maccle:` | `maccle-guest:` |
| 할 수 있는 일 | 전부 | 전부 (자기 자리 안에서) |

그래서 게스트가 웹서핑·로그인·기억 저장·예약·맥 앱 조작까지 다 해도, 그 결과는 전부 게스트 폴더에만 쌓입니다. 내 대화·기억·로그인 세션에는 닿지 않습니다.

> 게스트도 같은 Gemini 키를 쓰므로 하루 사용량에 제한(기본 30건)이 걸려 있습니다.

### API 로 붙이기

게스트 링크는 채팅 화면 말고 **API 로도** 쓸 수 있습니다. 다른 AI 에이전트에 이 주소 하나만 주면 됩니다.

```bash
curl -X POST https://<기기>.<테일넷>.ts.net/g/<토큰>/ask \
  -H "Content-Type: application/json" \
  -d '{"goal": "해 달라는 일"}'
# → {"ok": true, "answer": "결과"}
```

- 작업이 끝날 때까지 기다렸다가 답을 돌려줍니다(최대 150초, 넘으면 202).
- `GET /g/<토큰>/api` 로 사용법·능력·제한을 JSON 으로 받아 볼 수 있습니다.
- 게스트 화면의 **API로 붙이기** 칩을 누르면 주소를 복사할 수 있습니다.

## 어떻게 도나

```
웹 콘솔 / 텔레그램
      │  (목표 한 줄)
      ▼
   queue/  ──►  runqueue.py  ──►  agent.py
                                    ├─ 브라우저 도구 (크롬 CDP)
                                    ├─ mac_app / mac_shot (GUI 브리지)
                                    ├─ shop (네이버 쇼핑·다나와 가격)
                                    ├─ map (OpenStreetMap 지도·길찾기)
                                    ├─ mail (IMAP 메일 읽기)
                                    ├─ calendar (맥 캘린더 읽기·쓰기)
                                    ├─ weather · make_doc · make_image · skill
                                    ├─ 기억(remember) · 예약(add_schedule)
                                    └─ finish(answer, next)
      ▲                                   │
      └──────────  events  ◄──────────────┘
```

- `scheduler.py` — 예약 파일을 보고 때가 되면 큐에 넣는다
- `proactive.py` — 페이지 변화 감시, 아침 브리핑
- `shotter.py` — 일하는 동안만 화면을 찍어 콘솔에 보여 준다
- `watchdog.sh` — 15분마다 크롬·웹 콘솔이 살아 있는지 보고, 죽었으면 살린다

## 폴더

기본 설치는 `~/agent` 하나입니다. 블루-그린을 켜면 코드만 `~/maccle/slots` 로 갈라지고
데이터는 `~/agent` 에 그대로 남습니다.

```
~/agent/                     데이터 (블루-그린에서는 ~/maccle/shared 가 여기를 가리킨다)
├── app/          프로그램 (기본 설치일 때)
├── secrets/      API 키·토큰 (600, 절대 공유 금지)
├── chat/         대화 기록
├── memory/       기억
├── goals/        목표
├── schedules/    예약
├── deploy/       배포 트리거·상태·스냅샷 (블루-그린)
├── miniapps/     말로 만든 작은 앱
├── library/      보관함 (만든 문서·표·그림)
├── logs/         로그
└── shots/        화면 캡처
```

## 자기 코드 고치기 (블루-그린 무중단 배포)

맥클은 자기 자신의 코드·UI·의존성을 고칠 수 있습니다. 그런데 자기가 자기 코드를 고치다가
**자기를 망가뜨리면** 곤란합니다. 그래서 코드와 데이터를 나누고, 고친 코드는 검증을 통과해야만
운영에 들어가게 만들었습니다.

```bash
bash scripts/setup_bluegreen.sh          # 지금 설치를 블루-그린 구조로 바꾼다
bash scripts/setup_bluegreen.sh --undo   # 되돌린다
```

### 구조

```
~/maccle/
├── current  ──►  slots/blue  또는  slots/green   (지금 도는 코드)
├── slots/
│   ├── blue/   app/ + .venv/    코드와 그 코드 전용 파이썬 환경
│   └── green/  app/ + .venv/    대기 슬롯 (여기서만 고친다)
├── shared  ──►  ~/agent         데이터는 하나 (state·schedules·memory·logs·deploy)
└── infra/                       절대 손대지 않는 배포 스크립트 (읽기 전용)
    ├── prepare_standby.sh   대기 슬롯을 최신 코드로 맞춘다
    ├── deploy.sh            6단계 검증 → 원자적 전환 → 실패 시 자동 롤백
    ├── rollback.sh          이전 슬롯으로 즉시 복귀
    ├── deployer.sh          독립 배포 데몬(맥클과 프로세스가 분리)
    └── gen_plists.py        launchd plist 를 슬롯 구조로 다시 쓴다
```

- **코드는 둘, 데이터는 하나.** `current` 심볼릭 링크만 바꾸면 어느 슬롯이 도는지가 바뀝니다.
- **슬롯마다 `.venv` 가 따로.** `requirements.txt` 가 바뀌어도 롤백하면 옛 의존성으로 정확히 돌아갑니다.
- **데이터 위치는 한 곳에서만 정합니다.** `app/paths.py` 가 `MACCLE_SHARED_DIR` 로 데이터 루트를 계산합니다.
  `Path(__file__).resolve()` 로 코드 위치를 거슬러 올라가면 심볼릭이 실제 슬롯으로 풀려
  슬롯마다 다른 데이터를 보는 스플릿 브레인이 생깁니다. 그래서 코드 위치는 절대 쓰지 않습니다.

### 고치는 순서

1. **대기 슬롯 준비**
   ```bash
   bash ~/maccle/infra/prepare_standby.sh
   ```
   활성 슬롯 코드를 대기 슬롯으로 `rsync --delete` 로 깨끗이 복사합니다.
   출력 마지막 줄의 `STANDBY=` 가 고쳐야 할 경로입니다.

2. **대기 슬롯에서만 고친다**
   `~/maccle/slots/<대기>/app/...` 만 수정합니다. 활성 슬롯은 `chmod -R a-w` 로 잠겨 있고,
   `agent.py` 의 셸 가드가 `current/app`·`infra` 경로 쓰기 명령을 코드에서 먼저 막습니다.

3. **배포 요청** — 트리거 파일을 원자적으로 씁니다.
   ```bash
   printf '%s' '{"at":"2026-12-05 08:30:00","slot":"green","summary":"고친 내용 한 줄","by":"맥클"}' \
     > ~/agent/deploy/trigger.json.tmp \
     && mv ~/agent/deploy/trigger.json.tmp ~/agent/deploy/trigger.json
   ```

4. **결과 확인** — `~/agent/deploy/status.json`
   - `"phase":"done"` — 성공. `"slot"` 이 새 활성 슬롯.
   - `"phase":"rolled_back"` — 자동 롤백. `~/agent/logs/deploy_rollback.log` 에 원인.
   - `"phase":"compile"`·`"canary"` 등 `"ok":false` — 전환 전에 멈춤. 운영 슬롯은 그대로.

### 6단계 검증 게이트

`infra/deploy.sh` 는 아래 중 **하나라도 실패하면 즉시 멈추고 운영 슬롯은 건드리지 않습니다.**

| 단계 | 하는 일 |
|---|---|
| 1. 사전 락 | `deploy.lock` 으로 동시 배포 방지(30분 지난 락은 정리). `watchdog.sh` 도 락이 있으면 이번 점검을 건너뜁니다 |
| 2. 정적 검증 | `py_compile` → `build_ui.py`(node --check 포함) → `jsoncheck`·`keycheck`·`uicheck` |
| 3. 카나리 | 대기 슬롯 웹서버를 **격리 포트**로 띄워 200 확인. `MACCLE_CANARY_MODE=1` 이면 백그라운드 워커가 즉시 종료되어 텔레그램 폴링 충돌·중복 스케줄이 없습니다 |
| 4. 큐 드레인 | 실행 중인 작업이 끝나길 기다리고(최대 90초), `state/` 스냅샷을 뜹니다 |
| 5. 원자적 전환 | `current` 심볼릭 교체 → 권한 스왑 → plist 재생성 → 서비스 순차 재시작 |
| 6. 소크 + 롤백 | 30초간 3초마다 웹·게스트 HTTP 와 데몬 생존을 확인. 한 번이라도 실패하면 `rollback.sh` 자동 실행 |

### 왜 독립 배포 데몬인가

맥클이 자기 자식 프로세스로 배포 스크립트를 돌리면, 배포 도중 `launchctl kickstart -k` 로
자기를 재시작할 때 프로세스 그룹이 함께 죽어 **배포가 전환 도중 끊깁니다.**
그래서 `com.agent.deployer` 라는 별도 launchd 에이전트를 두고, `trigger.json` 을 `WatchPaths` 로
감시하게 했습니다. 맥클과 프로세스가 완전히 분리돼 있어 배포가 끝까지 돕니다.

### 긴급 롤백

```bash
bash ~/maccle/infra/rollback.sh          # 반대편 슬롯으로 즉시
bash ~/maccle/infra/rollback.sh green    # 지정한 슬롯으로
```

### macOS 에서 겪은 함정 (같은 길로 가지 않게 적어 둡니다)

- `flock` 이 없습니다 → `mkdir` 로 원자적 락.
- `mv -f` 는 심볼릭 링크를 따라가 디렉터리로 옮깁니다 → `mv -fh` 로 링크 자체를 교체.
- `launchctl bootout` 은 비동기입니다 → 목록에서 사라질 때까지 기다린 뒤 `bootstrap`, 5회 재시도.
- 활성 슬롯을 읽기 전용으로 잠그면 `__pycache__` 쓰기가 막힙니다 → plist 에 `PYTHONDONTWRITEBYTECODE=1`.

## 붙는 서비스

| 기능 | 무엇으로 | 준비 |
|---|---|---|
| 메일 읽기 | IMAP (네이버·지메일·다음·카카오·네이트) | 앱 비밀번호. 화면 카드로 넣으면 키체인에 저장 |
| 가격 비교 | 네이버 쇼핑·다나와를 크롬으로 직접 읽음 | 없음 (키 불필요) |
| 위치·지도 | OpenStreetMap (Nominatim·OSRM·Overpass) | 없음 |
| 날씨 | Open-Meteo | 없음 |
| 캘린더 | 맥 Calendar 앱 (AppleScript) | iCloud 로그인 시 폰과 동기화 |
| 문서·그림 | reportlab·openpyxl·python-docx·python-pptx / Gemini 이미지 | Gemini API 키 |

> 네이버 쇼핑 **검색 API** 는 종료됐습니다. 그래서 API 키 없이 크롬으로 실제 검색 결과를 읽습니다.

## 지우기

```bash
bash uninstall.sh              # 서비스 내리고 데이터도 지울지 묻는다
bash uninstall.sh --keep-data  # 서비스만 내린다
```

## 안전

- 비밀번호·인증번호·카드번호는 채팅에 남기지 않습니다. 화면의 보안 입력창으로만 받고, macOS 키체인에 저장합니다.
- 결제·신청 확정은 하지 않습니다. 그 직전에 사람에게 확인을 받습니다.
- 사이트가 자동화를 막으면 우회하지 않고 멈춰서 알립니다.
- 웹 콘솔은 기본적으로 로컬·테일넷만 통과합니다. 같은 네트워크에서 열려면 1회 접속 코드가 필요합니다.

## 라이선스

MIT — [LICENSE](LICENSE)
