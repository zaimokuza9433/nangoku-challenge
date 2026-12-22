"""設定。.env を読む（外部ライブラリは使わない）。"""
import json
import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_env(path: Path) -> dict:
    env = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


_env = {**_load_env(ROOT / ".env"), **{k: v for k, v in os.environ.items() if k.startswith(("OPENROUTER_", "DEMO_", "MAX_", "REGION"))}}


@dataclass(frozen=True)
class Settings:
    openrouter_api_key: str = _env.get("OPENROUTER_API_KEY", "")
    openrouter_model: str = _env.get("OPENROUTER_MODEL", "")
    region_id: str = _env.get("REGION", "kochi")
    # 合言葉。設定すると、担当者の操作（AI の生成・登録・承認・警報の再現・声の一覧）に必要になる
    demo_passcode: str = _env.get("DEMO_PASSCODE", "")
    # 合言葉つきでも、AI の生成は 1 日にこの回数まで（費用の上限）
    max_generations_per_day: int = int(_env.get("MAX_GENERATIONS_PER_DAY", "30"))
    db_path: Path = ROOT / "data" / "app.sqlite3"


settings = Settings()


def load_region(region_id: str | None = None) -> dict:
    rid = region_id or settings.region_id
    return json.loads((ROOT / "app" / "regions" / f"{rid}.json").read_text(encoding="utf-8"))
