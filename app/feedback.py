"""フィードバック: 受け付け → AI が訳して仕分け → 担当者が承認して反映。仕様 7.4。

訪日客の文章は信頼できない入力として扱う。AI の仕分け結果は決めた選択肢だけを受け取り、
それだけで何かが変わることはない（反映は approve() を担当者が呼んだときだけ）。
"""
import json
from pathlib import Path

from app import repo
from app.llm import LLMError

PROMPT = (Path(__file__).resolve().parent / "prompts" / "feedback_v1.md").read_text(encoding="utf-8")
CATEGORIES = {"error", "wording", "request", "other"}
CATEGORY_JA = {"error": "情報の誤り", "wording": "言い回し", "request": "要望", "other": "その他"}
MAX_LEN = 1000


def card_text(card: dict) -> str:
    """AI に見せるカードの本文（各文に根拠の ID を付ける）。"""
    body = json.loads(card["body_json"])
    lines = []
    for sec in body["sections"]:
        if sec.get("heading"):
            lines.append(f"## {sec['heading']}")
        for s in sec["sentences"]:
            lines.append(f"[{','.join(s['facts'])}] {s['text']}")
    return "\n".join(lines)


def _clean(ai: dict, card: dict) -> dict:
    """AI の仕分け結果を、決めた形と選択肢に収める。収まらないものは捨てる。"""
    text = card_text(card)
    fact_ids = {f["id"] for f in json.loads(card["facts_json"])}
    category = ai.get("category") if ai.get("category") in CATEGORIES else "other"
    sug = ai.get("suggestion")
    if not (category == "wording" and isinstance(sug, dict) and isinstance(sug.get("source_text"), str)
            and isinstance(sug.get("preferred_text"), str) and sug["source_text"] and sug["source_text"] in text):
        sug = None  # カードにない文言の言い換えは受け取らない
    ids = [i for i in ai.get("fact_ids") or [] if i in fact_ids] if category == "error" else []
    return {
        "category": category,
        "translated_ja": str(ai.get("translated_ja") or "")[:MAX_LEN],
        "summary_ja": str(ai.get("summary_ja") or "")[:200],
        "suggestion": {"source_text": sug["source_text"], "preferred_text": sug["preferred_text"][:300]} if sug else None,
        "fact_ids": ids,
    }


async def submit(provider, facility_id: int, card: dict, language: str, rating: str, message: str) -> dict:
    message = (message or "").strip()[:MAX_LEN]
    rating = rating if rating in ("good", "bad", "wrong") else None
    fid = repo.add_feedback(facility_id=facility_id, card_id=card["id"], language=language, rating=rating, original_text=message)

    if not message:
        # 評価だけ。仕分けは評価から決める
        cat = {"good": "other", "bad": "wording", "wrong": "error"}.get(rating or "", "other")
        repo.update_feedback(fid, category=cat, ai_summary="（記述なし。評価のみ）")
        return {"id": fid}

    result = None
    if provider:
        prompt = PROMPT.format(language=language, card_text=card_text(card), message=message.replace("</guest_message>", ""))
        try:
            res = await provider.complete("Return only JSON.", prompt, temperature=0)
            result = _clean(res["data"], card)
        except LLMError:
            result = None
    if result is None:
        cat = {"bad": "wording", "wrong": "error"}.get(rating or "", "other")
        result = {"category": cat, "translated_ja": "", "summary_ja": "（AI で仕分けできなかったため、評価から分類）", "suggestion": None, "fact_ids": []}

    repo.update_feedback(fid, category=result["category"], translated_ja=result["translated_ja"], ai_summary=result["summary_ja"],
                         ai_json=json.dumps(result, ensure_ascii=False))
    return {"id": fid}


def approve(feedback_id: int, facility: dict, action: str, payload: dict) -> dict:
    """担当者の承認。action: glossary（言い回し）/ flag（情報の誤り）/ keep（要望を残す）/ reject。"""
    fb = repo.get_feedback(feedback_id)
    if not fb or fb["facility_id"] != facility["id"]:
        raise ValueError("フィードバックが見つからない")
    if action == "glossary":
        src, pref = (payload.get("source_text") or "").strip(), (payload.get("preferred_text") or "").strip()
        if not src or not pref:
            raise ValueError("元の言い回しと直した言い回しの両方が必要")
        repo.add_glossary("facility", str(facility["id"]), fb["language"], src, pref, feedback_id)
    elif action == "flag":
        key = (payload.get("fact_key") or "").strip()
        if not key:
            raise ValueError("どの情報に印を付けるかが必要")
        repo.add_flag(key, "facility", str(facility["id"]), fb["translated_ja"] or fb["original_text"] or "", feedback_id)
    elif action not in ("keep", "reject"):
        raise ValueError("action が不正")
    repo.update_feedback(feedback_id, status="rejected" if action == "reject" else "approved")
    return {"ok": True, "action": action}
