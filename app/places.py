#!/usr/bin/env python3
"""위치·지도 — 키 없이 쓰는 OpenStreetMap 계열.

- 지오코딩: Nominatim (이름 → 좌표, 좌표 → 주소)
- 길찾기: OSRM (자동차·자전거·도보 거리·시간)
- 주변 검색: Overpass (반경 안의 식당·카페·약국 등)

모두 무료 공개 API. 과도한 호출은 막히므로 캐시를 둔다.
"""
import json
import math
import os
import time
import urllib.parse
import urllib.request
from pathlib import Path

import paths as _paths
AGENT = _paths.HOME
CACHE = AGENT / "state" / "places_cache.json"
UA = "MaccleAgent/1.0 (personal assistant)"

KIND_TAGS = {
    "식당": 'amenity=restaurant',
    "맛집": 'amenity=restaurant',
    "카페": 'amenity=cafe',
    "편의점": 'shop=convenience',
    "약국": 'amenity=pharmacy',
    "병원": 'amenity=hospital',
    "은행": 'amenity=bank',
    "주차장": 'amenity=parking',
    "마트": 'shop=supermarket',
    "빵집": 'shop=bakery',
    "치킨": 'amenity=fast_food',
    "주유소": 'amenity=fuel',
    "영화관": 'amenity=cinema',
    "도서관": 'amenity=library',
    "헬스장": 'leisure=fitness_centre',
}



def _map_url(lat, lon, name="", cc="", start=None, mode="driving"):
    """위치 지도 링크. 국내(KR)는 네이버 지도, 그 밖은 구글 지도.

    이름을 넣으면 그 이름으로 검색되게 해서, 링크를 눌렀을 때
    좌표 핀만 찍힌 화면이 아니라 장소 정보가 보이게 한다.
    """
    import urllib.parse as _up
    is_kr = (cc or "").upper() == "KR"
    nm = (name or "").strip()
    if start:
        # 길찾기
        if is_kr:
            a_lat, a_lon, a_name = start
            seg = "%.6f,%.6f,%s" % (a_lon, a_lat, _up.quote(a_name or "출발"))
            seg2 = "%.6f,%.6f,%s" % (lon, lat, _up.quote(nm or "도착"))
            prof = {"driving": "car", "walking": "walk",
                    "cycling": "bicycle"}.get(mode, "car")
            return "https://map.naver.com/p/directions/%s/%s/-/%s" % (seg, seg2, prof)
        prof = {"driving": "driving", "walking": "walking",
                "cycling": "bicycling"}.get(mode, "driving")
        return ("https://www.google.com/maps/dir/?api=1&origin=%.6f,%.6f"
                "&destination=%.6f,%.6f&travelmode=%s"
                % (start[0], start[1], lat, lon, prof))
    if is_kr:
        if nm:
            return "https://map.naver.com/p/search/" + _up.quote(nm)
        return "https://map.naver.com/p?c=%.6f,%.6f,16,0,0,0,dh" % (lon, lat)
    if nm:
        return "https://www.google.com/maps/search/?api=1&query=" + _up.quote(nm) + \
               "&center=%.6f,%.6f" % (lat, lon)
    return "https://www.google.com/maps?q=%.6f,%.6f" % (lat, lon)


def _get(url, params=None, timeout=20, raw=False):
    if params:
        url = url + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": UA,
                                               "Accept-Language": "ko"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read()
    return data if raw else json.loads(data.decode("utf-8", "replace"))


def _post(url, data, timeout=40):
    body = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(url, data=body,
                                 headers={"User-Agent": UA,
                                          "Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _cache_load():
    if CACHE.exists():
        try:
            return json.loads(CACHE.read_text())
        except Exception:
            return {}
    return {}


def _cache_save(d):
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    # 300개만 남긴다
    if len(d) > 300:
        for k in list(d)[:len(d) - 300]:
            d.pop(k, None)
    CACHE.write_text(json.dumps(d, ensure_ascii=False))
    CACHE.chmod(0o600)


def geocode(place, limit=3):
    """이름 → [{name, address, lat, lon, map}]"""
    key = "g:" + place.strip().lower()
    c = _cache_load()
    if key in c and time.time() - c[key]["t"] < 86400:
        return c[key]["v"]
    rows = _get("https://nominatim.openstreetmap.org/search",
                {"q": place, "format": "json", "limit": limit,
                 "addressdetails": 1})
    out = []
    for r in rows:
        lat, lon = float(r["lat"]), float(r["lon"])
        cc = ((r.get("address") or {}).get("country_code") or "").upper()
        nm = r.get("name") or r.get("display_name", "").split(",")[0]
        out.append({
            "name": nm,
            "address": r.get("display_name", ""),
            "lat": lat, "lon": lon, "cc": cc,
            "map": _map_url(lat, lon, nm, cc),
        })
    # 못 찾은 결과는 오래 캐시하지 않는다. 한 번 실패한 이름이 하루 동안
    # '없는 곳'으로 굳어 다시 찾아도 안 나온다(2026-12-08).
    c[key] = {"t": time.time() if out else time.time() - 86000, "v": out}
    _cache_save(c)
    return out


def reverse(lat, lon):
    """좌표 → 주소"""
    key = "r:%.5f,%.5f" % (lat, lon)
    c = _cache_load()
    if key in c and time.time() - c[key]["t"] < 86400:
        return c[key]["v"]
    r = _get("https://nominatim.openstreetmap.org/reverse",
             {"lat": lat, "lon": lon, "format": "json"})
    cc = ((r.get("address") or {}).get("country_code") or "").upper()
    nm = (r.get("address") or {}).get("suburb") or \
         (r.get("address") or {}).get("city") or \
         r.get("display_name", "").split(",")[0]
    out = {"address": r.get("display_name", ""), "cc": cc,
           "map": _map_url(lat, lon, nm, cc)}
    c[key] = {"t": time.time(), "v": out}
    _cache_save(c)
    return out


def _haversine(a, b):
    R = 6371000
    la1, lo1 = math.radians(a[0]), math.radians(a[1])
    la2, lo2 = math.radians(b[0]), math.radians(b[1])
    d = 2 * R * math.asin(math.sqrt(
        math.sin((la2 - la1) / 2) ** 2 +
        math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2))
    return d


def route(start, end, mode="driving"):
    """두 지명 사이 길찾기. mode: driving | walking | cycling"""
    a = geocode(start, 1)
    b = geocode(end, 1)
    if not a:
        raise RuntimeError("출발지를 찾지 못했습니다: %s" % start)
    if not b:
        raise RuntimeError("도착지를 찾지 못했습니다: %s" % end)
    prof = {"driving": "driving", "walking": "foot",
            "cycling": "bike", "car": "driving"}.get(mode, "driving")
    url = ("https://router.project-osrm.org/route/v1/%s/%.6f,%.6f;%.6f,%.6f"
           % (prof, a[0]["lon"], a[0]["lat"], b[0]["lon"], b[0]["lat"]))
    j = _get(url, {"overview": "false"})
    if j.get("code") != "Ok" or not j.get("routes"):
        raise RuntimeError("길을 찾지 못했습니다.")
    r = j["routes"][0]
    km = r["distance"] / 1000.0
    mins = r["duration"] / 60.0
    return {"from": a[0]["name"], "to": b[0]["name"],
            "mode": mode, "km": round(km, 1), "minutes": int(round(mins)),
            "straight_km": round(_haversine((a[0]["lat"], a[0]["lon"]),
                                            (b[0]["lat"], b[0]["lon"])) / 1000, 1),
            "map": _map_url(b[0]["lat"], b[0]["lon"], b[0]["name"], b[0].get("cc", ""),
                            start=(a[0]["lat"], a[0]["lon"], a[0]["name"]), mode=mode)}


def nearby(place, kind="식당", radius=500, limit=8):
    """주변 검색. place 는 지명 또는 (lat, lon)."""
    if isinstance(place, (list, tuple)) and len(place) == 2:
        lat, lon = float(place[0]), float(place[1])
        label = reverse(lat, lon)["address"].split(",")[0]
    else:
        g = geocode(place, 1)
        if not g:
            raise RuntimeError("그 장소를 찾지 못했습니다: %s" % place)
        lat, lon, label = g[0]["lat"], g[0]["lon"], g[0]["name"]
    tag = KIND_TAGS.get(kind) or kind
    q = ("[out:json][timeout:25];"
         "node(around:%d,%.6f,%.6f)[%s];out %d;"
         % (int(radius), lat, lon, tag, max(limit * 4, 20)))
    j = None
    last = None
    # 미러를 순서대로 시도한다. 어떤 서버는 200 을 주면서 HTML(대기 페이지)을
    # 돌려주므로 JSON 이고 elements 가 있을 때만 성공으로 본다.
    for host in ("https://overpass.osm.ch/api/interpreter",
                 "https://overpass.kumi.systems/api/interpreter",
                 "https://overpass.private.coffee/api/interpreter",
                 "https://overpass-api.de/api/interpreter"):
        try:
            j = _post(host, {"data": q})
            if isinstance(j, dict) and "elements" in j:
                break
            last = RuntimeError("JSON 아님")
            j = None
        except Exception as e:
            last = e
            j = None
    if j is None:
        raise RuntimeError("주변 검색 서버가 응답하지 않습니다(%s). 잠시 뒤 다시 시도해 주세요."
                           % (type(last).__name__ if last else "빈 응답"))
    try:
        _cc = (reverse(lat, lon).get("cc") or "").upper()
    except Exception:
        _cc = ""
    rows = []
    for e in j.get("elements", []):
        t = e.get("tags") or {}
        name = t.get("name") or t.get("name:ko")
        if not name:
            continue
        d = _haversine((lat, lon), (e["lat"], e["lon"]))
        rows.append({"name": name, "kind": kind, "meters": int(d),
                     "address": ", ".join(filter(None, [t.get("addr:street"),
                                                        t.get("addr:housenumber")])),
                     "phone": t.get("phone") or "",
                     "cc": _cc, "map": _map_url(e["lat"], e["lon"], name, _cc)})
    rows.sort(key=lambda r: r["meters"])
    return {"center": label, "kind": kind, "radius": radius, "items": rows[:limit]}


def where_am_i():
    """맥에는 GPS 가 없다. 저장된 내 지역이나 IP 로 추정한다."""
    st = AGENT / "state" / "place.json"
    if st.exists():
        try:
            d = json.loads(st.read_text())
            if d.get("place"):
                g = geocode(d["place"], 1)
                if g:
                    return {"source": "저장된 내 지역", "place": d["place"],
                            "lat": g[0]["lat"], "lon": g[0]["lon"],
                            "map": g[0]["map"]}
        except Exception:
            pass
    try:
        j = _get("https://ipapi.co/json/", timeout=10)
        city = j.get("city") or ""
        region = j.get("region") or ""
        cc = (j.get("country_code") or "").upper()
        if cc == "KR" and city:
            q = city + (" " + region if region and region != city else "")
        else:
            q = (city + " " + region).strip()
        if q:
            g = geocode(q, 1)
            if g:
                return {"source": "IP 추정(정확하지 않다)", "place": q,
                        "lat": g[0]["lat"], "lon": g[0]["lon"], "map": g[0]["map"]}
    except Exception:
        pass
    return {"source": "알 수 없음", "place": "", "lat": None, "lon": None, "map": ""}


if __name__ == "__main__":
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else "where"
    if cmd == "where":
        print(json.dumps(where_am_i(), ensure_ascii=False, indent=2))
    elif cmd == "geo":
        print(json.dumps(geocode(" ".join(sys.argv[2:])), ensure_ascii=False, indent=2))
    elif cmd == "route":
        print(json.dumps(route(sys.argv[2], sys.argv[3],
                               sys.argv[4] if len(sys.argv) > 4 else "driving"),
                         ensure_ascii=False, indent=2))
    elif cmd == "near":
        print(json.dumps(nearby(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "식당"),
                         ensure_ascii=False, indent=2))
