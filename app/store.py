#!/usr/bin/env python3
"""대화·기억 저장소. 파일로만 저장하고 지우지 않는다(사용자가 지울 때만)."""
import json
import time
from pathlib import Path

import os as _os
# 인스턴스마다 데이터 자리가 다르다(게스트는 AGENT_HOME 을 따로 받는다).
import paths as _paths
AGENT = _paths.HOME
CHAT = AGENT / "chat"
MEM = AGENT / "memory"
MSG = CHAT / "messages.jsonl"
SIDE = CHAT / "sidechats.json"      # 사이드 채팅 목록
MAIN = "main"                        # 기본 채팅의 스레드 이름
MEMFILE = MEM / "MEMORY.md"
PERSONA = MEM / "persona.md"

for d in (CHAT, MEM):
    d.mkdir(parents=True, exist_ok=True)


def ensure_files():
    if not MEMFILE.exists():
        MEMFILE.write_text("# 맥클 기억\n\n")
    if not PERSONA.exists():
        PERSONA.write_text(
            "너는 사용자의 맥클에서 돌아가는 개인 비서다. 이름은 맥클.\n"
            "따뜻하고 간결하게 존댓말로 말한다. 브라우저로 실제 일을 끝낸다.\n"
        )


def read_messages(limit=200, thread=MAIN, offset=0):
    """한 스레드의 대화만 읽는다. thread 를 주지 않으면 기본 채팅.

    offset 은 '끝에서 몇 개를 건너뛰고 그 앞을 읽을지'다. 화면이 위로
    올릴 때마다 옛 대화를 60개씩 더 받아 가는 데 쓴다.
    """
    ensure_files()
    if not MSG.exists():
        return []
    out = []
    for ln in MSG.read_text().splitlines():
        try:
            d = json.loads(ln)
        except Exception:
            continue
        if (d.get("thread") or MAIN) == thread:
            out.append(d)
    if offset and offset > 0:
        end = len(out) - offset
        if end <= 0:
            return []
        return out[max(0, end - limit):end]
    return out[-limit:]


def last_assistant_tier(thread=MAIN):
    """직전 어시스턴트 답의 (계층, 경과초). 없으면 (None, None).

    모델명에서 계층을 되짚는다. 저장된 route_tier 가 있으면 그것을 먼저 쓴다.
    맥락 상속(짧은 후속 발화가 pro/main 을 물려받는 것)에 쓴다.
    """
    try:
        import config as _cfg
        rows = read_messages(limit=12, thread=thread)
    except Exception:
        return None, None
    for d in reversed(rows):
        if d.get("role") != "assistant":
            continue
        tier = d.get("route_tier")
        if not tier:
            model = (d.get("model") or "")
            if not model:
                return None, None
            # 모델명 → 계층 역매핑(사용자가 계층별 모델을 바꿔도 맞게).
            try:
                for t in ("pro", "main", "lite", "nano", "local"):
                    if model == _cfg.tier(t):
                        tier = t
                        break
            except Exception:
                tier = None
            if not tier:
                # 이름으로 대략 판정(설정이 바뀐 옛 기록 대비).
                if "hydrogen" in model or "pro" in model:
                    tier = "pro"
                elif "flash-lite" in model:
                    tier = "lite"
                elif model.startswith("gemma"):
                    tier = "local"
                else:
                    tier = "main"
        try:
            age = max(0.0, time.time() - float(d.get("ts") or 0))
        except Exception:
            age = None
        return tier, age
    return None, None


def append_message(role, text, thread=MAIN, **extra):
    ensure_files()
    rec = {"role": role, "text": text, "ts": time.time(), "thread": thread, **extra}
    with MSG.open("a") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def clear_messages(thread=MAIN):
    """대화를 비운다. 지우기 전에 사본을 남긴다. 사이드 채팅이면 그 스레드만.

    실수로 눌렀을 때 되살릴 수 있어야 한다(기억은 건드리지 않는다).
    """
    if not MSG.exists():
        return None
    if thread != MAIN:
        # 사이드 채팅은 그 스레드의 줄만 지운다(다른 대화는 그대로)
        keep, drop = [], []
        for ln in MSG.read_text().splitlines():
            try:
                d = json.loads(ln)
            except Exception:
                continue
            (drop if (d.get("thread") or MAIN) == thread else keep).append(d)
        if not drop:
            return None
        try:
            ARC = CHAT / "archive"
            ARC.mkdir(parents=True, exist_ok=True)
            dest = ARC / time.strftime("side-%Y%m%d-%H%M%S.jsonl")
            dest.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in drop) + "\n")
        except Exception:
            dest = None
        MSG.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in keep) + "\n")
        return dest
    try:
        ARC = CHAT / "archive"
        ARC.mkdir(parents=True, exist_ok=True)
        dest = ARC / time.strftime("messages-%Y%m%d-%H%M%S.jsonl")
        dest.write_bytes(MSG.read_bytes())
    except Exception:
        dest = None
    MSG.unlink()
    # 사본은 최근 20개만 남긴다
    try:
        old = sorted((CHAT / "archive").glob("messages-*.jsonl"))
        for f in old[:-20]:
            f.unlink()
    except Exception:
        pass
    return dest


def recent_user_said(text, within=180):
    """방금 같은 말을 사용자 말풍선으로 남겼는지. 중복 방지용."""
    ensure_files()
    if not MSG.exists():
        return False
    now = time.time()
    for ln in MSG.read_text().splitlines()[-60:]:
        try:
            d = json.loads(ln)
        except Exception:
            continue
        if (d.get("role") == "user" and (d.get("text") or "").strip() == text.strip()
                and now - float(d.get("ts") or 0) < within):
            return True
    return False


def ensure_progress_message(job_id, text="생각 중…", title="", thread=MAIN, model="",
                            started=0.0):
    """같은 작업의 진행 말풍선이 이미 있으면 새로 만들지 않는다."""
    ensure_files()
    if MSG.exists():
        for ln in MSG.read_text().splitlines():
            try:
                d = json.loads(ln)
            except Exception:
                continue
            if d.get("job") == job_id and d.get("role") == "assistant" and not d.get("done"):
                return d
    rec = {"role": "assistant", "text": text, "ts": time.time(), "job": job_id,
           "done": False, "thread": thread}
    if started:
        rec["started"] = started
    if title:
        rec["title"] = title
    if model:
        rec["model"] = model
    with MSG.open("a") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def save_steps(job_id, steps):
    """진행 카드에 보인 단계 목록을 저장한다.

    새로고침하면 '무슨 일을 했는지'가 통째로 사라지던 문제를 막는다.
    아주 잦은 호출이므로 같은 내용이면 쓰지 않는다.
    """
    ensure_files()
    if not MSG.exists():
        return
    steps = steps[-40:]
    rows, changed = [], False
    for ln in MSG.read_text().splitlines():
        try:
            d = json.loads(ln)
        except Exception:
            continue
        if d.get("job") == job_id and d.get("role") == "assistant" and not d.get("done"):
            if d.get("steps") != steps:
                d["steps"] = steps
                changed = True
        rows.append(d)
    if changed:
        MSG.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n")


def update_message(job_id, text, nxt="", model="", elapsed=None,
                   route_tier="", route_reason=""):
    """진행 중 말풍선을 최종 답으로 바꾼다. 이어서 할 제안도 함께 남긴다.

    화면을 새로 고쳐도 '이어서 할 만한 것'이 사라지지 않도록 저장한다.
    """
    ensure_files()
    if not MSG.exists():
        return
    rows = []
    for ln in MSG.read_text().splitlines():
        try:
            d = json.loads(ln)
        except Exception:
            continue
        if d.get("job") == job_id and d.get("role") == "assistant":
            d["text"] = text
            d["done"] = True
            if nxt:
                d["next"] = nxt
            if model:
                d["model"] = model
            if elapsed is not None:
                d["elapsed"] = round(float(elapsed), 1)
            if route_tier:
                d["route_tier"] = route_tier
            if route_reason:
                d["route_reason"] = route_reason
        rows.append(d)
    MSG.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n")


def move_progress_to_end(job_id, thread=MAIN):
    """진행 말풍선을 대화 맨 끝으로 옮긴다.

    작업이 도는 중에 사용자가 말을 걸면, 그 말은 진행 말풍선보다 **뒤에** 저장된다.
    그대로 두면 최종 답이 제 질문 위에 앉아 순서가 뒤집힌다(신고).
    진행 말풍선을 맨 끝으로 옮겨 '내 말 → 답' 순서를 지킨다.
    """
    ensure_files()
    if not MSG.exists():
        return False
    rows, moved = [], None
    for ln in MSG.read_text().splitlines():
        try:
            d = json.loads(ln)
        except Exception:
            continue
        if (moved is None and d.get("job") == job_id and d.get("role") == "assistant"
                and not d.get("done") and (d.get("thread") or MAIN) == thread):
            moved = d
            continue
        rows.append(d)
    if moved is None:
        return False
    rows.append(moved)
    MSG.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n")
    return True


def mark_read():
    """안 읽은 자동 결과 표시를 지운다."""
    ensure_files()
    if not MSG.exists():
        return
    rows = []
    for ln in MSG.read_text().splitlines():
        try:
            d = json.loads(ln)
        except Exception:
            continue
        d.pop("unread", None)
        rows.append(d)
    MSG.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n")


SKILLS = AGENT / "skills"
GOALS = AGENT / "goals"


def goals_dir():
    GOALS.mkdir(parents=True, exist_ok=True)
    return GOALS


def read_goals():
    """[{id,title,state,active}]"""
    out = []
    for f in sorted(goals_dir().glob("*.md")):
        body = f.read_text()
        title, state, active = f.stem, "", True
        for ln in body.splitlines():
            low = ln.strip().lower()
            if low.startswith("title:"):
                title = ln.split(":", 1)[1].strip()
            elif low.startswith("state:"):
                state = ln.split(":", 1)[1].strip()
            elif low.startswith("active:"):
                active = ln.split(":", 1)[1].strip().lower() not in ("false", "0", "no")
        notes = []
        for ln in body.splitlines():
            t = ln.strip()
            if t.startswith("- "):
                notes.append(t[2:].strip())
        out.append({"id": f.stem, "title": title, "state": state,
                    "active": active, "notes": notes[-6:]})
    return out


def write_goal(gid, title, state, active=True, body=""):
    safe = "".join(ch for ch in gid if ch.isalnum() or ch in "-_") or "goal"
    txt = f"title: {title}\nstate: {state}\nactive: {str(active).lower()}\n\n{body}"
    (goals_dir() / f"{safe}.md").write_text(txt)
    return safe


def add_goal_note(gid, text):
    """목표 파일 끝에 진행 기록 한 줄을 남긴다."""
    p = goals_dir() / f"{gid}.md"
    if not p.exists() or not text.strip():
        return False
    stamp = time.strftime("%Y-%m-%d %H:%M")
    with p.open("a") as f:
        f.write(f"- {stamp}  {text.strip()[:300]}\n")
    return True


def read_goal(gid):
    p = goals_dir() / f"{gid}.md"
    return p.read_text() if p.exists() else ""


def delete_goal(gid):
    p = goals_dir() / f"{gid}.md"
    if p.exists():
        p.unlink()
        return True
    return False


def goals_prompt():
    gs = [g for g in read_goals() if g["active"]]
    if not gs:
        return ""
    lines = [f"- {g['title']}" + (f" ({g['state']})" if g["state"] else "") for g in gs]
    return "\n".join(lines)


PROACTIVE = AGENT / "proactive.json"


def watches_prompt():
    """걸어 둔 감시·브리핑을 프롬프트에 넣는다. 이게 없으면 "내가 뭐 지켜보고
    있지?"에 모른다고 답하거나 같은 감시를 또 만든다."""
    try:
        d = json.loads(PROACTIVE.read_text())
    except Exception:
        return ""
    rows = []
    for r in d.get("rules", []):
        if r.get("enabled") is False:
            continue
        if r.get("type") == "watch":
            rows.append(f"- 감시: {r.get('title','')} ({r.get('url','')}) "
                        f"{r.get('every_minutes',30)}분마다")
        else:
            rows.append(f"- 브리핑: {r.get('title','')} 매일 {r.get('at','')}")
    return "\n".join(rows)


SCHED = AGENT / "schedules"
WD = ["월", "화", "수", "목", "금", "토", "일"]


def read_schedules():
    out = []
    if not SCHED.exists():
        return out
    for f in sorted(SCHED.glob("*.json")):
        try:
            out.append(json.loads(f.read_text()))
        except Exception:
            pass
    return out


def schedules_prompt():
    """걸어 둔 예약을 프롬프트에 넣는다.

    이게 없으면 사용자가 "내가 뭐 예약해 뒀지?" 하고 물었을 때 에이전트가
    아는 게 없어서 "없다"고 답하거나 엉뚱한 새 예약을 만든다.
    """
    rows = []
    for j in read_schedules():
        if j.get("enabled") is False:
            continue
        if j.get("once"):
            when = "한 번 · " + str(j["once"]).replace("T", " ")
        else:
            at = j.get("at") or ""
            days = j.get("days")
            if days and len(days) < 7:
                when = "매주 " + "".join(WD[int(d)] for d in days if 0 <= int(d) <= 6) + " " + at
            else:
                when = "매일 " + at
        title = j.get("title") or ""
        # goal 전문을 매번 붙이면 예약 9건에 2,348토큰이 들었다(실측).
        # 프롬프트에는 '무엇이 언제 도는지'만 있으면 되고, 내용은 예약이 실행될 때
        # 그 예약의 goal 로 넘어간다. 그래서 첫 80자만 남긴다.
        g = (j.get("goal") or "").strip().replace("\n", " ")
        if len(g) > 80:
            g = g[:80] + "…"
        rows.append(f"- {when} · {title} → {g}")
    return "\n".join(rows)




def channels_prompt():
    """지금 실제로 알림이 나가는 채널을 프롬프트에 넣는다.

    이게 없으면 이미 연결된 라인을 '연동된 게 없다'고 답한다(실제).
    파일만 보고 판단하므로 네트워크를 타지 않는다.
    """
    out = []
    try:
        k = AGENT / "secrets" / "telegram.key"
        if k.exists() and k.read_text().strip():
            ch = None
            try:
                ch = json.loads((AGENT / "state" / "telegram_chat.json").read_text()).get("chat_id")
            except Exception:
                pass
            out.append("- 텔레그램: " + ("연결됨 (폰에서 시키고 답을 받는다)" if ch
                                          else "토큰만 있음(대화 미연결)"))
    except Exception:
        pass
    try:
        k = AGENT / "secrets" / "line.key"
        if k.exists() and k.read_text().strip():
            uid = None
            try:
                uid = json.loads((AGENT / "state" / "line_user.json").read_text()).get("user_id")
            except Exception:
                pass
            if uid:
                out.append("- 라인: 연결됨. LINE 공식 계정으로 notify.line() 이 실제 발송한다.")
            else:
                out.append("- 라인: 토큰만 있음(공식 계정에 말을 걸어 user id 를 등록해야 함)")
    except Exception:
        pass
    try:
        rows = []
        for j in read_schedules():
            if j.get("enabled") is False:
                continue
            v = (j.get("notify_via") or "").strip()
            if v:
                rows.append(f"  · {j.get('title','')[:28]} → {v}")
        if rows:
            out.append("- 예약별 알림 경로(notify_via):\n" + "\n".join(rows) +
                       "\n  (경로를 안 정한 예약은 기본값 = 텔레그램만. 라인은 'line'/'both' 인 예약만)")
    except Exception:
        pass
    return "\n".join(out)



def read_skills(goal="", limit=3):
    """goal 과 관련된 스킬 문서를 골라 프롬프트에 넣는다."""
    if not SKILLS.exists():
        return ""
    files = sorted(SKILLS.glob("*.md"))
    if not files:
        return ""
    g = (goal or "").lower()
    scored = []
    for f in files:
        try:
            body = f.read_text()
        except Exception:
            continue
        name = f.stem
        title = name.replace("_", " ")
        for ln in body.splitlines():
            if ln.startswith("# "):
                title = ln[2:].strip()
                break
        score = 0
        kws = name.replace("_", " ").replace("-", " ").split() + title.split()
        # 한국어 목표에도 걸리도록 흔한 낱말을 붙인다
        alias = {
            "naver_mail_orders": ["메일", "배송", "주문", "쿠팡", "택배"],
            "notice_check": ["알림", "신청", "확인", "권한"],
        }
        kws += alias.get(name, [])
        for kw in kws:
            kw = kw.strip().lower()
            if len(kw) >= 2 and kw in g:
                score += 3
        scored.append((score, title or name, body))
    scored.sort(key=lambda x: -x[0])
    picked = [s for s in scored if s[0] > 0][:limit] or []
    if not picked:
        return ""
    out = []
    for _, title, body in picked:
        out.append(f"## 스킬: {title}\n{body[:1400]}")
    return "\n\n".join(out)


def skills_catalog():
    """쓸 수 있는 절차서 목록(이름 + 제목 + 한 줄 설명). 프롬프트에 넣어 고르게 한다."""
    if not SKILLS.exists():
        return ""
    rows = []
    for f in sorted(SKILLS.glob("*.md")):
        try:
            lines = [l.strip() for l in f.read_text().splitlines()]
        except Exception:
            continue
        title = f.stem.replace("_", " ")
        desc = ""
        for l in lines:
            if l.startswith("# ") and title == f.stem.replace("_", " "):
                title = l[2:].strip()
            elif l and not l.startswith("#") and not desc:
                desc = l[:70]
        rows.append("- `%s` — %s%s" % (f.stem, title, (" : " + desc) if desc else ""))
    return "\n".join(rows)


def read_skill(name):
    """이름으로 절차서 전문을 읽는다."""
    if not SKILLS.exists():
        return ""
    key = (name or "").strip().lower().replace(" ", "_")
    for f in SKILLS.glob("*.md"):
        if f.stem.lower() == key or key in f.stem.lower():
            return f.read_text()[:6000]
    return ""


def set_message_text(job_id, text):
    """진행 중 말풍선의 글자만 바꾼다(끝난 것으로 표시하지 않는다)."""
    ensure_files()
    if not MSG.exists():
        return
    rows = []
    for ln in MSG.read_text().splitlines():
        try:
            d = json.loads(ln)
        except Exception:
            continue
        if d.get("job") == job_id and d.get("role") == "assistant" and not d.get("done"):
            d["text"] = text
        rows.append(d)
    MSG.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n")


def read_memory():
    ensure_files()
    return MEMFILE.read_text()


LOCALMEM = AGENT / "memory" / "LOCAL.md"


def auto_compact_memory(limit=1200):
    """MEMORY.md 에서 로컬 모델에 꼭 필요한 줄만 골라 짧게 만든다.

    로컬 모델은 프롬프트가 길면 첫 답까지 수십 초가 걸린다.
    그래서 사실·선호처럼 매번 쓰는 줄만 남기고, 날짜별 작업 기록·교훈은 뺀다.
    """
    text = read_memory()
    keep = []
    skip_head = ("## 2026-", "### ", "## Lessons", "- **★", "|")
    for ln in text.splitlines():
        t = ln.strip()
        if not t:
            continue
        if t.startswith(skip_head):
            continue
        if t.startswith("#"):
            # 큰 제목만 남긴다(날짜 절은 위에서 걸러진다)
            keep.append("\n" + t)
            continue
        if t.startswith(("-", "*", "1.", "2.", "3.")):
            # 한 줄이 너무 길면 앞부분만
            keep.append(t if len(t) <= 160 else t[:157] + "…")
    out = "\n".join(keep).strip()
    if len(out) > limit:
        out = out[:limit].rsplit("\n", 1)[0] + "\n(이하 생략)"
    return out


def read_local_memory():
    """로컬 모델에 넣을 짧은 기억. 사용자가 직접 쓴 LOCAL.md 가 있으면 그것."""
    try:
        if LOCALMEM.exists():
            t = LOCALMEM.read_text().strip()
            if t:
                return t
    except Exception:
        pass
    try:
        return auto_compact_memory()
    except Exception:
        return ""


def write_local_memory(text):
    LOCALMEM.parent.mkdir(parents=True, exist_ok=True)
    _backup(LOCALMEM, "localmem")
    LOCALMEM.write_text(text)


def has_local_memory():
    return LOCALMEM.exists() and LOCALMEM.read_text().strip() != ""


def append_memory(line):
    """기억 파일 끝에 한 줄을 덧붙인다(중복 방지)."""
    ensure_files()
    text = MEMFILE.read_text()
    line = line.strip()
    if not line:
        return False
    if line in text:
        return False
    with MEMFILE.open("a") as f:
        f.write(("- " if not line.startswith("-") else "") + line + "\n")
    return True


def _backup(path: Path, tag: str, keep: int = 10):
    """덮어쓰기 전에 사본을 남긴다(잘못 고쳐도 되돌릴 수 있게)."""
    try:
        if not path.exists():
            return None
        arc = path.parent / "archive"
        arc.mkdir(parents=True, exist_ok=True)
        # 같은 밀리초에 두 번 저장해도 사본이 겹치지 않게 한다
        dest = arc / time.strftime(f"{tag}-%Y%m%d-%H%M%S")
        dest = dest.with_name(dest.name + f"-{int(time.time()*1000)%100000:05d}" + path.suffix)
        n = 1
        while dest.exists():
            dest = dest.with_name(f"{dest.stem}-{n}" + path.suffix)
            n += 1
        dest.write_bytes(path.read_bytes())
        for f in sorted(arc.glob(f"{tag}-*"))[:-keep]:
            f.unlink()
        return dest
    except Exception:
        return None


def write_memory(text):
    ensure_files()
    _backup(MEMFILE, "MEMORY")
    MEMFILE.write_text(text)


def read_persona():
    ensure_files()
    return PERSONA.read_text()


def write_persona(text):
    ensure_files()
    _backup(PERSONA, "persona")
    PERSONA.write_text(text)


def history_text(n=10, thread=MAIN):
    msgs = read_messages(thread=thread)
    lines = []
    for m in msgs[-n:]:
        who = "사용자" if m.get("role") == "user" else "비서"
        lines.append(f"{who}: {m.get('text','')[:400]}")
    return "\n".join(lines)


# ---------- 사이드 채팅 ----------

def read_threads():
    """[{slug,title,created,updated}] — 기본 채팅은 넣지 않는다."""
    if not SIDE.exists():
        return []
    try:
        rows = json.loads(SIDE.read_text())
    except Exception:
        return []
    out = []
    for r in rows:
        if not isinstance(r, dict) or not r.get("slug"):
            continue
        n = len(read_messages(5000, thread=r["slug"]))
        r["count"] = n
        out.append(r)
    out.sort(key=lambda x: x.get("updated") or x.get("created") or 0, reverse=True)
    return out


def _write_threads(rows):
    SIDE.parent.mkdir(parents=True, exist_ok=True)
    SIDE.write_text(json.dumps(rows, ensure_ascii=False, indent=2))


def new_thread(title="새 대화"):
    # 빈 채로 남은 사이드 채팅은 정리한다(만들다 만 방이 쌓이지 않게)
    rows = read_threads_raw()
    for r in list(rows):
        if not read_messages(1, thread=r.get("slug")):
            rows = [x for x in rows if x.get("slug") != r.get("slug")]
    _write_threads(rows)
    slug = "s" + time.strftime("%m%d%H%M%S")
    base, n = slug, 2
    while any(r.get("slug") == slug for r in rows):
        slug = f"{base}-{n}"
        n += 1
    now = time.time()
    rows.append({"slug": slug, "title": (title or "새 대화")[:40],
                 "created": now, "updated": now})
    _write_threads(rows)
    return {"slug": slug, "title": (title or "새 대화")[:40], "created": now, "updated": now}


def read_threads_raw():
    if not SIDE.exists():
        return []
    try:
        rows = json.loads(SIDE.read_text())
        return [r for r in rows if isinstance(r, dict)]
    except Exception:
        return []


def rename_thread(slug, title):
    rows = read_threads_raw()
    hit = False
    for r in rows:
        if r.get("slug") == slug:
            r["title"] = (title or r.get("title") or "새 대화")[:40]
            hit = True
    if hit:
        _write_threads(rows)
    return hit


def touch_thread(slug):
    if slug == MAIN:
        return
    rows = read_threads_raw()
    for r in rows:
        if r.get("slug") == slug:
            r["updated"] = time.time()
    _write_threads(rows)


def delete_thread(slug):
    """사이드 채팅을 지운다. 대화 줄도 함께 지우되 사본을 남긴다."""
    clear_messages(slug)
    rows = [r for r in read_threads_raw() if r.get("slug") != slug]
    _write_threads(rows)
    return True


def thread_title(slug):
    if slug == MAIN:
        return "기본 채팅"
    for r in read_threads_raw():
        if r.get("slug") == slug:
            return r.get("title") or "사이드 채팅"
    return "사이드 채팅"
