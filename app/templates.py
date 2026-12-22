"""定型文（AI を使わない版）。AI の出力が検証に落ちたときと、キーがないときに使う。"""
from app import langpacks


class _Safe(dict):
    def __missing__(self, key):
        return ""


def _fill(template: str, fact: dict) -> str:
    # name_en が空のときに「 ()」や「（）」が残らないようにする
    s = template.format_map(_Safe(fact))
    for empty in (" ()", "()", "（）"):
        s = s.replace(empty, "")
    return s


def render(facts: list[dict], code: str, mode: str) -> dict:
    """localize 済みの facts から、AI の出力と同じ形のカードを作る。"""
    lp = langpacks.get(code)
    t = lp["templates"]
    access, shelter, note, alert = [], [], [], []
    for f in facts:
        sentence = {"text": _fill(t[f["kind"]], f), "facts": [f["id"]]}
        if f["kind"] == "alert":
            alert.append(sentence)
        elif f["kind"] in ("shelter", "shelter_none"):
            shelter.append(sentence)
        elif f["kind"] == "owner_note":
            note.append(sentence)
        else:
            access.append(sentence)
    sections = []
    if alert:
        sections.append({"heading": "", "sentences": alert})
    if mode == "normal" and access:
        sections.append({"heading": lp["headings"]["access"], "sentences": access})
    sections.append({"heading": lp["headings"]["shelter"], "sentences": shelter})
    if note:
        sections.append({"heading": lp["headings"]["note"], "sentences": note})
    return {"title": "", "sections": sections}
