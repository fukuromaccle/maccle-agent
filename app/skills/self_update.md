# 자기 코드 고치기 (셀프 업데이트)

맥클이 자기 코드를 고치고 블루-그린으로 배포할 때 따르는 절차다.
핵심은 하나다: **운영 슬롯은 절대 건드리지 않는다.** 대기 슬롯에서 고치고,
검증을 통과한 것만 심볼릭 링크 교체로 운영에 올린다. 실패하면 자동으로 되돌아간다.

```
~/maccle/
├── current  → slots/<활성>     읽기 전용(a-w). 쓰면 셸 가드가 막는다.
├── slots/blue|green/app/       대기 슬롯은 쓰기 가능. 여기서만 고친다.
├── shared   → ~/agent          데이터(대화·기억·예약·로그인·키). 슬롯과 무관하게 유지.
└── infra/                      읽기 전용. deploy.sh·rollback.sh·prepare_standby.sh 등.
```

## 0. 먼저 확인할 것

```bash
basename "$(readlink ~/maccle/current)"        # 지금 활성 슬롯 (blue 또는 green)
cat ~/agent/deploy/status.json                 # 지난 배포 상태 (phase, ok)
ls ~/agent/deploy/deploy.lock 2>/dev/null      # 락이 있으면 배포가 진행 중이다
```
- **락 파일이 있으면 아무것도 시작하지 않는다.** 배포가 도는 중이다. 끝나기를 기다린다.
- `status.json` 이 `precheck`/`canary`/`cutover` 같은 중간 단계면 배포가 아직 돌고 있다.

## 1. 대기 슬롯 준비

```bash
bash ~/maccle/infra/prepare_standby.sh
```
출력의 `STANDBY=` 가 대기 슬롯 경로다(보통 `~/maccle/slots/<반대편>/app`).
이 스크립트가 활성 슬롯 코드를 대기 슬롯으로 깨끗이 복사하고, `requirements.txt` 가
바뀌었으면 **대기 슬롯 venv 에만** 설치한다. 활성 슬롯 venv 는 건드리지 않는다.

## 2. 대기 슬롯에서만 고친다

- 고칠 수 있는 곳: `~/maccle/slots/<대기>/app/**`
- 고치면 안 되는 곳: `~/maccle/current/**`, `~/maccle/infra/**` — 읽기 전용이고 쓰면 차단된다.
- **데이터(`~/agent/**`)는 슬롯과 무관하다.** 대화·기억·예약·로그인은 그대로 유지된다.
  코드를 고치면서 데이터 파일을 같이 옮기거나 지우지 않는다.

고친 뒤 **반드시 스스로 검사한다.**
```bash
cd ~/maccle/slots/<대기>/app
../.venv/bin/python -m py_compile *.py
```
`ui.html` 을 고쳤다면 `build_ui.py` 로 `webui.py` 의 PAGE 를 갱신해야 화면에 반영된다
(`webui.py` 를 손으로 고치지 말 것). `ui.html` 은 `<!doctype html>` 로 시작해야 하고
`<style>` 안에 JS 가 섞이면 페이지가 통째로 죽는다.

## 3. 배포 요청 (즉시 돌아온다)

```bash
bash ~/maccle/shared/bin/deploy_request.sh "무엇을 왜 고쳤는지 한 줄"
```
출력은 `REQUESTED <slot> <at>`. 이 스크립트가 trigger.json 을 원자적으로 쓰고 바로 끝난다.
배포는 launchd 의 deployer 가 따로 돌린다. **2~3분 걸린다.**

## 4. 결과 확인 (셸 180초 제한 대응)

```bash
bash ~/maccle/shared/bin/deploy_result.sh
```
최대 120초 기다려 마지막 줄에 결과를 준다.
- `DONE <slot>` — 성공. `curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8765/` 가 200 인지 확인.
- `ROLLED_BACK <slot>` — 자동 롤백. `~/agent/logs/deploy_rollback.log` 를 읽고 원인을 사실대로 알린다.
- `FAILED <phase>` — 전환 전 차단. 운영은 그대로. 오류를 고쳐 3)부터.
- `WAITING <phase>` — 아직 진행 중. **`deploy_result.sh` 만 다시 부른다.**
  `deploy_request.sh` 를 다시 부르지 말고, `prepare_standby.sh` 도 다시 부르지 말고,
  같은 변경을 다시 적용하지도 말 것. (다시 요청해도 데몬이 중복으로 보고 건너뛴다.)

## 5. 하지 말 것

- `launchctl` 로 서비스 직접 재시작 (배포 데몬이 한다)
- `~/maccle/infra/*.sh` 수정 (읽기 전용)
- 활성 슬롯(`~/maccle/current/**`) 파일 수정
- 검증을 건너뛰고 심볼릭 링크를 직접 바꾸기
- 테스트 코드를 대기 슬롯에 남긴 채 배포 (예: `raise RuntimeError("test")`, `# marker`)
  — 남기면 정상 배포가 롤백된다. 배포 전에 확인한다.

## 6. 함정 (실제로 겪은 것)

- **`launchctl list | grep -q <라벨>` 금지.** `com.agent.queue` 가 `com.agent.guestqueue` 에도
  걸려 오탐이 난다. PID 칸(`awk '$3==L && $1!="-"')으로 판정한다.
- **`MACCLE_PORT` 는 plist 환경변수에 없다.** `--port` 인자로만 전달된다. 포트로 분기하는
  실패 유도 코드는 안 먹는다. `MACCLE_CANARY_MODE` 를 쓴다.
- **게스트는 자기 크롬(CDP 9334)을 써야 한다.** `MACCLE_CDP` 로 분리돼 있다. 게스트 코드가
  메인 크롬(9333)을 보면 사용자 로그인 세션을 조작하게 된다.
- **배포 중 웹은 계속 200 이어야 한다.** 끊기면 심볼릭 교체나 재시작 순서가 잘못된 것이다.

## 7. 긴급 롤백 (사용자가 "되돌려"라고 할 때)

```bash
bash ~/maccle/infra/rollback.sh          # 반대편 슬롯으로 즉시 되돌림
```
인자 없이 부르면 직전 활성 슬롯으로 돌아간다. 롤백도 잠금·검증을 거친다.
되돌린 뒤 웹/게스트 200 을 확인하고 사용자에게 알린다.
