"""歩行経路（OpenStreetMap の道路データ）。停留所から宿、宿から避難場所までの道のりと線を出す。

FOSSGIS が公開している OSRM の徒歩用サーバー（routing.openstreetmap.de/routed-foot）を使う。
呼ぶのはカードを作るときだけで、結果は data/cache/routes/ に残す。閲覧のたびには呼ばない。
取れなかったときは None を返し、呼び出し側は直線距離に戻す。
"""
import hashlib
import json
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "data" / "cache" / "routes"
URL = "https://routing.openstreetmap.de/routed-foot/route/v1/foot/{a_lon},{a_lat};{b_lon},{b_lat}"
SOURCE = {"name": "歩行経路（OpenStreetMap、FOSSGIS の OSRM）", "url": "https://routing.openstreetmap.de/",
          "credit": "歩行経路: © OpenStreetMap contributors（FOSSGIS routing）"}


def walk_route(a_lat: float, a_lon: float, b_lat: float, b_lon: float) -> dict | None:
    """a から b への歩行経路。{"distance_m": 道のり, "coords": [[lat, lon], ...]} か None。"""
    key = hashlib.sha1(f"{a_lat:.6f},{a_lon:.6f};{b_lat:.6f},{b_lon:.6f}".encode()).hexdigest()[:20]
    path = CACHE / f"{key}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    try:
        r = httpx.get(URL.format(a_lat=a_lat, a_lon=a_lon, b_lat=b_lat, b_lon=b_lon),
                      params={"overview": "full", "geometries": "geojson"},
                      headers={"User-Agent": "nangoku-challenge-demo/1.0"}, timeout=20)
        d = r.json()
        if r.status_code != 200 or d.get("code") != "Ok" or not d.get("routes"):
            return None
        route = d["routes"][0]
        out = {"distance_m": route["distance"], "coords": [[lat, lon] for lon, lat in route["geometry"]["coordinates"]]}
    except (httpx.HTTPError, ValueError, KeyError):
        return None
    CACHE.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out), encoding="utf-8")
    time.sleep(0.2)  # 公開サーバーなので、続けて呼ぶときは少し間を空ける
    return out
