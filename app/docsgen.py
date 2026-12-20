#!/usr/bin/env python3
"""문서 만들기 — PDF·워드·엑셀·PPT·마크다운.

에이전트가 make_doc 도구로 부른다. 만든 파일은 ~/agent/out/ 에 두고
경로를 돌려준다(웹 콘솔이 그 경로를 사용자에게 첨부로 보낸다).

입력은 하나의 "문서 정의" dict 다. 형식마다 필요한 부분만 쓴다.

    {"title": "제목",
     "blocks": [
        {"type": "h1",  "text": "..."},
        {"type": "h2",  "text": "..."},
        {"type": "p",   "text": "..."},
        {"type": "ul",  "items": ["...", "..."]},
        {"type": "table", "head": ["열1","열2"], "rows": [["a","b"], ...]},
        {"type": "pagebreak"}
     ]}

엑셀은 {"sheets": [{"name":"Sheet1", "head":[...], "rows":[[...]]}]} 를 쓴다.
"""
import os
import re
import time
from pathlib import Path

LIB = Path(os.environ.get("AGENT_HOME") or (Path.home() / "agent")).expanduser() / "library"
OUT = LIB  # 만든 문서는 보관함 폴더에 둔다(실행용 스크린샷과 섞이지 않게)
OUT.mkdir(parents=True, exist_ok=True)

KO_FONT_PATHS = [
    "/System/Library/Fonts/AppleSDGothicNeo.ttc",
    "/System/Library/Fonts/Supplemental/AppleGothic.ttf",
]


def _safe(name, ext):
    base = re.sub(r"[^\w가-힣\-_. ]+", "", (name or "문서")).strip() or "문서"
    base = base[:60]
    stamp = time.strftime("%m%d-%H%M%S")
    return OUT / f"{base}_{stamp}.{ext}"


def _register_korean_font():
    """reportlab 에 한글 폰트를 등록한다. 없으면 Helvetica 로 떨어진다."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    for i, p in enumerate(KO_FONT_PATHS):
        try:
            if not Path(p).exists():
                continue
            name = "KoFont%d" % i
            pdfmetrics.registerFont(TTFont(name, p, subfontIndex=0 if p.endswith(".ttc") else 0))
            return name
        except Exception:
            continue
    return None


# ---------------- PDF ----------------
def _pdf(doc):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (PageBreak, Paragraph, SimpleDocTemplate,
                                    Spacer, Table, TableStyle)

    font = _register_korean_font() or "Helvetica"
    base = getSampleStyleSheet()
    st = {
        "h1": ParagraphStyle("h1", parent=base["Heading1"], fontName=font, fontSize=20, leading=26, spaceAfter=10),
        "h2": ParagraphStyle("h2", parent=base["Heading2"], fontName=font, fontSize=14, leading=19, spaceBefore=12, spaceAfter=6),
        "p": ParagraphStyle("p", parent=base["BodyText"], fontName=font, fontSize=10.5, leading=16, spaceAfter=6),
        "li": ParagraphStyle("li", parent=base["BodyText"], fontName=font, fontSize=10.5, leading=16, leftIndent=12, bulletIndent=2),
    }

    path = _safe(doc.get("title"), "pdf")
    d = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm,
                          topMargin=18 * mm, bottomMargin=18 * mm, title=doc.get("title") or "")
    flow = []
    if doc.get("title"):
        flow.append(Paragraph(_esc(doc["title"]), st["h1"]))
        flow.append(Spacer(1, 6))
    for b in doc.get("blocks") or []:
        t = b.get("type", "p")
        if t == "h1":
            flow.append(Paragraph(_esc(b.get("text", "")), st["h1"]))
        elif t == "h2":
            flow.append(Paragraph(_esc(b.get("text", "")), st["h2"]))
        elif t == "ul":
            for it in b.get("items") or []:
                flow.append(Paragraph("• " + _esc(it), st["li"]))
            flow.append(Spacer(1, 4))
        elif t == "table":
            head = [str(x) for x in (b.get("head") or [])]
            rows = [[str(c) for c in r] for r in (b.get("rows") or [])]
            data = ([head] if head else []) + rows
            if data:
                tbl = Table(data, hAlign="LEFT", repeatRows=1 if head else 0)
                tbl.setStyle(TableStyle([
                    ("FONTNAME", (0, 0), (-1, -1), font),
                    ("FONTSIZE", (0, 0), (-1, -1), 9),
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CCCCCC")),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F2F2F2")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 5),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]))
                flow.append(tbl)
                flow.append(Spacer(1, 8))
        elif t == "pagebreak":
            flow.append(PageBreak())
        else:
            txt = _esc(b.get("text", ""))
            for para in txt.split("\n"):
                flow.append(Paragraph(para or "&nbsp;", st["p"]))
    d.build(flow)
    return path


def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace("\n", "<br/>"))


# ---------------- Word ----------------
def _docx(doc):
    from docx import Document
    from docx.shared import Pt

    d = Document()
    style = d.styles["Normal"]
    style.font.name = "Apple SD Gothic Neo"
    style.font.size = Pt(10.5)
    if doc.get("title"):
        d.add_heading(doc["title"], level=0)
    for b in doc.get("blocks") or []:
        t = b.get("type", "p")
        if t == "h1":
            d.add_heading(b.get("text", ""), level=1)
        elif t == "h2":
            d.add_heading(b.get("text", ""), level=2)
        elif t == "ul":
            for it in b.get("items") or []:
                d.add_paragraph(str(it), style="List Bullet")
        elif t == "table":
            head = b.get("head") or []
            rows = b.get("rows") or []
            ncol = max([len(head)] + [len(r) for r in rows] + [1])
            tbl = d.add_table(rows=0, cols=ncol)
            tbl.style = "Table Grid"
            if head:
                cells = tbl.add_row().cells
                for i, h in enumerate(head[:ncol]):
                    cells[i].text = str(h)
            for r in rows:
                cells = tbl.add_row().cells
                for i, c in enumerate(r[:ncol]):
                    cells[i].text = str(c)
            d.add_paragraph("")
        elif t == "pagebreak":
            d.add_page_break()
        else:
            for para in str(b.get("text", "")).split("\n"):
                d.add_paragraph(para)
    path = _safe(doc.get("title"), "docx")
    d.save(str(path))
    return path


# ---------------- Excel ----------------
def _xlsx(doc):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    wb.remove(wb.active)
    sheets = doc.get("sheets") or [{"name": "Sheet1", "head": [], "rows": []}]
    for sh in sheets:
        ws = wb.create_sheet(str(sh.get("name") or "Sheet")[:31])
        head = sh.get("head") or []
        rows = sh.get("rows") or []
        if head:
            ws.append([str(h) for h in head])
            for c in ws[1]:
                c.font = Font(bold=True)
                c.fill = PatternFill("solid", fgColor="F2F2F2")
                c.alignment = Alignment(vertical="center")
        for r in rows:
            ws.append(list(r))
        # 열 너비 자동
        widths = {}
        for row in ws.iter_rows(values_only=True):
            for i, v in enumerate(row, start=1):
                w = min(46, max(8, len(str(v or "")) * 1.7))
                widths[i] = max(widths.get(i, 8), w)
        for i, w in widths.items():
            ws.column_dimensions[get_column_letter(i)].width = w
        ws.freeze_panes = "A2" if head else "A1"
    path = _safe(doc.get("title"), "xlsx")
    wb.save(str(path))
    return path


# ---------------- PPT ----------------
def _pptx(doc):
    from pptx import Presentation
    from pptx.util import Inches, Pt

    prs = Presentation()
    # 표지
    s = prs.slides.add_slide(prs.slide_layouts[0])
    s.shapes.title.text = doc.get("title") or "제목"
    if len(s.placeholders) > 1 and doc.get("subtitle"):
        s.placeholders[1].text = doc["subtitle"]

    cur = None
    for b in doc.get("blocks") or []:
        t = b.get("type", "p")
        if t in ("h1", "h2"):
            cur = prs.slides.add_slide(prs.slide_layouts[1])
            cur.shapes.title.text = b.get("text", "")
            cur = cur.placeholders[1].text_frame
            cur.text = ""
        elif t == "p":
            if cur is None:
                sl = prs.slides.add_slide(prs.slide_layouts[1])
                sl.shapes.title.text = doc.get("title") or ""
                cur = sl.placeholders[1].text_frame
            para = cur.add_paragraph() if cur.text else cur.paragraphs[0]
            para.text = b.get("text", "")
            para.font.size = Pt(16)
        elif t == "ul":
            if cur is None:
                sl = prs.slides.add_slide(prs.slide_layouts[1])
                sl.shapes.title.text = doc.get("title") or ""
                cur = sl.placeholders[1].text_frame
            for i, it in enumerate(b.get("items") or []):
                para = cur.add_paragraph() if (cur.text or i) else cur.paragraphs[0]
                para.text = str(it)
                para.level = 0
                para.font.size = Pt(16)
        elif t == "table":
            head = b.get("head") or []
            rows = b.get("rows") or []
            if not head and not rows:
                continue
            ncol = max([len(head)] + [len(r) for r in rows] + [1])
            nrow = (1 if head else 0) + len(rows)
            sl = prs.slides.add_slide(prs.slide_layouts[5])
            sl.shapes.title.text = "표"
            shp = sl.shapes.add_table(nrow, ncol, Inches(0.6), Inches(1.5),
                                      Inches(9), Inches(0.4) * nrow).table
            r0 = 0
            if head:
                for i, h in enumerate(head[:ncol]):
                    shp.cell(0, i).text = str(h)
                r0 = 1
            for ri, r in enumerate(rows):
                for ci, c in enumerate(r[:ncol]):
                    shp.cell(ri + r0, ci).text = str(c)
    path = _safe(doc.get("title"), "pptx")
    prs.save(str(path))
    return path


# ---------------- Markdown ----------------
def _md(doc):
    lines = []
    if doc.get("title"):
        lines.append("# " + doc["title"])
        lines.append("")
    for b in doc.get("blocks") or []:
        t = b.get("type", "p")
        if t == "h1":
            lines += ["# " + b.get("text", ""), ""]
        elif t == "h2":
            lines += ["## " + b.get("text", ""), ""]
        elif t == "ul":
            lines += ["- " + str(i) for i in (b.get("items") or [])] + [""]
        elif t == "table":
            head = b.get("head") or []
            rows = b.get("rows") or []
            if head:
                lines.append("| " + " | ".join(str(h) for h in head) + " |")
                lines.append("|" + "|".join("---" for _ in head) + "|")
            for r in rows:
                lines.append("| " + " | ".join(str(c) for c in r) + " |")
            lines.append("")
        else:
            lines += [str(b.get("text", "")), ""]
    path = _safe(doc.get("title"), "md")
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def _dedupe(doc):
    """제목과 같은 첫 h1 은 건너뛴다(같은 말이 두 번 찍히는 것 방지)."""
    blocks = doc.get("blocks") or []
    if doc.get("title") and blocks:
        b0 = blocks[0]
        if b0.get("type") == "h1" and (b0.get("text") or "").strip() == doc["title"].strip():
            doc = dict(doc); doc["blocks"] = blocks[1:]
    return doc


def make(doc, fmt):
    fmt = (fmt or "").lower().lstrip(".")
    table = {"pdf": _pdf, "docx": _docx, "word": _docx, "xlsx": _xlsx,
             "excel": _xlsx, "pptx": _pptx, "ppt": _pptx, "md": _md, "markdown": _md}
    fn = table.get(fmt)
    if not fn:
        raise ValueError("지원하지 않는 형식: %s (pdf·docx·xlsx·pptx·md)" % fmt)
    return fn(_dedupe(doc))


if __name__ == "__main__":
    import json
    import sys
    d = json.loads(sys.stdin.read() or "{}")
    print(make(d, d.get("format", "pdf")))
