# -*- coding: utf-8 -*-
"""GitHub Actions에서 실행: 오피넷 가격을 받아 site/data/*.json 을 만든다."""
import json
import math
import os
import sys

import app

OUT = os.path.join(app.HERE, "site", "data")


def grid(stations):
    """부산 주유소 주변을 반경 5km 원으로 빈틈없이 덮는 지점들 (7km 간격)."""
    pts = []
    for i in range(8):
        for j in range(8):
            lat, lon = 34.98 + i * 0.063, 128.76 + j * 0.077
            if any(math.hypot((s["lat"] - lat) * 111, (s["lon"] - lon) * 91) < 6
                   for s in stations if s["lat"]):
                pts.append((lat, lon))
    return pts


def main():
    if not app.get_key():
        sys.exit("OPINET_KEY 가 없습니다. 저장소 Secrets에 등록해 주세요.")
    os.makedirs(OUT, exist_ok=True)
    for fuel in app.FUELS:
        d = app.get_prices(fuel, force=True)
        if d.get("error"):
            sys.exit(f"{fuel}: {d['error']}")
        pts = grid(d["stations"])
        known = {s["id"] for s in d["stations"]}
        d["extra"] = [s for s in app.get_near(fuel, pts) if s["id"] not in known]
        with open(os.path.join(OUT, fuel + ".json"), "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, separators=(",", ":"))
        print(fuel, d["date"], d["time"], "부산", len(d["stations"]), "그 외", len(d["extra"]),
              "지점", len(pts), "최저", d["stations"][0]["price"], "평균", d["avg"])


if __name__ == "__main__":
    try:
        main()
    except app.ApiError as e:
        sys.exit(str(e))
