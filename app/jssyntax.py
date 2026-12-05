#!/usr/bin/env python3
"""webui.py PAGE 안의 <script> 를 뽑아 node 로 문법 검사한다.

2026-12-04 사고: 예약 목록 '언제' 표시를 고치다 괄호 하나가 남아
페이지 전체 JS 가 죽었다(화면은 뜨는데 탭이 전부 빈 화면).
빌드·배포 전에 반드시 통과시킨다.
"""
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def check(path="webui.py"):
    src = (HERE / path).read_text()
    m = re.search(r'PAGE = r"""(.*?)"""\n', src, re.S)
    if not m:
        return "PAGE 를 찾지 못했습니다"
    blocks = re.findall(r"<script>(.*?)</script>", m.group(1), re.S)
    if not blocks:
        return "script 블록이 없습니다"
    node = shutil.which("node") or "/opt/homebrew/bin/node"
    if not Path(node).exists() and not shutil.which("node"):
        return "node 가 없어 검사하지 못했습니다(건너뜀)"
    for i, b in enumerate(blocks):
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(b)
            tmp = f.name
        r = subprocess.run([node, "--check", tmp], capture_output=True, text=True)
        if r.returncode != 0:
            return f"script[{i}] 문법 오류: {r.stderr.strip().splitlines()[-3:]}"
    return ""


if __name__ == "__main__":
    err = check(sys.argv[1] if len(sys.argv) > 1 else "webui.py")
    if err:
        print("JS 문법 실패 —", err)
        sys.exit(1)
    print("JS 문법 OK")
