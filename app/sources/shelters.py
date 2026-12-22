"""ShelterSource: 国土地理院の指定緊急避難場所タイル。仕様 5.3。

全国共通なので、地域ごとの設定はいらない。取ったタイルは data/cache/shelters/ に置く。
"""
import json
from pathlib import Path

import httpx

from app.geo import distance_m, tile_xy

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "data" / "cache" / "shelters"
URL = "https://cyberjapandata.gsi.go.jp/xyz/skhb0{n}/10/{x}/{y}.geojson"
Z = 10

# タイル番号（1〜8）と災害種別
DISASTERS = {
    1: {"key": "flood", "ja": "洪水"},
    2: {"key": "landslide", "ja": "崖崩れ・土石流・地滑り"},
    3: {"key": "storm_surge", "ja": "高潮"},
    4: {"key": "earthquake", "ja": "地震"},
    5: {"key": "tsunami", "ja": "津波"},
    6: {"key": "fire", "ja": "大規模な火事"},
    7: {"key": "inland_flood", "ja": "内水氾濫"},
    8: {"key": "volcano", "ja": "火山現象"},
}
# カードに必ず載せる 4 種別（仕様 7.1）
CARD_DISASTERS = [1, 2, 4, 5]

SOURCE = {
    "name": "国土地理院 指定緊急避難場所データ",
    "url": "https://www.gsi.go.jp/bousaichiri/hinanbasho.html",
    "credit": "出典：国土地理院（指定緊急避難場所データ）",
}


def _tile(n: int, x: int, y: int) -> list[dict]:
    """1 枚のタイルの features。404 は「この範囲に指定なし」で空を返す。"""
    path = CACHE / f"skhb0{n}_{x}_{y}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    r = httpx.get(URL.format(n=n, x=x, y=y), timeout=30)
    if r.status_code == 404:
        features = []
    else:
        r.raise_for_status()
        features = json.loads(r.content.decode("utf-8"))["features"]
    CACHE.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(features, ensure_ascii=False), encoding="utf-8")
    return features


def load_around(lat: float, lon: float) -> list[dict]:
    """地点を含むタイルと周り 8 枚から避難場所を集め、名前と座標で重複を除く。

    返す各要素: name, address, lat, lon, disasters（1〜8 の番号の一覧）
    """
    cx, cy = tile_xy(lat, lon, Z)
    places: dict[tuple, dict] = {}
    for n in DISASTERS:
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for f in _tile(n, cx + dx, cy + dy):
                    plon, plat = f["geometry"]["coordinates"][:2]
                    p = f["properties"]
                    key = (p.get("name"), round(plat, 6), round(plon, 6))
                    if key not in places:
                        places[key] = {
                            "name": p.get("name") or "",
                            "address": p.get("address") or "",
                            "lat": plat,
                            "lon": plon,
                            "disasters": sorted(k for k in DISASTERS if p.get(f"disaster{k}") == 1),
                        }
    return list(places.values())


def nearest_by_disaster(lat: float, lon: float, radius_m: int) -> dict[int, dict | None]:
    """災害種別ごとに、半径 radius_m 以内で一番近い避難場所。なければ None。"""
    places = load_around(lat, lon)
    for p in places:
        p["distance_m"] = distance_m(lat, lon, p["lat"], p["lon"])
    result: dict[int, dict | None] = {}
    for n in DISASTERS:
        cands = [p for p in places if n in p["disasters"] and p["distance_m"] <= radius_m]
        result[n] = min(cands, key=lambda p: p["distance_m"]) if cands else None
    return result


def within(lat: float, lon: float, radius_m: int) -> list[dict]:
    """地図に出す用。半径内の避難場所すべて。"""
    out = []
    for p in load_around(lat, lon):
        d = distance_m(lat, lon, p["lat"], p["lon"])
        if d <= radius_m:
            out.append({**p, "distance_m": d})
    return sorted(out, key=lambda p: p["distance_m"])
