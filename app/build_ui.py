#!/usr/bin/env python3
"""ui.html 을 webui.py 의 PAGE 로 넣고 문법을 검사한다."""
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).parent
webui = HERE / "webui.py"
html = (HERE / "ui.html").read_text()

s = webui.read_text()
start = s.index('PAGE = r"""')
end = s.index('"""\n\n\n@app.get("/", response_class=HTMLResponse)')
s = s[:start] + 'PAGE = r"""' + html + s[end:]
webui.write_text(s)

# 파이썬 문법
import ast
ast.parse(s)

# JS 문법
blocks = re.findall(r"<script>(.*?)</script>", html, re.S)
tmp = Path("/tmp/_ui_check.js")
tmp.write_text("\n".join(blocks))
r = subprocess.run(["node", "--check", str(tmp)], capture_output=True, text=True)
if r.returncode != 0:
    print("JS 오류:", r.stderr[:600])
    sys.exit(1)
# <style> 안에 자바스크립트가 섞였는지 본다(사고 재발 방지)
import re as _re
for m in _re.finditer(r"<style>(.*?)</style>", html, _re.S):
    css = m.group(1)
    if "function " in css or "fetch(" in css:
        print("경고: <style> 안에 자바스크립트로 보이는 코드가 있습니다.")
        sys.exit(1)

print("빌드 OK —", len(html), "bytes")
