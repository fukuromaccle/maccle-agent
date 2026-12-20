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
# 5계층 정비. cached 는 입력가의 25% 로 둔다(기존 관례 유지).
# 출력(out)은 thoughts 를 포함한 값으로 계산한다(아래 _price 참고).
PRICE = {
    # nano 계층
    "gemini-2.5-flash-lite": {"in": 0.10, "cached": 0.025, "out": 0.40},
    "gemini-3.5-flash-lite": {"in": 0.30, "cached": 0.075, "out": 2.50},
    "gemini-flash-lite-latest": {"in": 0.30, "cached": 0.075, "out": 2.50},
    # lite 계층
    "gemini-3.1-flash-lite": {"in": 0.25, "cached": 0.0625, "out": 1.50},
    "gemini-3.1-flash-lite-preview": {"in": 0.25, "cached": 0.0625, "out": 1.50},
    # main 계층
    "gemini-3-flash-preview": {"in": 0.50, "cached": 0.125, "out": 3.00},
    "gemini-3.6-flash": {"in": 0.75, "cached": 0.1875, "out": 3.75},
    "gemini-3.7-flash": {"in": 0.75, "cached": 0.1875, "out": 3.75},
    "gemini-3.8-flash": {"in": 0.75, "cached": 0.1875, "out": 3.75},
    "gemini-flash-latest": {"in": 0.75, "cached": 0.1875, "out": 3.75},
    "gemini-3.5-flash": {"in": 0.75, "cached": 0.1875, "out": 3.75},
    # pro 계층
    "gemini-4-hydrogen": {"in": 1.50, "cached": 0.375, "out": 7.50},
    "gemini-3.1-pro-preview": {"in": 2.00, "cached": 0.50, "out": 12.00},
    "gemini-3.1-pro-preview-customtools": {"in": 2.00, "cached": 0.50, "out": 12.00},
    "gemini-4-neon": {"in": 3.00, "cached": 0.75, "out": 15.00},
    "gemini-4-carbon": {"in": 4.00, "cached": 1.00, "out": 20.00},
    # 이미지 모델 (공식 가격표 확인: 입력 $1.50 / 이미지 출력 $30.00 per 1M)
    # 1K=1,120토큰($0.0336) · 2K=1,680($0.0504) · 4K=3,780($0.113) · 8K=11,340($0.3402)
    "gemini-nano-banana-3": {"in": 1.50, "cached": 1.50, "out": 30.00},
    "gemini-nano-banana-2.1": {"in": 1.50, "cached": 1.50, "out": 30.00},
    "gemini-3.1-flash-image": {"in": 1.50, "cached": 1.50, "out": 30.00},
    # 무료(로컬·gemma)
    "gemma-4-31b-it": {"in": 0.0, "cached": 0.0, "out": 0.0},
    "gemma-4-26b-a4b-it": {"in": 0.0, "cached": 0.0, "out": 0.0},
    "gemma4:26b-a4b-it-qat": {"in": 0.0, "cached": 0.0, "out": 0.0},
    "qwen4-35b-a3b:iq3_xxs": {"in": 0.0, "cached": 0.0, "out": 0.0},
}


def _price(model, prompt, cached, out, thoughts=0):
    p = PRICE.get(model or "")
    if p is None:
        # 이름이 길이 붙은 변형(-preview-05-2026 등)도 같은 단가로 본다.
        for k in sorted(PRICE, key=len, reverse=True):
            if model and model.startswith(k):
                p = PRICE[k]
                break
    if not p:
        return None
    fresh = max(0, (prompt or 0) - (cached or 0))
    # 출력 단가는 out + thoughts 합산에 적용한다(생각 토큰도 과금된다).
    billable_out = (out or 0) + (thoughts or 0)
    return (fresh * p["in"] + (cached or 0) * p["cached"] +
            billable_out * p["out"]) / 1_000_000.0


def log_gemini(resp, model, caller="", job_id=None, step=None,
               route_tier=None, route_reason=None):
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
            "cost_usd": _price(model, prompt, cached, out, thoughts),
        }
        # 어떤 규칙으로 이 계층이 골라졌는지 남긴다(나중에 추적).
        if route_tier:
            rec["route_tier"] = route_tier
        if route_reason:
            rec["route_reason"] = route_reason
        _append(rec)
    except Exception:
        pass


def log_local(resp, model, caller="", job_id=None, step=None,
              route_tier=None, route_reason=None):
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
        if route_tier:
            rec["route_tier"] = route_tier
        if route_reason:
            rec["route_reason"] = route_reason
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
