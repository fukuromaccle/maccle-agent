"""mctl media — gemini-api CLI 로 이미지 생성·파일 분석을 한다.

왜 필요한가: 이미지나 PDF·오디오를 메인 대화 히스토리에 통째로 올리면
그 뒤 모든 스텝의 입력 토큰이 같이 늘어난다. 여기서는 stateless 로
한 번 돌리고 **짧은 텍스트(또는 파일 경로)만** 돌려준다.

보안 (2026-12-09)
  · GEMINI_API_KEY 는 subprocess 의 env 로만 넘긴다. argv·로그에 남기지 않는다.
  · 입력 파일은 ~/agent/inbox/ · ~/agent/out/ 하위만 허용한다.
  · 셸을 쓰지 않는다(shell=False). argv 리스트로만 실행한다.
  · 반환은 3,500자 상한(mctl 쪽에서 한 번 더 자른다).
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

HOME = Path.home()
AGENT = HOME / "agent"
BIN = AGENT / "bin" / "gemini-api"
OUT = AGENT / "out"
INBOX = AGENT / "inbox"
SECRET = AGENT / "secrets" / "gemini.key"

ALLOW_ROOTS = (OUT, INBOX)
MAX_TEXT = 3000


def available() -> tuple[bool, str]:
    if not BIN.exists():
        return False, "gemini-api 가 없다: %s" % BIN
    if not SECRET.exists():
        return False, "gemini-api 키 파일이 없다: %s" % SECRET
    return True, ""


def _env():
    """키를 환경변수로만 넘긴다. argv 에는 절대 넣지 않는다."""
    import os
    e = dict(os.environ)
    try:
        e["GEMINI_API_KEY"] = SECRET.read_text(encoding="utf-8").strip()
    except Exception:
        pass
    # 프록시 등 불필요한 상속을 줄인다
    e.pop("PYTHONPATH", None)
    return e


def _run(argv, timeout=180):
    try:
        p = subprocess.run([str(BIN)] + argv, capture_output=True, text=True,
                           timeout=timeout, env=_env(), stdin=subprocess.DEVNULL)
        return p.returncode, (p.stdout or ""), (p.stderr or "")
    except subprocess.TimeoutExpired:
        return -1, "", "시간 초과(%d초)" % timeout
    except Exception as e:
        return -2, "", "%s: %s" % (type(e).__name__, e)


def _safe_path(raw: str) -> tuple[Path | None, str]:
    """~/agent/out · ~/agent/inbox 하위만 허용한다."""
    if not raw:
        return None, "경로가 비어 있다"
    s = raw.strip().strip("'\"")
    if ".." in s:
        return None, "거부: '..' 가 들어간 경로는 안 된다"
    p = Path(s).expanduser()
    try:
        p = p.resolve()
    except Exception:
        return None, "경로를 해석하지 못했다"
    for root in ALLOW_ROOTS:
        try:
            p.relative_to(root.resolve())
            if not p.exists():
                return None, "파일이 없다: %s" % p
            return p, ""
        except ValueError:
            continue
    return None, "거부: %s 아래 경로만 다룬다" % (" 또는 ".join(str(r) for r in ALLOW_ROOTS))


# gemini-nano-banana-3 공식 가격표(2026-12-09 확인): 이미지 출력은 토큰 과금이다.
# CLI 의 --output-format json 에는 usage 가 오지 않아, 해상도로 토큰을 정한다.
IMG_OUT_TOKENS = {1120: "1K", 1680: "2K", 3780: "4K", 11340: "8K"}
IMG_TOKENS_BY_SIZE = {"1K": 1120, "2K": 1680, "4K": 3780, "8K": 11340}


def _log_usage(model: str, usage: dict, action: str):
    """gemini-api 가 돌려준 usage 를 token_usage.jsonl 에 남긴다.

    mctl 은 agent.gemini_call() 을 거치지 않으므로, 여기서 직접 남기지 않으면
    이미지 생성·PDF 분석에 쓴 유료 비용이 설정 탭 토큰 카드에서 빠진다.
    실패해도 본 작업은 막지 않는다(telemetry 와 같은 원칙).
    """
    try:
        import sys as _sys
        app = str(Path(__file__).resolve().parent)
        if app not in _sys.path:
            _sys.path.insert(0, app)
        import telemetry
        prompt = usage.get("prompt_tokens")
        out = usage.get("output_tokens")
        thoughts = usage.get("thoughts_tokens")
        rec = {
            "ts": __import__("time").time(),
            "is_local": False,
            "model": model,
            "caller": "mctl",
            "job_id": None,
            "step": None,
            "prompt": prompt,
            "cached": None,
            "out": out,
            "thoughts": thoughts,
            "cost_usd": telemetry._price(model, prompt, None, out, thoughts),
            "via": "gemini-api:" + (action or ""),
        }
        telemetry._append(rec)
    except Exception:
        pass


def _scrub(s: str) -> str:
    """혹시 새어 나온 키 모양을 지운다."""
    s = re.sub(r"AIza[0-9A-Za-z_\-]{20,}", "<KEY>", s)
    s = re.sub(r"AQ[0-9A-Za-z_\-]{15,}", "<KEY>", s)
    return s


def _split_flags(args):
    """['"prompt words"', '--in', 'path'] → (prompt, flags dict)"""
    prompt_parts, flags = [], {}
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("--in", "-i", "--input"):
            if i + 1 < len(args):
                flags["in"] = args[i + 1]
                i += 2
                continue
        elif a.startswith("--in="):
            flags["in"] = a.split("=", 1)[1]
            i += 1
            continue
        elif a in ("--size", "--image-size"):
            if i + 1 < len(args):
                flags["image_size"] = args[i + 1]
                i += 2
                continue
        elif a.startswith("--image-size="):
            flags["image_size"] = a.split("=", 1)[1]
            i += 1
            continue
        elif a in ("--aspect", "--aspect-ratio"):
            if i + 1 < len(args):
                flags["aspect"] = args[i + 1]
                i += 2
                continue
        elif a.startswith("--aspect"):
            flags["aspect"] = a.split("=", 1)[1]
            i += 1
            continue
        prompt_parts.append(a)
        i += 1
    return " ".join(prompt_parts).strip().strip("'\""), flags


def image(prompt: str, flags: dict) -> str:
    ok, why = available()
    if not ok:
        return "쓸 수 없다: " + why
    if not prompt:
        return "프롬프트가 비어 있다. 예: media image \"빨간 사과 일러스트\""
    OUT.mkdir(parents=True, exist_ok=True)
    # 파일명은 시각 기반. 확장자는 CLI 가 실제 형식으로 알려 준다.
    import time
    stem = "mctl-%s" % time.strftime("%m%d-%H%M%S")
    target = OUT / (stem + ".png")
    argv = ["image", prompt, "--out", str(target),
            "--output-format", "json"]
    src = flags.get("in")
    if src:
        sp, err = _safe_path(src)
        if not sp:
            return err
        argv += ["-i", str(sp)]
    if flags.get("image_size"):
        sz = flags["image_size"].upper()
        if sz not in IMG_TOKENS_BY_SIZE:
            return "image-size 는 1K·2K·4K·8K 중 하나여야 한다"
        argv += ["--image-size", sz]
    if flags.get("aspect"):
        ar = flags["aspect"]
        if not re.fullmatch(r"\d{1,2}:\d{1,2}", ar):
            return "aspect 는 '1:1' 같은 꼴이어야 한다"
        argv += ["--aspect-ratio", ar]

    code, out, err = _run(argv)
    out, err = _scrub(out), _scrub(err)
    if code != 0:
        return "이미지 생성 실패(code %d): %s" % (code, (err or out).strip()[:600])

    # json 출력이면 usage·파일 경로가 구조로 온다. 아니면 옛 방식으로 집는다.
    made = None
    try:
        j = json.loads(out.strip().splitlines()[-1]) if out.strip() else {}
    except Exception:
        j = {}
    if isinstance(j, dict):
        _u = dict(j.get("usage") or {})
        if not _u:
            # CLI json 에 usage 가 없다 → 해상도로 출력 토큰을 정한다.
            size = (flags.get("image_size") or "1K").upper()
            tok = IMG_TOKENS_BY_SIZE.get(size, 1120)
            _u = {"output_tokens": tok}
        _log_usage(j.get("model") or "gemini-nano-banana-3", _u, "image")
        for key in ("files", "outputs", "paths"):
            v = j.get(key)
            if isinstance(v, list) and v:
                cand = Path(str(v[0]))
                if cand.exists():
                    made = cand
                    break
        if not made and j.get("path"):
            cand = Path(str(j["path"]))
            if cand.exists():
                made = cand
    m = re.search(r"Wrote image to (\S+)", out)
    if not made and m:
        made = Path(m.group(1))
    if not made or not made.exists():
        cands = sorted(OUT.glob(stem + "*"))
        made = cands[0] if cands else None
    if not made or not made.exists():
        return "생성은 됐다고 하는데 파일을 찾지 못했다:\n" + out.strip()[:500]

    size = made.stat().st_size
    return ("이미지 생성 완료: %s (%d bytes)\n[[file:%s|%s]]"
            % (made.name, size, made.name, prompt[:60]))


def analyze(path: str, question: str) -> str:
    ok, why = available()
    if not ok:
        return "쓸 수 없다: " + why
    p, err = _safe_path(path)
    if not p:
        return err
    q = (question or "").strip() or "이 파일의 핵심 내용을 한국어로 간단히 정리해라."
    code, out, errr = _run(["analyze", "-i", str(p), q,
                            "--output-format", "json"], timeout=240)
    out, errr = _scrub(out), _scrub(errr)
    if code != 0:
        return "분석 실패(code %d): %s" % (code, (errr or out).strip()[:600])
    text = out.strip()
    try:
        j = json.loads(text)
        if isinstance(j, dict):
            _log_usage(j.get("model") or "gemini-4-neon", j.get("usage") or {}, "analyze")
            if j.get("text"):
                text = j["text"]
    except Exception:
        pass
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT] + "\n… (잘림)"
    return "파일 분석 결과 (%s):\n%s" % (p.name, text)


def run(action: str, args: list[str]) -> str:
    a = (action or "").strip().lower()
    if a == "image":
        prompt, flags = _split_flags(args)
        return image(prompt, flags)
    if a == "analyze":
        if not args:
            return "쓸 파일 경로를 줘라. 예: media analyze ~/agent/inbox/a.pdf \"핵심 요약\""
        path = args[0]
        q = " ".join(args[1:]).strip().strip("'\"")
        return analyze(path, q)
    if a in ("help", ""):
        return ("media — gemini-api 로 이미지 생성·파일 분석\n"
                "  media image \"<프롬프트>\" [--in <이미지경로>] [--aspect 1:1]\n"
                "  media analyze <파일경로> \"<질문>\"\n"
                "입력 파일은 ~/agent/inbox · ~/agent/out 하위만 된다.")
    return "모르는 media 동작: %s (image|analyze)" % action
