"""デモ用の宿を登録し、カードを作る。

宿は OpenStreetMap に登録されている高知市中心部のホテルのうち、英語名（name:en）があるもの。
名前・英語名・位置は OSM の登録どおりで、作り足さない（2026-12-23 に Overpass API で取得）。
カードには各言語で「宿が作成・提供しているものではない」と表示する。宿の一言（owner_note）は付けない。

使い方: python scripts/seed_demo.py http://localhost:8000 [合言葉]
すでに同じ名前の宿があれば飛ばす。
"""
import sys
import time

import httpx

# (日本語名, 英語名, 緯度, 経度, OSM の ID)。© OpenStreetMap contributors（ODbL）
INNS = [
    ("西鉄イン高知はりまや橋", "Nishitetsu Inn Kochi Harimayabashi", 33.55986, 133.5423, "way/120112583"),
    ("リッチモンドホテル高知", "Richmond Hotel Kochi", 33.56106, 133.5398, "node/1397173636"),
    ("コンフォートホテル 高知", "Comfort Hotel Kochi", 33.56582, 133.54585, "way/371671681"),
    ("東横イン", "Toyoko Inn", 33.55939, 133.53673, "way/583101430"),
    ("高知グリーンホテル はりまや橋", "Green Hotel", 33.56314, 133.54301, "node/13879333225"),
    ("高知パシフィックホテル", "Kochi Pacific Hotel", 33.56525, 133.54385, "way/371671561"),
    ("高知ホテル", "Kochi Hotel", 33.56583, 133.54325, "way/184300922"),
    ("En Hostel & Bar", "En Hostel & Bar", 33.56306, 133.54752, "node/11544133270"),  # OSM に日本語名の登録なし
]


def main(base: str, passcode: str) -> None:
    c = httpx.Client(base_url=base, timeout=600, headers={"X-Demo-Passcode": passcode})
    have = {f["name"] for f in c.get("/api/facilities").raise_for_status().json()}
    for name, name_en, lat, lon, _osm in INNS:
        if name in have:
            print(f"飛ばす（登録済み）: {name}")
            continue
        f = c.post("/api/facilities", json={"name": name, "name_en": name_en, "lat": lat, "lon": lon, "owner_note": ""}).raise_for_status().json()
        t = time.time()
        r = c.post(f"/api/facilities/{f['id']}/cards").raise_for_status().json()
        m = [x["method"] for x in r["results"]]
        fallback = [(x["language"], x["mode"]) for x in r["results"] if x["method"] == "template"]
        print(f"{name}: id={f['id']} {time.time() - t:.0f} 秒、AI {m.count('ai')} 枚・定型文に差し替え {len(fallback)} 枚 {fallback}・警報時の定型文 {m.count('fixed')} 枚")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000", sys.argv[2] if len(sys.argv) > 2 else "")
