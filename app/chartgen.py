#!/usr/bin/env python3
"""차트 그리기 — AI 그림이 아니라 데이터로 직접 그리는 진짜 그래프(PNG).

에이전트가 make_chart 도구로 부른다. matplotlib 이 없어서 PIL 로 그린다.
만든 파일은 ~/agent/library 에 둔다(웹 콘솔 파일 카드로 붙는다).

입력: {"title": "서울 주간 기온", "labels": ["12/18", ...],
        "series": [{"name": "최고", "values": [3, 8, ...]},
                   {"name": "최저", "values": [-1, -2, ...]}],
        "kind": "line"|"bar", "unit": "°C"}
"""
import os
import re
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

AGENT = Path(os.environ.get("AGENT_HOME") or (Path.home() / "agent")).expanduser()
OUT = AGENT / "library"
OUT.mkdir(parents=True, exist_ok=True)

FONTS = [
    "/System/Library/Fonts/AppleSDGothicNeo.ttc",
    "/System/Library/Fonts/Supplemental/AppleGothic.ttf",
]
COLORS = [(214, 69, 65), (47, 111, 210), (43, 148, 88), (240, 150, 20),
          (130, 80, 190), (0, 150, 160)]


def _font(size):
    for p in FONTS:
        try:
            if Path(p).exists():
                return ImageFont.truetype(p, size)
        except Exception:
            continue
    return ImageFont.load_default()


def _safe(name):
    base = re.sub(r"[^\w가-힣\-_. ]+", "", name or "차트").strip() or "차트"
    return OUT / ("%s_%s.png" % (base[:40], time.strftime("%m%d-%H%M%S")))


def _num(v):
    try:
        return float(v)
    except Exception:
        return None


def make(spec):
    title = (spec.get("title") or "차트").strip()
    labels = [str(x) for x in (spec.get("labels") or [])]
    series_in = spec.get("series") or []
    kind = (spec.get("kind") or "line").strip().lower()
    unit = spec.get("unit") or ""
    series = []
    for s in series_in:
        if not isinstance(s, dict):
            continue
        vals = [_num(v) for v in (s.get("values") or s.get("data") or [])]
        if not vals:
            continue
        series.append({"name": str(s.get("name") or "값"), "values": vals})
    if not series:
        raise ValueError("그릴 값(series)이 비어 있습니다.")
    n = max(len(labels), max(len(s["values"]) for s in series))
    if not labels:
        labels = [str(i + 1) for i in range(n)]
    while len(labels) < n:
        labels.append("")
    allv = [v for s in series for v in s["values"] if v is not None]
    if not allv:
        raise ValueError("숫자가 없습니다.")

    W, H = 1000, 620
    L, R, T, B = 90, 50, 90, 80
    img = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(img)
    f_title = _font(34)
    f_axis = _font(20)
    f_lab = _font(19)
    f_val = _font(17)

    d.text((L - 20, 26), title, font=f_title, fill=(30, 30, 30))

    lo, hi = min(allv), max(allv)
    if hi == lo:
        hi, lo = hi + 1, lo - 1
    # 눈금을 '딱 떨어지는 값'으로 잡는다(9.9·6.6 같은 값이 나오지 않게).
    import math
    raw = (hi - lo) / 5.0
    mag = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1
    for m in (1, 2, 2.5, 5, 10):
        step = m * mag
        if step >= raw:
            break
    lo_t = math.floor(lo / step) * step
    hi_t = math.ceil(hi / step) * step
    if lo > 0 and lo_t <= 0 and lo < (hi - lo) * 0.6:
        lo_t = 0.0
    if hi < 0 and hi_t >= 0 and -hi < (hi - lo) * 0.6:
        hi_t = 0.0
    lo, hi = lo_t, hi_t

    pw, ph = W - L - R, H - T - B

    def ypx(v):
        return T + ph - (v - lo) / (hi - lo) * ph

    # 가로 눈금: step 간격으로
    steps = int(round((hi - lo) / step))
    for i in range(steps + 1):
        v = lo + step * i
        y = ypx(v)
        d.line([(L, y), (W - R, y)], fill=(232, 232, 232), width=1)
        txt = ("%.0f" % v) if abs(v - round(v)) < 0.05 else ("%.1f" % v)
        tw = d.textlength(txt, font=f_axis)
        d.text((L - 12 - tw, y - 12), txt, font=f_axis, fill=(110, 110, 110))
    if unit:
        d.text((L - 70, T - 30), unit, font=f_axis, fill=(110, 110, 110))

    # x 축 라벨
    xs = []
    for i in range(n):
        x = L + (pw * (i + 0.5) / n) if kind == "bar" else L + (pw * i / max(1, n - 1))
        xs.append(x)
    for i in range(n):
        t = labels[i]
        tw = d.textlength(t, font=f_lab)
        d.text((xs[i] - tw / 2, H - B + 18), t, font=f_lab, fill=(70, 70, 70))
    d.line([(L, T + ph), (W - R, T + ph)], fill=(160, 160, 160), width=2)
    d.line([(L, T), (L, T + ph)], fill=(160, 160, 160), width=2)

    if kind == "bar":
        yn = ypx(0) if lo <= 0 <= hi else ypx(lo)
        bw = pw / n * 0.7 / max(1, len(series))
        for si, s in enumerate(series):
            col = COLORS[si % len(COLORS)]
            for i, v in enumerate(s["values"]):
                if v is None:
                    continue
                x0 = xs[i] - pw / n * 0.35 + si * bw
                x1 = x0 + bw - 4
                y0, y1 = ypx(max(v, 0)), ypx(min(v, 0))
                d.rectangle([x0, y0, x1, y1], fill=col)
                txt = ("%.1f" % v).rstrip("0").rstrip(".")
                tw = d.textlength(txt, font=f_val)
                ty = y0 - 22 if v >= 0 else y1 + 4
                d.text((x0 + (x1 - x0 - tw) / 2, ty), txt, font=f_val, fill=col)
    else:
        for si, s in enumerate(series):
            col = COLORS[si % len(COLORS)]
            pts = [(xs[i], ypx(v)) for i, v in enumerate(s["values"]) if v is not None]
            if len(pts) > 1:
                d.line(pts, fill=col, width=4, joint="curve")
            for i, v in enumerate(s["values"]):
                if v is None:
                    continue
                x, y = xs[i], ypx(v)
                d.ellipse([x - 6, y - 6, x + 6, y + 6], fill=(255, 255, 255), outline=col, width=4)
                txt = ("%.1f" % v).rstrip("0").rstrip(".")
                tw = d.textlength(txt, font=f_val)
                # 선 위쪽(값이 큰 쪽)에 붙인다. 맨 끝 점은 안쪽으로.
                up = y - 30
                if i == n - 1:
                    ty = up
                else:
                    ty = up
                d.text((x - tw / 2, ty), txt, font=f_val, fill=col)

    # 범례(오른쪽 위)
    lx = W - R - 10
    ly = 30
    for si in range(len(series) - 1, -1, -1):
        s = series[si]
        col = COLORS[si % len(COLORS)]
        tw = d.textlength(s["name"], font=f_lab)
        lx2 = lx - tw
        d.rectangle([lx2 - 28, ly, lx2 - 12, ly + 14], fill=col)
        d.text((lx2, ly - 4), s["name"], font=f_lab, fill=(60, 60, 60))
        lx = lx2 - 44

    path = _safe(title)
    img.save(str(path), "PNG")
    return path


if __name__ == "__main__":
    import json
    import sys
    spec = json.loads(sys.argv[1]) if len(sys.argv) > 1 else {}
    print(make(spec))
