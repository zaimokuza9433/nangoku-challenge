"""言語パックの読み込みと、fact への訳語の付け足し。仕様 2（原則 4）。

災害名や交通手段の名前は決まった訳語を使い、AI には訳させない。
"""
import json
from functools import lru_cache
from pathlib import Path

DIR = Path(__file__).resolve().parent
LANGUAGES = ["en", "zh-Hans", "zh-Hant", "ko", "ja"]


@lru_cache
def get(code: str) -> dict:
    return json.loads((DIR / f"{code}.json").read_text(encoding="utf-8"))


def localize(facts: list[dict], code: str) -> list[dict]:
    """fact に、その言語の決まった訳語（*_local）を足した写しを返す。"""
    lp = get(code)
    sep = "、" if code.startswith("zh") or code == "ja" else ", "
    out = []
    for f in facts:
        g = dict(f)
        if "disasters" in f:
            g["disasters_local"] = sep.join(lp["disasters"].get(d, d) for d in f["disasters"])
        if "mode_of_transport" in f:
            g["mode_of_transport_local"] = lp["transport"].get(f["mode_of_transport"], f["mode_of_transport"])
        if "basis" in f:
            g["basis_local"] = lp["basis"][f["basis"]]
        if "walk_dir" in f:
            g["walk_dir_local"] = lp["directions"][f["walk_dir"]]
        if f["kind"] == "alert":
            g["alert_local"] = lp["alerts"][f["alert"]]
        out.append(g)
    return out
