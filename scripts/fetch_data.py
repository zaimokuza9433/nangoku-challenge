"""地域の設定にある GTFS を data/gtfs/ に取り込み、版を data/gtfs/versions.json に記録する。

使い方: python scripts/fetch_data.py kochi
"""
import csv
import hashlib
import io
import json
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
URL = "https://api.gtfs-data.jp/v2/organizations/{org}/feeds/{feed}/files/feed.zip"


def main(region_id: str) -> None:
    region = json.loads((ROOT / "app" / "regions" / f"{region_id}.json").read_text(encoding="utf-8"))
    out = ROOT / "data" / "gtfs"
    out.mkdir(parents=True, exist_ok=True)
    versions = {}
    for f in region["transit"]["feeds"]:
        url = URL.format(org=f["org"], feed=f["feed"])
        r = httpx.get(url, follow_redirects=True, timeout=60)
        r.raise_for_status()
        (out / f"{f['key']}.zip").write_bytes(r.content)
        z = zipfile.ZipFile(io.BytesIO(r.content))
        info = {}
        if "feed_info.txt" in z.namelist():
            rows = list(csv.DictReader(io.TextIOWrapper(z.open("feed_info.txt"), encoding="utf-8-sig")))
            info = rows[0] if rows else {}
        versions[f["key"]] = {
            "url": url,
            "sha256": hashlib.sha256(r.content).hexdigest(),
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "feed_version": info.get("feed_version", ""),
            "feed_start_date": info.get("feed_start_date", ""),
            "feed_end_date": info.get("feed_end_date", ""),
        }
        print(f"{f['key']}: {len(r.content)} bytes, 有効期限 {info.get('feed_end_date', '?')}")
    (out / "versions.json").write_text(json.dumps(versions, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "kochi")
