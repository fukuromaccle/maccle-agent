#!/usr/bin/env python3
"""그림 만들기 — Gemini 이미지 생성 API.

에이전트가 make_image 도구로 부른다. 만든 파일은 ~/agent/out/ 에 두고
경로를 돌려준다(웹 콘솔이 파일 카드로 붙인다).

키는 ~/agent/secrets/gemini.key 를 쓴다(설정 탭에서 넣는 그 키).
"""
import base64
import os
import re
import time
from pathlib import Path

import httpx

import paths as _paths
AGENT = _paths.HOME
SECRETS = AGENT / "secrets"
OUT = AGENT / "library"  # 만든 그림은 보관함 폴더에 둔다
OUT.mkdir(parents=True, exist_ok=True)

BASE = "https://generativelanguage.googleapis.com/v1beta/models"

# 이미지 생성이 되는 모델부터 시도하고, 없으면 다음으로 넘어간다.
IMAGE_MODELS = [
    "gemini-3.8-flash-image",
    "gemini-2.5-flash-image",
    "gemini-2.5-flash-image-preview",
]

SIZES = {
    "square": "1:1",
    "portrait": "3:4",
    "landscape": "4:3",
    "wide": "16:9",
}


def _key():
    p = SECRETS / "gemini.key"
    if not p.exists():
        raise RuntimeError("Gemini 키가 없습니다. 웹 콘솔 설정 탭에서 키를 넣어 주세요.")
    k = p.read_text().strip()
    if not k:
        raise RuntimeError("Gemini 키가 비어 있습니다.")
    return k


def _safe(name):
    base = re.sub(r"[^\w가-힣\-_. ]+", "", name).strip() or "그림"
    return OUT / ("%s_%s.png" % (base[:40], time.strftime("%m%d-%H%M%S")))


def make(prompt, size="square", name="그림"):
    if not (prompt or "").strip():
        raise ValueError("무엇을 그릴지 비어 있습니다.")
    key = _key()
    aspect = SIZES.get((size or "square").lower(), "1:1")
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseModalities": ["IMAGE"],
            "imageConfig": {"aspectRatio": aspect},
        },
    }
    last_err = ""
    with httpx.Client(timeout=120) as c:
        for model in IMAGE_MODELS:
            try:
                r = c.post("%s/%s:generateContent" % (BASE, model),
                           headers={"x-goog-api-key": key,
                                    "Content-Type": "application/json"},
                           json=body)
            except Exception as e:
                last_err = "%s: %s" % (type(e).__name__, e)
                continue
            if r.status_code == 404:
                last_err = "모델 없음: %s" % model
                continue
            if r.status_code != 200:
                last_err = "HTTP %s %s" % (r.status_code, r.text[:200])
                continue
            try:
                data = r.json()
            except Exception:
                last_err = "응답을 읽지 못했습니다"
                continue
            b64 = None
            for cand in data.get("candidates") or []:
                for part in (cand.get("content") or {}).get("parts") or []:
                    inline = part.get("inlineData") or part.get("inline_data")
                    if inline and inline.get("data"):
                        b64 = inline["data"]
                        break
                if b64:
                    break
            if not b64:
                last_err = "그림 데이터가 응답에 없습니다(안전 필터일 수 있습니다)"
                continue
            path = _safe(name)
            path.write_bytes(base64.b64decode(b64))
            return path
    raise RuntimeError(last_err or "그림을 만들지 못했습니다")


if __name__ == "__main__":
    import sys
    print(make(" ".join(sys.argv[1:]) or "a simple test image"))
