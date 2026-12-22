"""TransitSource（GTFS-JP 版）: 最寄りの停留所と、空港からの直通便。仕様 5.4、7.1。

起動時に data/gtfs/*.zip をメモリに読み込む。取り込みは scripts/fetch_data.py。
"""
import csv
import io
import json
import statistics
import zipfile
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from app.geo import distance_m

ROOT = Path(__file__).resolve().parents[2]
GTFS_DIR = ROOT / "data" / "gtfs"
WEEKDAY_COLS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def _secs(t: str) -> int:
    h, m, s = (int(v) for v in t.split(":"))
    return h * 3600 + m * 60 + s


@dataclass
class Feed:
    key: str
    kind: str  # airport / tram / bus
    label: str
    operator: str
    stops: dict = field(default_factory=dict)  # stop_id -> {name, lat, lon}
    names_en: dict = field(default_factory=dict)  # 日本語名 -> 英語（なければローマ字）
    trips: dict = field(default_factory=dict)  # trip_id -> service_id
    stop_times: dict = field(default_factory=dict)  # trip_id -> [(seq, stop_id, arr, dep, pickup, dropoff)]
    calendar: list = field(default_factory=list)
    calendar_dates: list = field(default_factory=list)
    version: dict = field(default_factory=dict)

    def active_services(self, d: date) -> set[str]:
        """その日に走るサービス ID（calendar と calendar_dates を合わせる）。"""
        ds = d.strftime("%Y%m%d")
        col = WEEKDAY_COLS[d.weekday()]
        active = {c["service_id"] for c in self.calendar if c["start_date"] <= ds <= c["end_date"] and c[col] == "1"}
        for cd in self.calendar_dates:
            if cd["date"] == ds:
                if cd["exception_type"] == "1":
                    active.add(cd["service_id"])
                elif cd["exception_type"] == "2":
                    active.discard(cd["service_id"])
        return active


def _read(z: zipfile.ZipFile, name: str) -> list[dict]:
    if name not in z.namelist():
        return []
    return list(csv.DictReader(io.TextIOWrapper(z.open(name), encoding="utf-8-sig")))


def load_feed(cfg: dict, versions: dict) -> Feed:
    z = zipfile.ZipFile(GTFS_DIR / f"{cfg['key']}.zip")
    feed = Feed(key=cfg["key"], kind=cfg["kind"], label=cfg["label"], operator=cfg["operator"], version=versions.get(cfg["key"], {}))
    for s in _read(z, "stops.txt"):
        if s.get("stop_lat") and s.get("stop_lon"):
            feed.stops[s["stop_id"]] = {"name": s["stop_name"], "lat": float(s["stop_lat"]), "lon": float(s["stop_lon"])}
    # 停留所名の訳: 英語を優先し、なければローマ字（仕様 7.1「固有名詞の訳」）
    latn = {}
    for t in _read(z, "translations.txt"):
        if t.get("table_name") == "stops" and t.get("field_name") == "stop_name":
            if t["language"] == "en":
                feed.names_en[t["field_value"]] = t["translation"]
            elif t["language"] == "ja-Latn":
                latn[t["field_value"]] = t["translation"]
    for ja, la in latn.items():
        feed.names_en.setdefault(ja, la)
    for t in _read(z, "trips.txt"):
        feed.trips[t["trip_id"]] = t["service_id"]
    for st in _read(z, "stop_times.txt"):
        feed.stop_times.setdefault(st["trip_id"], []).append(
            (int(st["stop_sequence"]), st["stop_id"], st["arrival_time"], st["departure_time"], st.get("pickup_type") or "0", st.get("drop_off_type") or "0")
        )
    for v in feed.stop_times.values():
        v.sort()
    feed.calendar = _read(z, "calendar.txt")
    feed.calendar_dates = _read(z, "calendar_dates.txt")
    return feed


class GtfsTransit:
    def __init__(self, region: dict):
        versions_path = GTFS_DIR / "versions.json"
        versions = json.loads(versions_path.read_text(encoding="utf-8")) if versions_path.exists() else {}
        self.region = region
        self.feeds = [load_feed(c, versions) for c in region["transit"]["feeds"]]
        self.airport_name = region["transit"]["airport_stop_name"]

    def name_en(self, ja: str) -> str:
        for f in self.feeds:
            if ja in f.names_en:
                return f.names_en[ja]
        return ""

    def nearest_stops(self, lat: float, lon: float, radius_m: int) -> list[dict]:
        """種類（路面電車・路線バス）ごとに一番近い停留所。同名の乗り場は 1 つにまとめる。"""
        out = []
        for kind in ("tram", "bus"):
            best = None
            for f in self.feeds:
                if f.kind != kind:
                    continue
                for s in f.stops.values():
                    d = distance_m(lat, lon, s["lat"], s["lon"])
                    if d <= radius_m and (best is None or d < best["distance_m"]):
                        best = {"kind": kind, "label": f.label, "operator": f.operator, "name": s["name"],
                                "name_en": f.names_en.get(s["name"], ""), "lat": s["lat"], "lon": s["lon"], "distance_m": d}
            if best:
                out.append(best)
        return out

    @staticmethod
    def sample_weekday(feed: Feed, today: date) -> date | None:
        """便数を数える日: 今日以降で、データの有効期間に入る最初の平日。"""
        end = feed.version.get("feed_end_date") or max((c["end_date"] for c in feed.calendar), default="")
        d = today
        for _ in range(60):
            if d.weekday() < 5 and feed.active_services(d):
                return d
            d += timedelta(days=1)
            if end and d.strftime("%Y%m%d") > end:
                break
        return None

    def airport_direct(self, lat: float, lon: float, radius_m: int, today: date) -> dict:
        """空港を出て、施設から radius_m 以内の停留所で降りられる便。

        降車地は、その条件を満たす停留所のうち施設に一番近いもの。降車できない停留所
        （drop_off_type=1）は除く。便数は事業者ごとに数えて合計する。
        """
        # 停留所名ごとに、施設に一番近い乗り場の距離と座標
        near: dict[str, dict] = {}
        for f in self.feeds:
            if f.kind != "airport":
                continue
            for s in f.stops.values():
                d = distance_m(lat, lon, s["lat"], s["lon"])
                if d <= radius_m and s["name"] != self.airport_name and (s["name"] not in near or d < near[s["name"]]["d"]):
                    near[s["name"]] = {"d": d, "lat": s["lat"], "lon": s["lon"]}

        # 近い停留所から順に、直通便があるものを探す
        for stop_name, s in sorted(near.items(), key=lambda kv: kv[1]["d"]):
            result = self._direct_to(stop_name, today)
            if result["trips_per_day"] > 0:
                result.update({"found": True, "to": stop_name, "to_en": self.name_en(stop_name),
                               "to_lat": s["lat"], "to_lon": s["lon"], "walk_distance_m": s["d"]})
                return result
        return {"found": False, "from": self.airport_name, "from_en": self.region["transit"]["airport_name_en"]}

    def _direct_to(self, stop_name: str, today: date) -> dict:
        minutes, trips, operators, dates, versions = [], 0, [], [], []
        for f in self.feeds:
            if f.kind != "airport":
                continue
            day = self.sample_weekday(f, today)
            if day is None:
                continue
            services = f.active_services(day)
            n = 0
            for trip_id, service_id in f.trips.items():
                if service_id not in services:
                    continue
                seq = f.stop_times.get(trip_id, [])
                dep = None
                for _, sid, arr, dpt, pickup, dropoff in seq:
                    name = f.stops.get(sid, {}).get("name")
                    if dep is None and name == self.airport_name and pickup != "1":
                        dep = _secs(dpt)
                    elif dep is not None and name == stop_name and dropoff != "1":
                        minutes.append((_secs(arr) - dep) / 60)
                        n += 1
                        break
            if n:
                trips += n
                operators.append(f.operator)
                dates.append(day.isoformat())
                versions.append({"feed": f.key, **{k: f.version.get(k, "") for k in ("feed_version", "feed_end_date")}})
        return {
            "from": self.airport_name,
            "from_en": self.region["transit"]["airport_name_en"],
            "trips_per_day": trips,
            "minutes": round(statistics.median(minutes)) if minutes else None,
            "operators": operators,
            "sample_date": min(dates) if dates else None,
            "feed_versions": versions,
        }
