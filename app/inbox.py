#!/usr/bin/env python3
"""첨부 파일 보관함 — 텔레그램·웹 콘솔에서 온 사진·PDF·문서를 한곳에 모은다.

왜 필요한가: 사용자가 병원 서류 사진이나 PDF 를 보내면 에이전트가 그 내용을
읽고 이어서 일을 해야 한다. 화면(크롬)만 보고는 그 파일을 알 수 없으므로,
받은 파일을 여기 저장하고 **글자는 뽑아서 목표 문장에 붙여** 준다.
사진은 에이전트가 볼 수 있게 경로를 넘기고, agent.py 가 Gemini 비전으로 함께 본다.

저장 위치: ~/agent/inbox/<배치ID>/<원래 이름>
"""
import re
import time
import uuid
from pathlib import Path

import os as _os
# 인스턴스마다 데이터 자리가 다르다(게스트는 AGENT_HOME 을 따로 받는다).
import paths as _paths
AGENT = _paths.HOME
INBOX = AGENT / "inbox"

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".bmp"}
TEXT_EXT = {".txt", ".md", ".csv", ".json", ".log", ".html", ".htm"}

MAX_TEXT_CHARS = 6000


def new_batch() -> tuple[str, Path]:
    """첨부를 담을 새 폴더를 만든다."""
    bid = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
    d = INBOX / bid
    d.mkdir(parents=True, exist_ok=True)
    return bid, d


def safe_name(name: str, fallback="file") -> str:
    """경로를 벗어나는 글자와 상위 이동을 막는다."""
    base = (name or "").replace("\\", "/").split("/")[-1].strip()
    base = re.sub(r"[\x00-\x1f]", "", base)
    base = base.replace("..", "_").lstrip(".")
    if not base:
        base = fallback
    return base[:120]


def save_bytes(batch_dir: Path, name: str, data: bytes) -> Path:
    p = batch_dir / safe_name(name)
    # 같은 이름이 오면 번호를 붙인다
    if p.exists():
        stem, suf = p.stem, p.suffix
        n = 2
        while (batch_dir / f"{stem}-{n}{suf}").exists():
            n += 1
        p = batch_dir / f"{stem}-{n}{suf}"
    p.write_bytes(data)
    return p


def pdf_text(path: Path) -> str:
    """PDF 에서 글자를 뽑는다. 스캔본이라 글자가 없으면 빈 문자열."""
    try:
        from pypdf import PdfReader
    except Exception:
        return ""
    try:
        r = PdfReader(str(path))
        chunks = []
        for i, page in enumerate(r.pages[:12]):
            try:
                t = (page.extract_text() or "").strip()
            except Exception:
                t = ""
            if t:
                chunks.append(f"[{i+1}쪽]\n{t}")
        return "\n".join(chunks).strip()
    except Exception:
        return ""


def kind_of(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext == ".pdf":
        return "pdf"
    if ext in TEXT_EXT:
        return "text"
    return "file"


def describe(files: list) -> str:
    """에이전트 목표 문장에 붙일 '첨부' 설명을 만든다."""
    if not files:
        return ""
    lines = ["", "", "[사용자가 보낸 첨부]"]
    for f in files:
        p = Path(f)
        k = kind_of(p)
        size = p.stat().st_size if p.exists() else 0
        tag = {"image": "사진", "pdf": "PDF", "text": "문서", "file": "파일"}[k]
        lines.append(f"- {tag}: {p.name} ({size:,}바이트) 경로: {p}")
        if k == "pdf":
            t = pdf_text(p)
            if t:
                lines.append("  · PDF 글자:")
                lines.append("\n".join("    " + ln for ln in t[:MAX_TEXT_CHARS].splitlines()))
            else:
                lines.append("  · PDF 에서 글자를 못 뽑았다(스캔본일 수 있다). "
                             "사진이 함께 왔으면 그 사진을 보고 판단해라.")
        elif k == "text":
            try:
                t = p.read_text(errors="replace")[:MAX_TEXT_CHARS]
                lines.append("  · 내용:")
                lines.append("\n".join("    " + ln for ln in t.splitlines()))
            except Exception:
                pass
    lines.append("")
    lines.append("첨부를 먼저 읽고, 사용자가 물은 일을 그 내용에 맞춰 처리해라. "
                 "글자를 못 읽었으면 추측하지 말고 그렇다고 말해라.")
    return "\n".join(lines)


def image_files(files: list) -> list:
    return [str(f) for f in files if kind_of(Path(f)) == "image"]
