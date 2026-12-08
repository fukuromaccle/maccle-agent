#!/usr/bin/env python3
"""날씨 — Open-Meteo(무료, 키 불필요).

지역은 설정 탭에서 저장한 값(`~/agent/state/place.json`)을 쓴다.
없으면 IP 로 대략 위치를 잡고, 그것도 안 되면 서울로 둔다.
"""
import json
import os
import time
from pathlib import Path

import httpx

import paths as _paths
AGENT = _paths.HOME
STATE = AGENT / "state"
STATE.mkdir(parents=True, exist_ok=True)
PLACE = STATE / "place.json"

# 자주 쓰는 한국 지역 좌표(이름으로 바로 찾을 때)
KNOWN = {
    "서울": (37.5665, 126.9780), "부산": (35.1796, 129.0756),
    "대구": (35.8714, 128.6014), "인천": (37.4563, 126.7052),
    "광주": (35.1595, 126.8526), "대전": (36.3504, 127.3845),
    "울산": (35.5384, 129.3114), "세종": (36.4800, 127.2890),
    "수원": (37.2636, 127.0286), "성남": (37.4200, 127.1265),
    "고양": (37.6584, 126.8320), "용인": (37.2411, 127.1776),
    "청주": (36.6424, 127.4890), "전주": (35.8242, 127.1480),
    "천안": (36.8151, 127.1139), "창원": (35.2281, 128.6811),
    "제주": (33.4996, 126.5312), "춘천": (37.8813, 127.7300),
    "강릉": (37.7519, 128.8761), "포항": (36.0190, 129.3435),
    "부천": (37.5035, 126.7660), "중동": (37.5035, 126.7660),
    "일산": (37.6584, 126.7695), "분당": (37.3595, 127.1052),
    "판교": (37.3947, 127.1112), "송도": (37.3825, 126.6565),
}

WCODE = {
    0: "맑음", 1: "대체로 맑음", 2: "구름 조금", 3: "흐림",
    45: "안개", 48: "서리 안개",
    51: "약한 이슬비", 53: "이슬비", 55: "강한 이슬비",
    56: "어는 이슬비", 57: "강한 어는 이슬비",
    61: "약한 비", 63: "비", 65: "강한 비",
    66: "어는 비", 67: "강한 어는 비",
    71: "약한 눈", 73: "눈", 75: "많은 눈", 77: "싸락눈",
    80: "약한 소나기", 81: "소나기", 82: "강한 소나기",
    85: "약한 눈 소나기", 86: "눈 소나기",
    95: "천둥번개", 96: "천둥번개·우박", 99: "강한 천둥번개·우박",
}


def get_place():
    """저장된 지역. 없으면 IP 로 추정."""
    if PLACE.exists():
        try:
            d = json.loads(PLACE.read_text())
            if d.get("lat") and d.get("lon"):
                return d
        except Exception:
            pass
    try:
        with httpx.Client(timeout=8) as c:
            r = c.get("https://ipapi.co/json/")
            if r.status_code == 200:
                d = r.json()
                if d.get("latitude"):
                    p = {"name": d.get("city") or d.get("region") or "현재 위치",
                         "lat": float(d["latitude"]), "lon": float(d["longitude"]),
                         "auto": True}
                    return p
    except Exception:
        pass
    return {"name": "서울", "lat": 37.5665, "lon": 126.9780, "auto": True}


def set_place(name):
    name = (name or "").strip()
    if not name:
        raise ValueError("지역 이름이 비어 있습니다.")
    for k, (lat, lon) in KNOWN.items():
        if k in name:
            d = {"name": name, "lat": lat, "lon": lon}
            PLACE.write_text(json.dumps(d, ensure_ascii=False))
            return d
    # 좌표를 직접 준 경우 "37.5,127.0"
    if "," in name:
        try:
            a, b = name.split(",")[:2]
            d = {"name": name, "lat": float(a), "lon": float(b)}
            PLACE.write_text(json.dumps(d, ensure_ascii=False))
            return d
        except Exception:
            pass
    # 지오코딩(Open-Meteo)
    with httpx.Client(timeout=15) as c:
        r = c.get("https://geocoding-api.open-meteo.com/v1/search",
                  params={"name": name, "count": 1, "language": "ko"})
        if r.status_code == 200:
            res = (r.json().get("results") or [])
            if res:
                g = res[0]
                d = {"name": g.get("name") or name, "lat": g["latitude"],
                     "lon": g["longitude"]}
                PLACE.write_text(json.dumps(d, ensure_ascii=False))
                return d
    raise ValueError("'%s' 위치를 찾지 못했습니다. 동네 이름이나 '위도,경도'로 알려 주세요." % name)


def report(place_name=None, days=3):
    """지금 날씨 + 오늘·내일 요약."""
    if place_name:
        p = set_place(place_name)
    else:
        p = get_place()
    with httpx.Client(timeout=20) as c:
        r = c.get("https://api.open-meteo.com/v1/forecast", params={
            "latitude": p["lat"], "longitude": p["lon"],
            "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m,relative_humidity_2m",
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code",
            "timezone": "Asia/Seoul", "forecast_days": min(int(days or 3), 7),
        })
    if r.status_code != 200:
        raise RuntimeError("날씨를 받지 못했습니다(HTTP %s)" % r.status_code)
    d = r.json()
    cur = d.get("current") or {}
    daily = d.get("daily") or {}
    days_out = []
    for i, day in enumerate(daily.get("time") or []):
        days_out.append({
            "date": day,
            "min": daily["temperature_2m_min"][i],
            "max": daily["temperature_2m_max"][i],
            "rain": daily["precipitation_probability_max"][i],
            "sky": WCODE.get(daily["weather_code"][i], "알 수 없음"),
        })
    return {
        "place": p["name"],
        "now": {
            "temp": cur.get("temperature_2m"),
            "feels": cur.get("apparent_temperature"),
            "sky": WCODE.get(cur.get("weather_code"), "알 수 없음"),
            "wind": cur.get("wind_speed_10m"),
            "humidity": cur.get("relative_humidity_2m"),
        },
        "days": days_out,
    }


def as_text(place_name=None, days=3):
    d = report(place_name, days)
    n = d["now"]
    lines = ["[%s] 지금 %s, %s°C (체감 %s°C)" % (
        d["place"], n["sky"], n["temp"], n["feels"]),
        "습도 %s%%, 바람 %s km/h" % (n["humidity"], n["wind"])]
    for day in d["days"]:
        lines.append("%s: %s, %s~%s°C, 강수 %s%%" % (
            day["date"], day["sky"], day["min"], day["max"], day["rain"]))
    return "\n".join(lines)


if __name__ == "__main__":
    import sys
    print(as_text(" ".join(sys.argv[1:]) or None))
