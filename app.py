# -*- coding: utf-8 -*-
"""부산 주유소 최저가 - 오피넷(한국석유공사) 공식 API 조회 앱. 표준 라이브러리만 사용."""
import datetime as dt
import json
import math
import os
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("GAS_DATA_DIR") or os.path.join(HERE, "data")
API = os.environ.get("GAS_API_BASE") or "https://www.opinet.co.kr/api/"
PORT = int(os.environ.get("GAS_PORT") or 8765)
SIDO = "10"  # 부산
FUELS = ("B027", "D047", "B034")  # 휘발유, 경유, 고급휘발유
STALE_SEC = 6 * 3600      # 이 시간이 지나거나 날짜가 바뀌면 다시 조회
RETRY_SEC = 30 * 60       # 자동 조회 실패 뒤 다시 시도할 때까지
MANUAL_GAP_SEC = 60       # 새로고침 연타 방지
KEEP_DAYS = 90

locks = {f: threading.Lock() for f in FUELS}
config_lock = threading.Lock()
last_fail = {}


class ApiError(Exception):
    pass


def path(name):
    return os.path.join(DATA, name)


def load(name, default):
    try:
        with open(path(name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save(name, obj):
    os.makedirs(DATA, exist_ok=True)
    tmp = path(name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, path(name))


def get_key():
    return os.environ.get("OPINET_KEY") or load("config.json", {}).get("certkey", "")


# ---------- 좌표 변환: 오피넷 KATEC -> 위경도(WGS84) ----------
def katec_to_wgs84(x, y):
    a, f = 6377397.155, 1 / 299.1528128  # Bessel 1841
    e2 = 2 * f - f * f
    ep2 = e2 / (1 - e2)
    k0, lat0, lon0 = 0.9999, math.radians(38), math.radians(128)

    def arc(p):
        return a * ((1 - e2 / 4 - 3 * e2**2 / 64 - 5 * e2**3 / 256) * p
                    - (3 * e2 / 8 + 3 * e2**2 / 32 + 45 * e2**3 / 1024) * math.sin(2 * p)
                    + (15 * e2**2 / 256 + 45 * e2**3 / 1024) * math.sin(4 * p)
                    - (35 * e2**3 / 3072) * math.sin(6 * p))

    m = arc(lat0) + (y - 600000) / k0
    mu = m / (a * (1 - e2 / 4 - 3 * e2**2 / 64 - 5 * e2**3 / 256))
    e1 = (1 - math.sqrt(1 - e2)) / (1 + math.sqrt(1 - e2))
    p1 = (mu + (3 * e1 / 2 - 27 * e1**3 / 32) * math.sin(2 * mu)
          + (21 * e1**2 / 16 - 55 * e1**4 / 32) * math.sin(4 * mu)
          + (151 * e1**3 / 96) * math.sin(6 * mu))
    s, c, t = math.sin(p1), math.cos(p1), math.tan(p1)
    c1, t1 = ep2 * c * c, t * t
    n1 = a / math.sqrt(1 - e2 * s * s)
    r1 = a * (1 - e2) / (1 - e2 * s * s) ** 1.5
    d = (x - 400000) / (n1 * k0)
    lat = p1 - (n1 * t / r1) * (d**2 / 2 - (5 + 3 * t1 + 10 * c1 - 4 * c1**2 - 9 * ep2) * d**4 / 24)
    lon = lon0 + (d - (1 + 2 * t1 + c1) * d**3 / 6) / c

    n = a / math.sqrt(1 - e2 * math.sin(lat) ** 2)
    X = n * math.cos(lat) * math.cos(lon)
    Y = n * math.cos(lat) * math.sin(lon)
    Z = n * (1 - e2) * math.sin(lat)
    sec = math.pi / 648000
    rx, ry, rz, k = 1.16 * sec, -2.31 * sec, -1.63 * sec, 1 + 6.43e-6
    X2 = -115.80 + k * (X - rz * Y + ry * Z)
    Y2 = 474.99 + k * (rz * X + Y - rx * Z)
    Z2 = 674.11 + k * (-ry * X + rx * Y + Z)

    a2, f2 = 6378137.0, 1 / 298.257223563
    q2 = 2 * f2 - f2 * f2
    p = math.hypot(X2, Y2)
    lat = math.atan2(Z2, p * (1 - q2))
    for _ in range(6):
        n = a2 / math.sqrt(1 - q2 * math.sin(lat) ** 2)
        lat = math.atan2(Z2 + q2 * n * math.sin(lat), p)
    return round(math.degrees(lat), 6), round(math.degrees(math.atan2(Y2, X2)), 6)


def wgs84_to_katec(lat, lon):
    """위 변환을 거꾸로 맞춰 가며 구한다 (오차 1m 미만)."""
    x, y = 400000.0, 600000.0
    for _ in range(12):
        la, lo = katec_to_wgs84(x, y)
        y += (lat - la) * 111000
        x += (lon - lo) * 111320 * math.cos(math.radians(lat))
    return x, y


# ---------- 오피넷 조회 ----------
def call(op, key, **params):
    params.update(out="json", certkey=key)
    url = API + op + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    for attempt in (1, 2):
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                body = r.read().decode("utf-8", "replace")
            return json.loads(body, strict=False)["RESULT"]["OIL"]
        except (ValueError, KeyError, TypeError):
            raise ApiError("오피넷 응답을 읽지 못했습니다. 잠시 뒤 다시 시도해 주세요.") from None
        except OSError:  # 주소에 인증키가 들어 있으므로 원래 오류 문구는 내보내지 않는다
            if attempt == 2:
                raise ApiError("오피넷에 연결하지 못했습니다. 인터넷 연결을 확인해 주세요.") from None
            time.sleep(1)


def get_areas(key):
    areas = load("areas.json", None)
    if not areas:
        rows = call("areaCode.do", key, area=SIDO)
        if not rows:
            raise ApiError("오피넷이 빈 결과를 보냈습니다. 인증키가 맞는지, 하루 이용 한도를 넘지 않았는지 확인해 주세요.")
        areas = [{"cd": r["AREA_CD"], "nm": r["AREA_NM"]} for r in rows]
        save("areas.json", areas)
    for a in areas:
        a["nm"] = a["nm"].removeprefix("부산 ").strip()
        if a["nm"] == "진구":
            a["nm"] = "부산진구"
    return areas


def fetch(fuel, key):
    areas = get_areas(key)
    with ThreadPoolExecutor(4) as ex:
        per_area = list(ex.map(
            lambda a: call("lowTop10.do", key, prodcd=fuel, area=a["cd"], cnt=20), areas))
    stations = {}
    for area, rows in zip(areas, per_area):
        for r in rows:
            price = int(float(r.get("PRICE") or 0))
            if price <= 0:
                continue
            try:
                lat, lon = katec_to_wgs84(float(r["GIS_X_COOR"]), float(r["GIS_Y_COOR"]))
            except (KeyError, TypeError, ValueError):
                lat = lon = None
            stations[r["UNI_ID"]] = {
                "id": r["UNI_ID"], "name": r["OS_NM"], "price": price,
                "brand": r.get("POLL_DIV_CD") or r.get("POLL_DIV_CO") or "ETC",
                "addr": r.get("NEW_ADR") or r.get("VAN_ADR") or "",
                "gu": area["nm"], "lat": lat, "lon": lon,
            }
    if not stations:
        raise ApiError("오피넷이 빈 결과를 보냈습니다. 인증키가 맞는지, 하루 이용 한도를 넘지 않았는지 확인해 주세요.")
    avg = call("avgSidoPrice.do", key, sido=SIDO, prodcd=fuel)
    avg = next((r for r in avg if r.get("PRODCD") == fuel), None)
    now = dt.datetime.now()
    result = {
        "fuel": fuel, "ts": time.time(), "date": now.strftime("%Y-%m-%d"),
        "time": now.strftime("%H:%M"), "areas": [a["nm"] for a in areas],
        "avg": float(avg["PRICE"]) if avg else None,
        "avgDiff": float(avg["DIFF"]) if avg else None,
        "stations": sorted(stations.values(), key=lambda s: (s["price"], s["name"])),
    }
    hist = load(f"history_{fuel}.json", {})
    hist[result["date"]] = {"avg": result["avg"], "min": result["stations"][0]["price"],
                            "prices": {s["id"]: s["price"] for s in result["stations"]}}
    save(f"history_{fuel}.json", {d: hist[d] for d in sorted(hist)[-KEEP_DAYS:]})
    save(f"latest_{fuel}.json", result)
    return result


def is_stale(d):
    return (not d or d["date"] != dt.date.today().isoformat()
            or time.time() - d["ts"] > STALE_SEC)


def get_prices(fuel, force=False):
    """저장된 가격을 돌려주고, 오래됐으면 먼저 새로 조회한다. 실패하면 지난 가격 + 오류 문구."""
    with locks[fuel]:
        data = load(f"latest_{fuel}.json", None)
        error = None
        if force:
            need = not data or time.time() - data["ts"] > MANUAL_GAP_SEC
        else:
            need = is_stale(data)
            if need and time.time() - last_fail.get(fuel, (0, ""))[0] < RETRY_SEC:
                need, error = False, last_fail[fuel][1]
        if need:
            try:
                data = fetch(fuel, get_key())
                last_fail.pop(fuel, None)
            except ApiError as e:
                error = str(e)
            except Exception as e:  # 예상 밖의 응답 형식
                error = f"가격을 처리하지 못했습니다 ({type(e).__name__})."
            if error:
                last_fail[fuel] = (time.time(), error)
        if not data:
            return {"error": error or "가격이 없습니다."}
        hist = load(f"history_{fuel}.json", {})
        prev = [d for d in sorted(hist) if d < data["date"]]
        old = hist[prev[-1]]["prices"] if prev else {}
        for s in data["stations"]:
            s["diff"] = s["price"] - old[s["id"]] if s["id"] in old else None
        data["prevDate"] = prev[-1] if prev else None
        data["trend"] = [{"date": d, "avg": h["avg"], "min": h["min"]}
                         for d, h in sorted(hist.items())][-30:]
        data["error"] = error
        data["stale"] = is_stale(data)
        return data


near_cache = {}
MAX_POINTS = 60


def around(fuel, point, key):
    """한 지점 반경 5km 안의 모든 주유소. 같은 자리는 1시간 동안 다시 묻지 않는다."""
    lat, lon = round(point[0], 3), round(point[1], 3)
    hit = near_cache.get((fuel, lat, lon))
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    x, y = wgs84_to_katec(lat, lon)
    rows = call("aroundAll.do", key, x=round(x, 1), y=round(y, 1), radius=5000, sort=1, prodcd=fuel)
    if len(near_cache) > 500:
        near_cache.clear()
    near_cache[(fuel, lat, lon)] = (time.time(), rows)
    return rows


def get_near(fuel, points):
    key = get_key()
    with ThreadPoolExecutor(4) as ex:
        groups = list(ex.map(lambda p: around(fuel, p, key), points))
    known = {s["id"]: s for s in load(f"latest_{fuel}.json", {}).get("stations", [])}
    out = {}
    for r in (r for g in groups for r in g):
        try:
            price = int(float(r["PRICE"]))
            lat, lon = katec_to_wgs84(float(r["GIS_X_COOR"]), float(r["GIS_Y_COOR"]))
        except (KeyError, TypeError, ValueError):
            continue
        if price <= 0:
            continue
        k = known.get(r["UNI_ID"], {})
        out[r["UNI_ID"]] = {
            "id": r["UNI_ID"], "name": r["OS_NM"], "price": price,
            "brand": r.get("POLL_DIV_CD") or r.get("POLL_DIV_CO") or "ETC",
            "addr": k.get("addr", ""), "gu": k.get("gu"), "lat": lat, "lon": lon}
    return list(out.values())


def korea_point(p):
    lat, lon = float(p[0]), float(p[1])
    if not (32 < lat < 39.5 and 123 < lon < 132.5):
        raise ValueError
    return lat, lon


def background():
    """앱이 켜져 있는 동안 휘발유와, 한 번이라도 본 유종을 자동 갱신한다."""
    while True:
        try:
            if get_key():
                for fuel in FUELS:
                    if fuel == "B027" or os.path.exists(path(f"latest_{fuel}.json")):
                        get_prices(fuel)
        except Exception:
            pass
        time.sleep(600)


# ---------- 화면 서버 (이 PC에서만 접속 가능) ----------
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, body, ctype="application/json; charset=utf-8", code=200):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def local(self):
        ok = self.headers.get("Host") in (f"localhost:{PORT}", f"127.0.0.1:{PORT}")
        if not ok:
            self.reply({"error": "forbidden"}, code=403)
        return ok

    def do_GET(self):
        if not self.local():
            return
        u = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        if u.path == "/":
            with open(os.path.join(HERE, "site", "index.html"), "rb") as f:
                self.reply(f.read(), "text/html; charset=utf-8")
        elif u.path == "/places.json":
            with open(os.path.join(HERE, "site", "places.json"), "rb") as f:
                self.reply(f.read(), "application/json; charset=utf-8")
        elif u.path == "/api/prices" and q.get("fuel") in FUELS:
            if not get_key():
                self.reply({"needKey": True})
            else:
                self.reply(get_prices(q["fuel"], q.get("force") == "1"))
        else:
            self.reply({"error": "not found"}, code=404)

    def do_POST(self):
        if not self.local():
            return
        if self.headers.get("Content-Type") != "application/json":
            return self.reply({"error": "not found"}, code=404)
        try:
            size = min(int(self.headers.get("Content-Length") or 0), 20000)
            body = json.loads(self.rfile.read(size))
            if self.path == "/api/near" and body["fuel"] in FUELS:
                points = [korea_point(p) for p in body["points"]]
                if not 0 < len(points) <= MAX_POINTS:
                    return self.reply({"error": "경로가 너무 깁니다. 더 가까운 곳으로 나누어 찾아 주세요."})
                return self.reply({"stations": get_near(body["fuel"], points)})
            if self.path == "/api/key":
                return self.save_key(str(body["key"]).strip())
        except ApiError as e:
            return self.reply({"error": str(e)})
        except (ValueError, KeyError, TypeError, IndexError):
            return self.reply({"error": "입력한 값이나 받은 자료를 읽지 못했습니다."})
        self.reply({"error": "not found"}, code=404)

    def save_key(self, key):
        if not key.isalnum():
            return self.reply({"error": "인증키는 영문과 숫자로만 되어 있습니다. 다시 확인해 주세요."})
        try:
            rows = call("areaCode.do", key, area=SIDO)
        except ApiError as e:
            return self.reply({"error": str(e)})
        if not rows:
            return self.reply({"error": "오피넷이 이 인증키로 결과를 주지 않았습니다. 키를 다시 확인해 주세요."})
        with config_lock:
            save("config.json", {"certkey": key})
        last_fail.clear()
        self.reply({"ok": True})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # 윈도우에서 두 번 켜지는 것을 막는다


def main():
    url = f"http://localhost:{PORT}/"
    quiet = "--no-browser" in sys.argv
    try:
        server = Server(("127.0.0.1", PORT), Handler)
    except OSError:  # 이미 켜져 있으면 화면만 연다
        if not quiet:
            webbrowser.open(url)
        return
    threading.Thread(target=background, daemon=True).start()
    if not quiet:
        webbrowser.open(url)
    server.serve_forever()


if __name__ == "__main__":
    main()
