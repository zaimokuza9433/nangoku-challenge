"""AI の出力の検証（AI は使わない）。仕様 7.3。

1 つでも errors があれば、その言語・モードのカードは定型文に差し替える。
"""
import re
import unicodedata

NUM = re.compile(r"\d+(?:[.,]\d+)*")

# 必ず書かれていなければならない数字（どれかの文に入っていればよい）
REQUIRED = {
    "shelter": ["distance_m", "walk_min"],
    "airport_direct": ["minutes", "trips_per_weekday", "walk_min"],
    "stop": ["walk_min"],
    "shelter_none": ["radius_km"],
}


# 数字のすぐ後ろに来るべき単位（数字の入れ替え、たとえば「130m・徒歩2分」→「2m・徒歩130分」を通さないため）
_M = r"\s*-?\s*(?:m(?![a-z])|meters?|metres?|米|公尺|미터|メートル)"
_MIN = r"\s*-?\s*(?:min|minutes?|分|분)"
UNIT = {
    "distance_m": _M,
    "walk_m": _M,
    "walk_min": _MIN,
    "minutes": _MIN,
    "radius_km": r"\s*(?:km|kilomet|公里|킬로|キロ)",
    "trips_per_weekday": r"\D{0,15}?(?:bus|trip|run|departure|service|time|班|便|편|회|번)",
}


def _norm(s: str) -> str:
    return unicodedata.normalize("NFKC", s)


def _num(s: str) -> str:
    """'1,000' → '1000'、'2.0' → '2'。"""
    s = s.replace(",", "")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s


def _fact_numbers(fact: dict) -> set[str]:
    out = set()
    for v in fact.values():
        if isinstance(v, bool):
            continue
        if isinstance(v, (int, float)):
            out.add(_num(str(v)))
    return out


def _fact_strings(fact: dict) -> list[str]:
    """文から取り除いてから数字を探す文字列（名前に含まれる数字を数えないため）。"""
    out = []
    for k, v in fact.items():
        if isinstance(v, str) and k not in ("id", "kind", "key"):
            out.append(_norm(v))
        elif isinstance(v, list):
            out += [_norm(x) for x in v if isinstance(x, str)]
    return sorted(out, key=len, reverse=True)


def validate(card: dict, facts: list[dict], banned: list[str], glossary: list[dict] | None = None,
             extra_strings: list[str] | None = None) -> dict:
    """extra_strings: 数字を探す前に取り除く文字列（施設名など。名前に数字が入ることがあるため）。"""
    errors: list[str] = []
    warnings: list[str] = []
    by_id = {f["id"]: f for f in facts}

    # 1. 形
    if not isinstance(card, dict) or not isinstance(card.get("sections"), list):
        return {"ok": False, "errors": ["形が違う（sections がない）"], "warnings": []}
    sentences = []
    for sec in card["sections"]:
        if not isinstance(sec, dict) or not isinstance(sec.get("sentences"), list):
            return {"ok": False, "errors": ["形が違う（sentences がない）"], "warnings": []}
        for s in sec["sentences"]:
            if not isinstance(s, dict) or not isinstance(s.get("text"), str) or not isinstance(s.get("facts"), list):
                return {"ok": False, "errors": ["形が違う（文に text か facts がない）"], "warnings": []}
            sentences.append(s)

    cited: set[str] = set()
    written: dict[str, set[str]] = {}  # fact ID → その fact を根拠にした文に出てきた数字
    named: set[str] = set()  # 日本語名がそのまま書かれた避難場所
    texts: dict[str, str] = {}  # fact ID → その fact を根拠にした文（名前を除いたもの）をつないだもの
    all_text = ""
    for s in sentences:
        text = _norm(s["text"])
        all_text += text + "\n"
        short = text[:40]

        # 2. 根拠の ID
        ids = [i for i in s["facts"] if isinstance(i, str)]
        if not ids:
            errors.append(f"根拠の ID がない文: 「{short}」")
            continue
        unknown = [i for i in ids if i not in by_id]
        if unknown:
            errors.append(f"存在しない ID {unknown}: 「{short}」")
            continue
        cited.update(ids)
        cited_facts = [by_id[i] for i in ids]

        # 3. 数字（名前などの文字列を取り除いてから探す）
        stripped = text
        for v in [_norm(x) for x in extra_strings or [] if x]:  # 空文字で置き換えると全文字の間に空白が入るので飛ばす
            stripped = stripped.replace(v, " ")
        for f in cited_facts:
            for v in _fact_strings(f):
                if v:
                    stripped = stripped.replace(v, " ")
        # 日本語・中国語の「1日」（1 日あたり）は数量ではなく言い回しなので、数字の照合から外す
        stripped = re.sub(r"1\s*日", " ", stripped)
        allowed = set().union(*(_fact_numbers(f) for f in cited_facts))
        found = {_num(n) for n in NUM.findall(stripped)}
        for n in NUM.findall(stripped):
            if _num(n) not in allowed:
                errors.append(f"根拠にない数字「{n}」: 「{short}」")
        for i in ids:
            written.setdefault(i, set()).update(found)
            texts[i] = texts.get(i, "") + stripped + "\n"

        for f in cited_facts:
            if f["kind"] == "shelter" and _norm(f["name"]) in text:
                named.add(f["id"])

        # 5. 禁止語
        for pat in banned:
            if re.search(pat, text, re.I):
                errors.append(f"禁止語（{pat}）: 「{short}」")

    # 4. 避難場所の日本語名は、その場所を根拠にした文のどれかに一字一句同じに書かれている
    for f in facts:
        if f["kind"] == "shelter" and f["id"] in cited and f["id"] not in named:
            errors.append(f"避難場所の名前「{f['name']}」がそのまま書かれていない")

    # 5'. 必須の数字の書き漏らし（距離や徒歩時間が抜けた避難案内を通さない）
    for f in facts:
        for k in REQUIRED.get(f["kind"], []):
            if f["id"] in cited and k in f and _num(str(f[k])) not in written.get(f["id"], set()):
                errors.append(f"{f['id']} の {k}（{f[k]}）が書かれていない")

    # 5-2. 数字と単位の組（距離は m、時間は分）。数字が合っていても単位が入れ替わっていれば通さない
    for f in facts:
        for k in REQUIRED.get(f["kind"], []):
            if f["id"] in cited and k in f and k in UNIT:
                n = re.escape(_num(str(f[k])))
                if not re.search(rf"(?<![\d.]){n}{UNIT[k]}", texts.get(f["id"], ""), re.I):
                    errors.append(f"{f['id']} の {k}（{f[k]}）に正しい単位が付いていない")

    # 5-3. 避難場所の災害種別（言語パックの訳語）が書かれているか。洪水の避難場所を津波と書くような誤りを通さない
    for f in facts:
        if f["kind"] == "shelter" and f["id"] in cited and f.get("disasters_local"):
            body = _norm(" ".join(x["text"] for x in sentences if f["id"] in x["facts"])).lower()
            for d in re.split(r"[,、]\s*", _norm(f["disasters_local"]).lower()):
                if d and d not in body:
                    errors.append(f"{f['id']} の災害種別「{d}」が書かれていない")

    # 6. すべての根拠がどこかで使われているか（避難場所の書き漏らしを防ぐ）
    missing = [i for i in by_id if i not in cited]
    if missing:
        errors.append(f"使われていない根拠: {missing}")

    # 7. 用語集（警告だけ）
    for g in glossary or []:
        if _norm(g["source_text"]) in all_text and _norm(g["preferred_text"]) not in all_text:
            warnings.append(f"用語集の言い回し「{g['preferred_text']}」が使われていない")

    return {"ok": not errors, "errors": errors, "warnings": warnings}
