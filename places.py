"""앱에서 쓰는 장소·길 이름·건물번호 목록(site/places.json)을 만든다.
자료: OpenStreetMap (ODbL). 사용: python places.py busan.osm.pbf
"""
import json, re, sys
from collections import defaultdict
import osmium

BOX = (128.75, 34.95, 129.32, 35.42)
KEYS = ("amenity", "shop", "tourism", "leisure", "office", "place", "aeroway", "building", "landuse", "natural", "healthcare", "historic", "industrial", "man_made")
SKIP = {"bus_stop", "parking_entrance", "vending_machine", "toilets", "bicycle_parking", "bench", "fuel", "charging_station", "atm", "recycling", "country", "state", "tree", "water", "coastline", "bay"}
MAIN = {"hospital", "university", "aerodrome", "borough", "city", "county", "town", "suburb", "quarter", "neighbourhood", "department_store", "mall", "beach", "stadium", "townhall", "conference_centre"}
places, roads, numbers, bounds = [], defaultdict(list), defaultdict(dict), []


# 원자료에 한글 이름이 없거나, 흔히 부르는 이름이 달라 빠지는 곳
EXTRA = [
    ("부산대학교", 35.23435, 129.07841), ("태종대", 35.05851, 129.08769), ("덕천교차로", 35.21011, 129.00539),
    ("부산본부세관", 35.10484, 129.03855), ("부산세관", 35.10484, 129.03855), ("사하구청", 35.10298, 128.97504),
]
SAME = {"노포터미널": "부산종합버스터미널", "서부터미널": "부산서부시외버스터미널", "사상터미널": "부산서부시외버스터미널"}


def ko(tags):
    n = tags.get("name:ko") or tags.get("name") or ""
    n = re.sub(r"\s*\([^가-힣]*\)", "", n).strip()
    return n if re.search("[가-힣]", n) or re.search("[A-Za-z]", n) else ""


def inside(lon, lat, ring):
    hit, j = False, len(ring) - 1
    for i in range(len(ring)):
        (x1, y1), (x2, y2) = ring[i], ring[j]
        if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
            hit = not hit
        j = i
    return hit


class Read(osmium.SimpleHandler):
    def add(self, t, lat, lon):
        if not (BOX[0] <= lon <= BOX[2] and BOX[1] <= lat <= BOX[3]):
            return
        st, no = re.sub(r"\s*\(.*?\)", "", t.get("addr:street") or ""), t.get("addr:housenumber")
        if st and no and re.fullmatch(r"(지하 ?)?\d+(-\d+)?", no):
            numbers[st.strip()].setdefault((round(lat, 1), round(lon, 1), re.sub(r"\D*(\d.*)", r"\1", no)), (lat, lon))
        n = ko(t)
        if not n:
            return
        if t.get("railway") in ("station", "halt"):
            if not t.get("station") == "miniature":
                places.append((n if n.endswith("역") else n + "역", lat, lon, 4, st, no))
            return
        if t.get("highway") == "motorway_junction":
            places.append((n if re.search("IC|JC|나들목|분기점", n) else n + " 나들목", lat, lon, 2, st, no))
            return
        for k in KEYS:
            v = t.get(k)
            if v and v not in SKIP:
                places.append((n, lat, lon, 3 if v in MAIN else 1 if k == "building" else 2, st, no))
                return

    def node(self, o):
        if o.tags:
            self.add(o.tags, o.location.lat, o.location.lon)

    def way(self, o):
        t = o.tags
        if not t:
            return
        p = [(n.location.lat, n.location.lon) for n in o.nodes if n.location.valid()]
        if not p:
            return
        if t.get("highway"):
            n = ko(t)
            if n and t["highway"] not in ("footway", "path", "steps", "cycleway", "platform"):
                roads[n].append(p[len(p) // 2])
            return
        if not o.is_closed():
            return
        self.add(t, sum(x[0] for x in p) / len(p), sum(x[1] for x in p) / len(p))

    def area(self, a):
        t = a.tags
        if a.from_way():
            return
        rings = [[(n.lon, n.lat) for n in r] for r in a.outer_rings()]
        if t.get("boundary") == "administrative":
            if t.get("admin_level") in ("4", "6", "7", "8", "10") and ko(t):
                xs, ys = [x for r in rings for x, _ in r], [y for r in rings for _, y in r]
                bounds.append((int(t["admin_level"]), ko(t), min(xs), min(ys), max(xs), max(ys), rings))
        elif rings:
            r = max(rings, key=len)
            self.add(t, sum(y for _, y in r) / len(r), sum(x for x, _ in r) / len(r))


def area_of(lat, lon):
    found = {}
    for lv, n, x1, y1, x2, y2, rings in bounds:
        if lv not in found and x1 <= lon <= x2 and y1 <= lat <= y2 and any(inside(lon, lat, r) for r in rings):
            found[lv] = n
    top = found.get(4, "")
    names = [re.sub("광역시|특별시", "", top)] if re.search("광역시|특별시", top) else []
    names += [found[lv] for lv in (6, 7, 8) if lv in found]
    return " ".join(dict.fromkeys(names))


def main():
    Read().apply_file(sys.argv[1], locations=True)
    places.extend((n, lat, lon, 3, None, None) for n, lat, lon in EXTRA)
    places.extend((a, *p[1:]) for a, b in SAME.items() for p in places[:] if p[0] == b)
    areas, index = [], {}

    def aid(lat, lon):
        a = area_of(lat, lon)
        if a not in index:
            index[a] = len(areas)
            areas.append(a)
        return index[a]

    r5 = lambda v: round(v, 5)
    near = lambda a, b: abs(a[0] - b[0]) < .006 and abs(a[1] - b[1]) < .007
    out, seen = [], defaultdict(list)
    for n, lat, lon, w, st, no in sorted(places, key=lambda p: -p[3]):
        if len(n) < 2 or any(near(q, (lat, lon)) for q in seen[n]):
            continue
        seen[n].append((lat, lon))
        out.append([n, r5(lat), r5(lon), w, aid(lat, lon), f"{st} {no}" if st and no else st or ""])
    rd = []
    for n, pts in roads.items():
        groups = defaultdict(list)
        for p in pts:
            if BOX[0] <= p[1] <= BOX[2] and BOX[1] <= p[0] <= BOX[3]:
                groups[areas[aid(*p)].split(" ")[0]].append(p)
        for g in groups.values():
            my, mx = sum(p[0] for p in g) / len(g), sum(p[1] for p in g) / len(g)
            c = min(g, key=lambda p: (p[0] - my) ** 2 + (p[1] - mx) ** 2)
            rd.append([n, r5(c[0]), r5(c[1]), aid(*c)])
    num = {s: [[k[2], r5(p[0]), r5(p[1])] for k, p in v.items()] for s, v in numbers.items()}
    if len(out) < 3000 or len(rd) < 1000 or len(bounds) < 50:
        sys.exit(f"자료가 너무 적습니다: 장소 {len(out)}, 길 {len(rd)}, 경계 {len(bounds)}")
    with open("site/places.json", "w", encoding="utf-8", newline="\n") as f:
        json.dump({"areas": areas, "places": out, "roads": rd, "numbers": num}, f, ensure_ascii=False, separators=(",", ":"))
    print("장소", len(out), "길", len(rd), "건물번호", sum(map(len, num.values())), "경계", len(bounds))


main()
