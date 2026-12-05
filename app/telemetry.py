"""토큰 사용량 기록.

Gemini 응답의 usageMetadata 와 로컬(ollama) 호출의 토큰 수를
~/agent/logs/token_usage.jsonl 에 한 줄씩 남긴다.
여기서 실패해도 본 작업은 절대 막지 않는다(모든 예외를 삼킨다).
"""
import json
import time
from pathlib import Path

import paths as _paths

LOG = _paths.HOME / "logs" / "token_usage.jsonl"

# 대략적인 단가(USD / 1M tokens). 정확한 청구가 아니라 상대 비교용.
PRICE = {
    "gemini-3.8-flash": {"in": 0.30, "cached": 0.075, "out": 2.50},
    "gemini-3.5-flash-lite": {"in": 0.10, "cached": 0.025, "out": 0.40},
}


def _price(model, prompt, cached, out):
    p = PRICE.get(model or "")
    if not p:
        return None
    fresh = max(0, (prompt or 0) - (cached or 0))
    return (fresh * p["in"] + (cached or 0) * p["cached"] +
            (out or 0) * p["out"]) / 1_000_000.0


def log_gemini(resp, model, caller="", job_id=None, step=None):
    """Gemini 응답(dict)에서 토큰 사용량을 뽑아 기록한다."""
    try:
        um = (resp or {}).get("usageMetadata") or {}
        prompt = um.get("promptTokenCount")
        cached = um.get("cachedContentTokenCount")
        out = um.get("candidatesTokenCount")
        thoughts = um.get("thoughtsTokenCount")
        rec = {
            "ts": time.time(),
            "is_local": False,
            "model": model,
            "caller": caller,
            "job_id": job_id,
            "step": step,
            "prompt": prompt,
            "cached": cached,
            "out": out,
            "thoughts": thoughts,
            "cost_usd": _price(model, prompt, cached, out),
        }
        _append(rec)
    except Exception:
        pass


def log_local(resp, model, caller="", job_id=None, step=None):
    """ollama 응답(dict)에서 토큰 사용량을 뽑아 기록한다."""
    try:
        prompt = resp.get("prompt_eval_count")
        out = resp.get("eval_count")
        rec = {
            "ts": time.time(),
            "is_local": True,
            "model": model,
            "caller": caller,
            "job_id": job_id,
            "step": step,
            "prompt": prompt,
            "cached": None,
            "out": out,
            "thoughts": None,
            "cost_usd": 0.0,
        }
        _append(rec)
    except Exception:
        pass


def _append(rec):
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass
