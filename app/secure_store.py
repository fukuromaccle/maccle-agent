#!/usr/bin/env python3
"""macOS 키체인 보관함.

- 비밀번호는 macOS 키체인에만 저장한다. 파일·로그·채팅에 남기지 않는다.
- 저장/조회 모두 `security` 명령을 쓰되, 비밀번호를 **명령줄 인자로 넘기지 않고
  표준입력으로** 넘긴다. (인자는 `ps` 로 보인다)
- 조회한 값은 절대 밖으로 출력하지 않는다. 에이전트는 값을 받지 않고
  `fill_into(page)` 로 화면에 직접 넣기만 한다.
"""
import json
import subprocess
from pathlib import Path
from typing import Optional

import os as _os
# 인스턴스마다 데이터 자리가 다르다(게스트는 AGENT_HOME 을 따로 받는다).
import paths as _paths
AGENT = _paths.HOME
INDEX = AGENT / "state" / "logins.json"   # 서비스 -> 계정 이름만 (비밀번호 없음)


def _index_load():
    if INDEX.exists():
        try:
            return json.loads(INDEX.read_text())
        except Exception:
            return {}
    return {}


def _index_save(d):
    INDEX.parent.mkdir(parents=True, exist_ok=True)
    INDEX.write_text(json.dumps(d, ensure_ascii=False, indent=2))
    INDEX.chmod(0o600)

import os as _os
# 게스트는 주인 키체인 항목에 닿지 않도록 접두어를 따로 쓴다.
SERVICE_PREFIX = _os.environ.get("AGENT_KEY_PREFIX") or "macmini-agent:"


def _run(args, stdin_data=None, timeout=20):
    p = subprocess.run(
        args,
        input=stdin_data,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return p


def _batch(commands: list, timeout=20):
    """security -i 배치 모드로 실행한다.

    이 방식만 launchd/GUI 세션에서 비밀번호가 실제로 저장된다.
    (파이프로 add-generic-password 에 stdin 을 주면 빈 값이 저장된다.)
    비밀번호는 프로세스 인자에 남지 않는다.
    """
    return _run(["/usr/bin/security", "-i"],
                stdin_data="\n".join(commands) + "\n", timeout=timeout)


def _q(v: str) -> str:
    r"""security -i 배치 모드에 넣을 값을 안전하게 감싼다.

    감싸지 않으면 공백에서 값이 잘리고, 따옴표·$·백틱이 섞이면 다른 값이 저장된다
    (2026-12-03 실측: `a"b$c`d` 가 1글자만 저장됐다).

    security -i 의 인용 규칙은 셸과 비슷하지만 홑따옴표 안에서 따옴표를 끊는
    '\'' 방식은 통하지 않는다(rc=2). 큰따옴표로 감싸고 \ " $ ` 만 이스케이프하는
    쪽이 공백·따옴표·역슬래시·$·백틱·한글을 모두 정확히 저장한다(실측 확인).
    """
    v = str(v).replace("\\", "\\\\").replace('"', '\\"')
    v = v.replace("$", "\\$").replace("`", "\\`")
    return '"' + v + '"'


def _unhex(v: str) -> str:
    """security -i 는 비ASCII 값을 16진수 문자열로 돌려준다.

    예: '한글비번!@#' → 'ed959ceab880ebb984ebb288214023'
    그대로 쓰면 로그인에 엉뚱한 값이 들어가므로 되돌린다.
    """
    v = (v or "").strip()
    if len(v) >= 4 and len(v) % 2 == 0:
        try:
            if all(c in "0123456789abcdefABCDEF" for c in v):
                return bytes.fromhex(v).decode("utf-8")
        except Exception:
            pass
    return v


def save(service: str, account: str, password: str) -> bool:
    """키체인에 저장하거나 갱신한다."""
    if not service or not account or not password:
        return False
    svc = SERVICE_PREFIX + service
    _batch([f"delete-generic-password -s {svc} -a {account}"])
    p = _batch([f"add-generic-password -s {svc} -a {account} -w {_q(password)}"])
    chk = _batch([f"find-generic-password -s {svc} -w"])
    got = _unhex(chk.stdout)
    ok = (p.returncode == 0 and chk.returncode == 0 and got == password)
    if ok:
        idx = _index_load()
        idx[service] = account
        _index_save(idx)
        return True
    _batch([f"delete-generic-password -s {svc}"])
    return False


def get(service: str, account: Optional[str] = None) -> Optional[tuple]:
    """(계정, 비밀번호) 를 돌려준다. 실패하면 None. 값을 출력하지 말 것."""
    svc = SERVICE_PREFIX + service
    cmd = f"find-generic-password -s {svc} -w"
    if account:
        cmd += f" -a {account}"
    p = _batch([cmd])
    if p.returncode != 0:
        return None
    pw = _unhex(p.stdout)
    if not pw:
        return None
    # 계정명 따로 조회
    acct = account
    if not acct:
        acct = _index_load().get(service, "")
    return (acct or "", pw)


def exists(service: str) -> bool:
    return get(service) is not None


def list_services() -> list:
    """저장된 서비스 이름과 계정만 돌려준다(비밀번호 없음)."""
    out = []
    for svc, acct in _index_load().items():
        if exists(svc):
            out.append({"service": svc, "account": acct})
    return out


def delete(service: str, account: Optional[str] = None) -> bool:
    svc = SERVICE_PREFIX + service
    args = ["/usr/bin/security", "delete-generic-password", "-s", svc]
    if account and account != "Identity Root":
        args += ["-a", account]
    ok = _run(args).returncode == 0
    if ok:
        idx = _index_load()
        idx.pop(service, None)
        _index_save(idx)
    return ok
