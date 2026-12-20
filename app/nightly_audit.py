#!/usr/bin/env python3
"""nightly_audit.py — 밤새 맥클을 '사용자 관점'에서 감사한다.

목적: 쓰다 보면 보이는 어설픈 동작·버그를 사람 없이 찾아 다음 날 고칠 수 있게 한다.
설계 원칙:
  1) 사실만 모은다. 추측한 버그를 보고하지 않는다.
  2) 실제 대화 기록·실패 기록을 근거로 삼는다.
  3) 모델이 없어도 동작한다(정적 점검만으로도 의미가 있다).
  4) 결과는 ~/agent/audit/<날짜>.md 에 남기고, 아침 보고에 요약이 들어간다.

점검 항목:
  A. 최근 24시간 대화에서 '사용자가 봤을 문제' — 오류 문구·스택트레이스·단계 한도·재시도
  B. 실패한 작업 — queue.out.log 의 Traceback, TargetClosedError, Timeout
  C. 예약이 실제로 돌았는지 (due 였는데 done 마커/실행 기록이 없는 것)
  D. 설정 정합성 — engine.json 의 모델이 실제 설치돼 있는지, 키가 있는지
  E. 쌓이는 것 — 로그·스크린샷·상태 파일 증가
  F. 대화 품질 신호 — 같은 실패가 반복되는지, 답이 비어 있는지
  G. 모델에게 넘길 '고칠 후보' 목록 (근거 인용과 함께)
"""
import datetime
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import paths as _paths

AGENT = _paths.HOME
LOGS = AGENT / "logs"
CHAT = AGENT / "chat" / "messages.jsonl"
AUDIT = AGENT / "audit"
DAY = 86400

# 사용자가 화면에서 보면 '어설프다'고 느낄 표현들
BAD_PATTERNS = [
    (r"Traceback \(most recent call last\)", "스택트레이스가 사용자에게 노출"),
    (r"작업 중 문제가 생겨 멈췄어요", "일반 오류로 작업 중단"),
    (r"TargetClosedError", "브라우저 탭이 닫혀 중단"),
    (r"단계 한도에 걸렸", "단계 한도로 미완"),
    (r"끝까지 확인하지 못했어요", "미완료 종료"),
    (r"ResourceExhausted|429", "API 한도"),
    (r"로그인이 풀려|LOGIN_REQUIRED", "로그인 만료"),
    (r"이해하지 못했|모르겠습니다", "질문 미이해"),
]


def load_msgs(hours=24):
    if not CHAT.exists():
        return []
    since = time.time() - hours * 3600
    out = []
    for line in CHAT.read_text(errors="ignore").splitlines():
        try:
            d = json.loads(line)
        except Exception:
            continue
        if (d.get("ts") or 0) >= since:
            out.append(d)
    return out


def _fp(text):
    """같은 문제를 매일 다시 보고하지 않기 위한 지문."""
    import hashlib
    norm = re.sub(r"\s+", " ", text or "").strip()[:120]
    return hashlib.md5(norm.encode("utf-8", "ignore")).hexdigest()[:12]


def _audit_seen(days=7):
    """지난 감사에서 이미 보고한 문제 지문 모음."""
    seen = set()
    try:
        for f in sorted(AUDIT.glob("*.md"))[-days:]:
            if f.name == datetime.date.today().isoformat() + ".md":
                continue
            for line in f.read_text(errors="ignore").splitlines():
                mm = re.search(r"`(.+?)`?\s*$", line)
                if line.startswith("- [") and "`" in line:
                    body = line.split("`", 1)[1].rstrip("`").strip()
                    seen.add(_fp(body))
    except Exception:
        pass
    return seen


def audit_chat(msgs):
    """사용자가 실제로 본 문제를 찾는다."""
    hits = []
    seen = _audit_seen()
    for m in msgs:
        if m.get("role") != "assistant":
            continue
        # 아침 보고·감사 요약은 '내가 쓴 보고'다. 이걸 다시 문제로 세면
        # 매일 자기 보고를 인용한 똑같은 감사가 나간다(신고).
        org = m.get("origin") or ""
        if org in ("아침 보고", "예약"):
            continue
        text = (m.get("text") or "").strip()
        if text.startswith("# 맥클 야간 감사") or text.startswith("좋은 아침이에요"):
            continue
        for pat, why in BAD_PATTERNS:
            if re.search(pat, text, re.I):
                snip = text[:160].replace("\n", " ")
                if _fp(snip) in seen:
                    continue
                hits.append({
                    "when": time.strftime("%m-%d %H:%M", time.localtime(m.get("ts", 0))),
                    "why": why,
                    "snippet": snip,
                })
                break
    # 빈 답
    empties = [m for m in msgs if m.get("role") == "assistant"
               and len((m.get("text") or "").strip()) < 3 and not m.get("done") is False]
    return hits, len(empties)


def audit_logs():
    """로그에서 실패를 센다."""
    res = {}
    q = LOGS / "queue.out.log"
    if q.exists():
        txt = q.read_text(errors="ignore")[-200000:]
        res["tracebacks"] = txt.count("Traceback (most recent call last)")
        res["target_closed"] = txt.count("TargetClosedError")
        res["job_fail"] = len(re.findall(r"작업 끝 .*실패", txt))
    tg = LOGS / "telegram.log"
    if tg.exists():
        txt = tg.read_text(errors="ignore")[-100000:]
        res["telegram_conn_err"] = txt.count("ConnectError")
    return res


def audit_schedules():
    """예약이 실제로 돌았는지 본다. due 였는데 흔적이 없는 것을 찾는다."""
    sched = AGENT / "schedules"
    done = AGENT / "done"
    problems = []
    now = datetime.datetime.now()
    if not sched.exists():
        return problems
    for f in sorted(sched.glob("*.json")):
        try:
            j = json.loads(f.read_text())
        except Exception:
            continue
        if not j.get("enabled"):
            continue
        once = j.get("once")
        if once:
            try:
                when = datetime.datetime.fromisoformat(once)
            except Exception:
                continue
            if when < now - datetime.timedelta(hours=2):
                # 실행됐어야 하는데 last_run 이 없으면 문제
                if not j.get("last_run"):
                    problems.append(f"{j.get('id')} '{j.get('title','')[:25]}' — 예정 {once} 인데 실행 기록 없음")
    return problems


def audit_engine():
    """설정이 실제 환경과 맞는지."""
    issues = []
    eng = AGENT / "state" / "engine.json"
    if eng.exists():
        try:
            e = json.loads(eng.read_text())
        except Exception as ex:
            return [f"engine.json 파싱 실패: {ex}"]
        mode = (e.get("mode") or "").lower()
        if mode == "local":
            model = e.get("model") or ""
            try:
                import shutil as _sh
                _oll = (_sh.which("ollama")
                        or ("/opt/homebrew/bin/ollama"
                            if os.path.exists("/opt/homebrew/bin/ollama") else None))
                if not _oll:
                    issues.append("ollama 실행 파일을 찾지 못함(설치 확인 필요)")
                else:
                    r = subprocess.run([_oll, "list"], capture_output=True, text=True, timeout=20)
                    if model and model.split(":")[0] not in r.stdout:
                        issues.append(f"로컬 모드인데 모델 '{model}' 이 ollama 에 없음")
            except Exception as ex:
                issues.append(f"ollama 확인 실패: {ex}")
    # Gemini 키
    keyf = AGENT / "agent" / "secrets" / "gemini.key"
    if not keyf.exists():
        alt = Path.home() / "agent" / "secrets" / "gemini.key"
        if not alt.exists():
            issues.append("gemini.key 없음(API 모드면 치명적)")
    return issues


def audit_growth():
    """쌓이기만 하는 것."""
    out = []
    for name, pat in [("shots", "*.png"), ("done", "*.json"), ("state/job", "job-*.json")]:
        d = AGENT / name if name != "state/job" else AGENT / "state"
        if not d.exists():
            continue
        n = len(list(d.glob(pat)))
        out.append(f"{name}: {n}개")
    try:
        du = subprocess.run(["du", "-sh", str(AGENT / "logs"), str(AGENT / "shots")],
                            capture_output=True, text=True, timeout=20)
        out.append(du.stdout.strip().replace("\n", " · "))
    except Exception:
        pass
    return out


def ask_model(candidates):
    """고칠 후보를 모델에게 넘겨 우선순위와 원인 가설을 받는다(가능하면)."""
    keyf = Path.home() / "agent" / "secrets" / "gemini.key"
    if not keyf.exists():
        return None
    try:
        key = keyf.read_text().strip()
        import httpx
        prompt = (
            "너는 개인용 AI 비서 서비스의 야간 코드 감사자다. 아래는 오늘 실제로 관측된 문제 목록이다.\n"
            "각 항목에 대해 (1) 사용자가 느꼈을 불편 (2) 가장 가능성 높은 원인 (3) 고치는 방법 한 줄 "
            "을 적고, 전체를 우선순위 순으로 정렬해라. 관측되지 않은 문제를 지어내지 마라.\n\n"
            + json.dumps(candidates, ensure_ascii=False, indent=1)
        )
        r = httpx.post(
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent",
            params={"key": key},
            json={"contents": [{"parts": [{"text": prompt}]}],
                  "generationConfig": {"temperature": 0.2, "maxOutputTokens": 1500}},
            timeout=90)
        if r.status_code == 200:
            d = r.json()
            return d["candidates"][0]["content"]["parts"][0].get("text", "")
    except Exception as ex:
        return f"(모델 분석 생략: {type(ex).__name__})"
    return None



def _prune_old_files(days=30):
    """오래된 작업 산출물(events-*.jsonl · done/*.json · out 의 결과 파일)을 지운다.
    대화 기록·기억·예약은 건드리지 않는다."""
    cutoff = time.time() - days * 86400
    removed = 0
    for d, globs in ((AGENT / "out", ("events-*.jsonl", "result-*.txt")),
                     (AGENT / "done", ("*.json",))):
        try:
            for pat in globs:
                for f in d.glob(pat):
                    try:
                        if f.stat().st_mtime < cutoff:
                            f.unlink(missing_ok=True)
                            removed += 1
                    except Exception:
                        pass
        except Exception:
            pass
    return removed

def main():
    msgs = load_msgs(24)
    hits, empties = audit_chat(msgs)
    logs = audit_logs()
    sched_problems = audit_schedules()
    engine_issues = audit_engine()
    growth = audit_growth()

    lines = [f"# 맥클 야간 감사 {datetime.datetime.now():%Y-%m-%d %H:%M}", ""]
    lines.append(f"## A. 사용자가 본 문제 ({len(hits)}건, 지난 감사에서 이미 보고한 건 제외)")
    if hits:
        for h in hits[:15]:
            lines.append(f"- [{h['when']}] {h['why']} — `{h['snippet']}`")
    else:
        lines.append("- 없음")
    if empties:
        lines.append(f"- 빈 답 {empties}건")
    lines.append("")
    lines.append("## B. 로그 실패")
    for k, v in logs.items():
        lines.append(f"- {k}: {v}")
    lines.append("")
    lines.append("## C. 예약 미실행 의심")
    lines += [f"- {p}" for p in sched_problems] or ["- 없음"]
    lines.append("")
    lines.append("## D. 설정 정합성")
    lines += [f"- {i}" for i in engine_issues] or ["- 이상 없음"]
    lines.append("")
    lines.append("## E. 쌓이는 것")
    lines += [f"- {g}" for g in growth]
    lines.append("")
    # ── 도구 호출 감사·정책 요약 (OpenBot 이식) ──
    try:
        sys_path_ok = False
        try:
            import audit as _audit
            sys_path_ok = True
        except Exception:
            pass
        if sys_path_ok:
            c = _audit.counts()
            lines.append("## E2. 도구 호출 감사 (오늘)")
            lines.append(f"- allow {c.get('allow', 0)} · deny {c.get('deny', 0)} · error {c.get('error', 0)}")
            _kc = _audit.kind_counts() if hasattr(_audit, "kind_counts") else {}
            if _kc:
                lines.append(f"- 읽기 {_kc.get('read', 0)} · 쓰기 {_kc.get('write', 0)}")
            denies = [r for r in _audit.tail(2000) if r.get("decision") == "deny"]
            for r in denies[:8]:
                lines.append(f"- 거부 {r.get('ts','')[11:]} {r.get('tool')} ({r.get('rule','')})")
            if not denies:
                lines.append("- 거부 없음")
            lines.append("")
            try:
                import activity as _audit_act
                _ac = _audit_act.counts()
                if _ac:
                    lines.append("## E3. 작업 활동 (오늘)")
                    lines.append("- " + " · ".join(f"{k} {v}" for k, v in sorted(_ac.items())))
                    _bad = [r for r in _audit_act.tail(500) if r.get("status") in ("failed", "cancelled")]
                    for r in _bad[:6]:
                        lines.append(f"- {r.get('status')} {r.get('ts','')[11:16]} {(r.get('title') or r.get('goal') or r.get('job',''))[:50]}")
                    lines.append("")
            except Exception:
                pass
    except Exception:
        pass

    # 고칠 후보 (근거 있는 것만)
    cands = []
    for h in hits:
        cands.append({"증상": h["why"], "시각": h["when"], "인용": h["snippet"]})
    if logs.get("tracebacks"):
        cands.append({"증상": f"로그에 Traceback {logs['tracebacks']}회", "위치": "logs/queue.out.log"})
    for p in sched_problems:
        cands.append({"증상": "예약 미실행", "상세": p})
    for i in engine_issues:
        cands.append({"증상": "설정 불일치", "상세": i})

    if cands:
        analysis = ask_model(cands)
        if analysis:
            lines.append("## F. 모델 분석 (우선순위 제안)")
            lines.append(analysis.strip())
            lines.append("")

    AUDIT.mkdir(parents=True, exist_ok=True)
    out = AUDIT / f"{datetime.date.today().isoformat()}.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    print(f"\n저장: {out}")

    # ── 보존: 감사 로그 30일 · 오래된 작업 산출물 정리 (OpenBot retention 차용,) ──
    try:
        import audit as _audit2
        _audit2.prune(30)
    except Exception:
        pass
    try:
        _prune_old_files()
    except Exception:
        pass
    try:
        import activity as _act2
        _act2.prune(30)
    except Exception:
        pass

    # 아침 보고에 붙일 한 줄 요약
    summary = AGENT / "state" / "audit_summary.txt"
    n = len(cands)
    summary.write_text(
        f"야간 감사: 고칠 후보 {n}건 (사용자 노출 문제 {len(hits)} · 로그 실패 {logs.get('tracebacks',0)} · "
        f"예약 의심 {len(sched_problems)} · 설정 {len(engine_issues)})", encoding="utf-8")


if __name__ == "__main__":
    main()
