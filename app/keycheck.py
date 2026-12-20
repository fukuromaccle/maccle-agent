#!/usr/bin/env python3
"""Gemini 키가 실제로 통하는지 한 번 확인한다.

0 = 정상(응답 200, 또는 한도 429 — 키 자체는 살아 있다)
1 = 키가 죽었거나 네트워크가 막힘
"""
import json
import pathlib
import urllib.request

key = (pathlib.Path.home() / "agent/secrets/gemini.key").read_text().strip()
url = ("https://generativelanguage.googleapis.com/v1beta/models/"
       "gemini-3.8-flash:generateContent?key=" + key)
body = json.dumps({
    "contents": [{"role": "user", "parts": [{"text": "ok"}]}],
    "generationConfig": {"maxOutputTokens": 1},
}).encode()
req = urllib.request.Request(url, data=body,
                             headers={"Content-Type": "application/json"})
try:
    with urllib.request.urlopen(req, timeout=25) as r:
        print(0 if r.status == 200 else 1)
except Exception as e:
    code = getattr(e, "code", None)
    print(0 if code == 429 else 1)
