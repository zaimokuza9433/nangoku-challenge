"""LLMProvider: AI の呼び出し口。仕様 7.2。

プロトタイプの実装は OpenRouter だけ。別の提供元に替えるときは complete() を持つクラスを足す。
"""
import json
import re
import time

import httpx

from app.config import settings


class LLMError(Exception):
    pass


class OpenRouterProvider:
    url = "https://openrouter.ai/api/v1/chat/completions"

    def __init__(self, api_key: str, model: str):
        self.api_key = api_key
        self.model = model

    async def complete(self, system: str, user: str, temperature: float = 0.2, max_tokens: int = 4000) -> dict:
        """JSON で返させ、辞書にして返す。所要時間とトークン数も添える。"""
        t0 = time.monotonic()
        async with httpx.AsyncClient(timeout=60) as client:
            r = await client.post(
                self.url,
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={"model": self.model, "temperature": temperature, "max_tokens": max_tokens,
                      "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]},
            )
        if r.status_code != 200:
            raise LLMError(f"HTTP {r.status_code}")
        body = r.json()
        try:
            choice = body["choices"][0]
            text = choice["message"]["content"]
        except (KeyError, IndexError) as e:
            raise LLMError("応答の形が想定と違う") from e
        if not text:
            raise LLMError(f"本文が空（finish_reason={choice.get('finish_reason')}, refusal={choice['message'].get('refusal')}）")
        return {
            "data": parse_json(text),
            "latency_ms": int((time.monotonic() - t0) * 1000),
            "tokens": (body.get("usage") or {}).get("total_tokens"),
            "model": body.get("model", self.model),
        }


def parse_json(text: str) -> dict:
    """コードブロックで囲まれていても JSON を取り出す。読めなければ LLMError。"""
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise LLMError("JSON が見つからない")
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError as e:
        raise LLMError("JSON として読めない") from e


def get_provider() -> OpenRouterProvider | None:
    """キーかモデルがなければ None（定型文だけで動かす）。"""
    if not settings.openrouter_api_key or not settings.openrouter_model:
        return None
    return OpenRouterProvider(settings.openrouter_api_key, settings.openrouter_model)
