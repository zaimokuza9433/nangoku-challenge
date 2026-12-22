"""根拠を集めて fact ID を振る（AI は使わない）。仕様 3、7.1。

表示モードごとに、カードに載せる fact の組を作る。
"""
import hashlib
import json
from datetime import date

from app.geo import bearing8, round10, walk_minutes
from app.sources import shelters

# 表示モードと、先頭に出す災害種別（仕様 4.2）
MODES = {
    "normal": {"ja": "平時", "disasters": shelters.CARD_DISASTERS},
    "alert_water": {"ja": "警報：水害", "disasters": [1, 7, 2]},
    "alert_tsunami": {"ja": "警報：津波", "disasters": [5]},
    "alert_quake": {"ja": "警報：地震", "disasters": [4]},
}


def _shelter_key(p: dict) -> str:
    return f"shelter:{p['name']}:{p['lat']:.5f},{p['lon']:.5f}"


def collect(region: dict, transit, lat: float, lon: float, owner_note: str = "", today: date | None = None) -> dict:
    """全モードで使う根拠の素材を集める。返り値はそのまま保存・ハッシュできる形にする。"""
    today = today or date.today()
    params = region["params"]
    mpm = params["walk_m_per_min"]
    nearest = shelters.nearest_by_disaster(lat, lon, params["shelter_radius_m"])

    shelter_items = []
    for n, p in nearest.items():
        if p:
            shelter_items.append({"disaster": n, "name": p["name"], "address": p["address"], "lat": p["lat"], "lon": p["lon"],
                                  "distance_m": round10(p["distance_m"]), "walk_min": walk_minutes(p["distance_m"], mpm)})
        else:
            shelter_items.append({"disaster": n, "name": None})

    air = transit.airport_direct(lat, lon, params["stop_radius_m"], today)
    if air.get("found"):
        air["walk_distance_m"] = round10(air["walk_distance_m"])
        air["walk_min"] = walk_minutes(air["walk_distance_m"], mpm)
        air["walk_dir"] = bearing8(air["to_lat"], air["to_lon"], lat, lon)  # 降りた停留所から宿への方角
    stops = transit.nearest_stops(lat, lon, params["stop_radius_m"])
    for s in stops:
        s["distance_m"] = round10(s["distance_m"])
        s["walk_min"] = walk_minutes(s["distance_m"], mpm)
        s["name_en"] = s["name_en"] or transit.name_en(s["name"])
        s["walk_dir"] = bearing8(s["lat"], s["lon"], lat, lon)  # 停留所から宿への方角

    return {
        "location": {"lat": lat, "lon": lon},
        # 半径は整数なら整数で持つ（「2.0 km」と出さない）
        "radius": {"stop_m": params["stop_radius_m"], "shelter_km": round(params["shelter_radius_m"] / 1000, 1) if params["shelter_radius_m"] % 1000 else params["shelter_radius_m"] // 1000},
        "shelters": shelter_items,
        "airport": air,
        "stops": stops,
        "owner_note": owner_note.strip(),
        "sources": [shelters.SOURCE] + [
            {"name": f"{f.operator} {f.label}（GTFS-JP）", "url": "https://gtfs-data.jp/", "credit": f"{f.operator}（CC BY 4.0）",
             "feed_version": f.version.get("feed_version", ""), "feed_end_date": f.version.get("feed_end_date", "")}
            for f in transit.feeds
        ],
        "collected_on": today.isoformat(),
    }


def facts_for_mode(raw: dict, mode: str) -> list[dict]:
    """1 つの表示モードのカードに載せる fact の一覧。ID は F1, F2, … の順。"""
    facts: list[dict] = []

    def add(kind: str, key: str, **data) -> None:
        facts.append({"id": f"F{len(facts) + 1}", "kind": kind, "key": key, **data})

    if mode != "normal":
        add("alert", f"alert:{mode}", alert=mode, alert_ja=MODES[mode]["ja"])

    # 避難場所: 同じ場所は災害種別をまとめる（仕様 7.1）
    wanted = MODES[mode]["disasters"]
    grouped: dict[str, dict] = {}
    missing = []
    for s in raw["shelters"]:
        if s["disaster"] not in wanted:
            continue
        if s["name"] is None:
            missing.append(shelters.DISASTERS[s["disaster"]]["ja"])
            continue
        k = _shelter_key(s)
        g = grouped.setdefault(k, {**s, "disasters": []})
        g["disasters"].append(shelters.DISASTERS[s["disaster"]]["ja"])
    # 並び順はモードの災害種別の順
    order = {shelters.DISASTERS[n]["ja"]: i for i, n in enumerate(wanted)}
    for k, g in sorted(grouped.items(), key=lambda kv: min(order[d] for d in kv[1]["disasters"])):
        add("shelter", k, name=g["name"], disasters=g["disasters"], distance_m=g["distance_m"], walk_min=g["walk_min"],
            straight_line=True, source="国土地理院")
    if missing:
        add("shelter_none", "shelter_none:" + ",".join(missing), disasters=missing, radius_km=raw["radius"]["shelter_km"],
            note="近くに指定なし。市町村の案内を確認")

    if mode == "normal":
        a = raw["airport"]
        if a.get("found"):
            add("airport_direct", f"airport:{a['to']}", **{"from": a["from"], "from_en": a["from_en"], "to": a["to"], "to_en": a["to_en"],
                "minutes": a["minutes"], "trips_per_weekday": a["trips_per_day"], "walk_m": a["walk_distance_m"], "walk_min": a["walk_min"],
                "walk_dir": a["walk_dir"],
                "operators": a["operators"], "straight_line": True})
        else:
            add("airport_none", "airport:none", **{"from": a["from"], "from_en": a["from_en"], "radius_m": raw["radius"]["stop_m"]})
        for s in raw["stops"]:
            add("stop", f"stop:{s['kind']}:{s['name']}", mode_of_transport=s["label"], name=s["name"], name_en=s["name_en"],
                walk_m=s["distance_m"], walk_min=s["walk_min"], walk_dir=s["walk_dir"], straight_line=True)
        if raw["owner_note"]:
            add("owner_note", "owner_note", text=raw["owner_note"], source="宿より")
    return facts


def facts_hash(facts: list[dict]) -> str:
    return hashlib.sha256(json.dumps(facts, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def map_points(raw: dict) -> list[dict]:
    """カードの地図に出す点。fact の key と同じキーで引けるようにする。

    座標は AI に渡さない（facts には入れない）。地図を描くためだけに使う。
    """
    pts = [{"key": "inn", "kind": "inn", **raw["location"]}]
    for s in raw["shelters"]:
        if s["name"]:
            k = _shelter_key(s)
            if not any(p["key"] == k for p in pts):
                pts.append({"key": k, "kind": "shelter", "lat": s["lat"], "lon": s["lon"]})
    for s in raw["stops"]:
        pts.append({"key": f"stop:{s['kind']}:{s['name']}", "kind": s["kind"], "lat": s["lat"], "lon": s["lon"]})
    a = raw["airport"]
    if a.get("found"):
        pts.append({"key": f"airport:{a['to']}", "kind": "airport_stop", "lat": a["to_lat"], "lon": a["to_lon"]})
    return pts
