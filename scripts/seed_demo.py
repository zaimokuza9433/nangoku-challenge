"""デモ用の宿を登録し、カードを作る。住所は実在、宿の名前は架空。

使い方: python scripts/seed_demo.py http://localhost:8000 [合言葉]
すでに同じ名前の宿があれば飛ばす。
"""
import sys
import time

import httpx

# （名前, 住所）。名前は架空。避難場所が重なる住所を混ぜ、地域ダッシュボードで「集中」が見えるようにしている
INNS = [
    ("（デモ）はりまや橋近くの宿", "高知県高知市はりまや町一丁目", "朝の日曜市まで歩いて行けます。"),
    ("（デモ）高知駅前の宿", "高知県高知市栄田町二丁目", ""),
    ("（デモ）帯屋町の宿", "高知県高知市帯屋町一丁目", ""),
    ("（デモ）本町の宿", "高知県高知市本町二丁目", ""),
    ("（デモ）九反田の宿", "高知県高知市九反田", ""),
    ("（デモ）南はりまや町の宿", "高知県高知市南はりまや町二丁目", ""),
    ("（デモ）北本町の宿", "高知県高知市北本町一丁目", ""),
    ("（デモ）知寄町の宿", "高知県高知市知寄町二丁目", ""),
    ("（デモ）上町の宿", "高知県高知市上町二丁目", ""),
    ("（デモ）桟橋通の宿", "高知県高知市桟橋通三丁目", ""),
]


def main(base: str, passcode: str) -> None:
    c = httpx.Client(base_url=base, timeout=300, headers={"X-Demo-Passcode": passcode})
    have = {f["name"] for f in c.get("/api/facilities").raise_for_status().json()}
    for name, addr, note in INNS:
        if name in have:
            print(f"飛ばす（登録済み）: {name}")
            continue
        g = c.get("/api/geocode", params={"q": addr}).raise_for_status().json()
        if not g:
            print(f"住所が見つからない: {addr}")
            continue
        f = c.post("/api/facilities", json={"name": name, "lat": g[0]["lat"], "lon": g[0]["lon"], "owner_note": note}).raise_for_status().json()
        t = time.time()
        r = c.post(f"/api/facilities/{f['id']}/cards").raise_for_status().json()
        fallback = [(x["language"], x["mode"]) for x in r["results"] if x["method"] != "ai"]
        print(f"{name}: id={f['id']} {time.time() - t:.0f} 秒、定型文 {len(fallback)} 枚 {fallback}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000", sys.argv[2] if len(sys.argv) > 2 else "")
