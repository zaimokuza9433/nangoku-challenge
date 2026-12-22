"""カード生成の流れ。仕様 3、7.2、7.3。

根拠を集める → 言語・モードごとに AI で文章化 → 検証 → 落ちたら定型文 → 保存。
「根拠＋言語＋モード＋プロンプトの版＋モデル＋用語集の版」が同じカードがあれば、AI を呼ばずに使い回す。
"""
import asyncio
import hashlib
import json
from pathlib import Path

from app import facts as factmod
from app import langpacks, names, repo, templates
from app.llm import LLMError
from app.validate import validate

PROMPT_VERSION = "card_v5"
PROMPT = (Path(__file__).resolve().parent / "prompts" / f"{PROMPT_VERSION}.md").read_text(encoding="utf-8")

MODE_INSTRUCTION = {
    "normal": "This card is shown before booking. Put the access section first, then the disaster section, then the note from the inn.",
    "alert_water": "A heavy rain or flood warning is in effect. Start with the alert sentence, then list the evacuation sites. Do not write about access. Keep it short.",
    "alert_tsunami": "A tsunami warning is in effect. Start with the alert sentence, then the evacuation site. Do not write about access. Keep it short.",
    "alert_quake": "Earthquake information has been issued. Start with the alert sentence, then the evacuation site. Do not write about access. Keep it short.",
}


def cache_key(facts_hash: str, language: str, mode: str, model: str, glossary_version: str) -> str:
    s = "|".join([facts_hash, language, mode, PROMPT_VERSION, model, glossary_version])
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:24]


def build_system_prompt(language: str, mode: str) -> str:
    """指示文。用語集は利用者の声から来るので、指示文には混ぜず、入力データの側に入れる。"""
    lp = langpacks.get(language)
    heads = [lp["headings"]["access"], lp["headings"]["shelter"], lp["headings"]["note"]] if mode == "normal" else ["", lp["headings"]["shelter"]]
    return PROMPT.format(language_label=lp["label"], banned_words=", ".join(b.replace("\\b", "") for b in lp["banned"]),
                         mode=mode, mode_instruction=MODE_INSTRUCTION[mode],
                         headings="\n".join(f"- {h or '(no heading: the alert sentence)'}" for h in heads))


async def _one(provider, facility: dict, snapshot_id: int, raw: dict, language: str, mode: str, sem: asyncio.Semaphore) -> dict:
    fs = langpacks.localize(factmod.facts_for_mode(raw, mode), language)
    fh = factmod.facts_hash(fs)
    gloss = repo.glossary(facility["id"], facility["region_id"], language)
    gv = repo.glossary_version(facility["id"], facility["region_id"], language)
    # 警報時の避難案内は AI を使わず定型文に固定する（照合では「数字の入れ替え」などを完全には防げないため）
    fixed = mode != "normal"
    model = "fixed" if fixed else (provider.model if provider else "template")
    key = cache_key(fh, language, mode, model, gv)
    banned = langpacks.get(language)["banned"]
    base = dict(facility_id=facility["id"], language=language, mode=mode, fact_snapshot_id=snapshot_id,
                facts_json=json.dumps(fs, ensure_ascii=False), facts_hash=fh, prompt_version=PROMPT_VERSION,
                glossary_version=gv, cache_key=key)

    if fixed:
        body = templates.render(fs, language, mode)
        v = validate(body, fs, banned, extra_strings=[facility["name"], facility.get("name_en") or ""])
        validation = {**v, "fallback_reasons": [], "fixed": "警報時は定型文に固定"}
        cid = repo.save_card(**base, body_json=json.dumps(body, ensure_ascii=False), method="fixed",
                             validation_json=json.dumps(validation, ensure_ascii=False), model="fixed")
        repo.log_generation(card_id=cid, facility_id=facility["id"], language=language, mode=mode, result="fixed")
        return {"language": language, "mode": mode, "method": "fixed", "cached": False}

    cached = repo.find_card_by_cache_key(key)
    if cached:
        cid = repo.save_card(**base, body_json=cached["body_json"], method=cached["method"],
                             validation_json=cached["validation_json"], model=cached["model"])
        repo.log_generation(card_id=cid, facility_id=facility["id"], language=language, mode=mode, result="cache")
        return {"language": language, "mode": mode, "method": cached["method"], "cached": True}

    body, method, validation, latency, tokens, used_model = None, "template", None, None, None, "template"
    fail_reasons: list[str] = []
    if provider:
        user = json.dumps({"language": language, "facility_name": facility["name"], "facility_name_en": facility.get("name_en") or "", "facts": fs,
                           "glossary": [{"source": g["source_text"], "preferred": g["preferred_text"]} for g in gloss]}, ensure_ascii=False)
        try:
            async with sem:
                res = await provider.complete(build_system_prompt(language, mode), user)
            latency, tokens, used_model = res["latency_ms"], res["tokens"], res["model"]
            validation = validate(res["data"], fs, banned, gloss, extra_strings=[facility["name"], facility.get("name_en") or ""])
            if validation["ok"]:
                body, method = res["data"], "ai"
            else:
                fail_reasons = validation["errors"]
        except LLMError as e:
            fail_reasons = [f"AI の呼び出しに失敗: {e}"]
    else:
        fail_reasons = ["API キーが設定されていない"]

    if body is None:
        body = templates.render(fs, language, mode)
        tv = validate(body, fs, banned, gloss, extra_strings=[facility["name"], facility.get("name_en") or ""])
        validation = {"ok": tv["ok"], "errors": tv["errors"], "warnings": tv["warnings"], "fallback_reasons": fail_reasons}
        used_model = used_model if provider else "template"

    cid = repo.save_card(**base, body_json=json.dumps(body, ensure_ascii=False), method=method,
                         validation_json=json.dumps(validation, ensure_ascii=False), model=used_model)
    repo.log_generation(card_id=cid, facility_id=facility["id"], language=language, mode=mode, latency_ms=latency, tokens=tokens,
                        result="pass" if method == "ai" else "fallback", fail_reasons=json.dumps(fail_reasons, ensure_ascii=False))
    return {"language": language, "mode": mode, "method": method, "cached": False, "fallback_reasons": fail_reasons}


async def generate_all(facility: dict, region: dict, transit, provider, languages: list[str] | None = None) -> dict:
    raw = factmod.collect(region, transit, facility["lat"], facility["lon"], facility.get("owner_note") or "")
    snapshot_id = repo.save_snapshot(facility["id"], raw, raw["sources"])
    # 避難場所の名前の訳（表示用、言語ごとに 1 回だけ作ってキャッシュ）
    shelter_names = [s["name"] for s in raw["shelters"] if s["name"]]
    for lang in (languages or langpacks.LANGUAGES):
        await names.ensure(provider, shelter_names, lang)
    sem = asyncio.Semaphore(4)
    jobs = [_one(provider, facility, snapshot_id, raw, lang, mode, sem)
            for lang in (languages or langpacks.LANGUAGES) for mode in factmod.MODES]
    results = await asyncio.gather(*jobs)
    return {"snapshot_id": snapshot_id, "results": results}
