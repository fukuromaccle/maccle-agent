#!/usr/bin/env python3
"""상품 검색·가격 비교 — 네이버 쇼핑 검색 API.

무료지만 개발자센터에서 앱을 만들어 Client ID / Secret 을 받아야 한다.
키는 키체인(`macmini-agent:naverapi`)에 저장하고 여기서는 읽기만 한다.
"""
import json
import os
import re
import urllib.parse
import urllib.request
from pathlib import Path

import secure_store

import paths as _paths
AGENT = _paths.HOME
SERVICE = "naverapi"


def _keys():
    cred = secure_store.get(SERVICE)
    if not cred:
        return None
    acct, pw = cred
    # account 칸에 client_id, 비밀번호 칸에 client_secret 을 넣는다.
    return acct, pw


def has_key():
    return _keys() is not None


def _clean(s):
    return re.sub(r"<[^>]+>", "", s or "").replace("&quot;", '"').replace("&amp;", "&")


def search(query, limit=10, sort="asc"):
    """sort: asc(최저가) | sim(정확도) | date | dsc(최고가)"""
    k = _keys()
    if not k:
        raise RuntimeError("네이버 쇼핑 API 키가 없습니다. 먼저 등록해 주세요.")
    cid, csec = k
    params = urllib.parse.urlencode({
        "query": query, "display": min(int(limit), 100), "start": 1, "sort": sort})
    req = urllib.request.Request(
        "https://openapi.naver.com/v1/search/shop.json?" + params,
        headers={"X-Naver-Client-Id": cid, "X-Naver-Client-Secret": csec})
    with urllib.request.urlopen(req, timeout=20) as r:
        j = json.loads(r.read().decode("utf-8"))
    items = []
    for it in j.get("items", []):
        items.append({
            "title": _clean(it.get("title")),
            "price": int(it.get("lprice") or 0),
            "high": int(it.get("hprice") or 0),
            "mall": it.get("mallName") or "",
            "brand": it.get("brand") or "",
            "maker": it.get("maker") or "",
            "category": (it.get("category3") or it.get("category2") or ""),
            "link": it.get("link") or "",
            "image": it.get("image") or "",
            "product_id": it.get("productId") or "",
        })
    return {"query": query, "total": j.get("total", 0), "items": items}


def compare(query, limit=10):
    """최저가 순으로 묶고, 같은 상품명이 여러 몰에 있으면 묶어 보여 준다."""
    r = search(query, limit, sort="asc")
    items = r["items"]
    if not items:
        return r
    low = min(i["price"] for i in items if i["price"] > 0)
    high = max(i["price"] for i in items if i["price"] > 0)
    for i in items:
        i["is_lowest"] = (i["price"] == low)
    r["lowest"] = low
    r["highest"] = high
    r["spread"] = high - low
    return r


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print(json.dumps({"has_key": has_key()}))
    else:
        print(json.dumps(compare(" ".join(sys.argv[1:])), ensure_ascii=False, indent=2))
