"""API と静的ファイル。仕様 11。

起動: uvicorn app.main:app --port 8000
"""
import hmac
import json
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import facts as factmod
from app import feedback, langpacks, names, repo
from app.config import load_region, settings
from app.generate import generate_all
from app.llm import get_provider
from app.sources import shelters
from app.sources.transit_gtfs import GtfsTransit

STATIC = Path(__file__).resolve().parent / "static"
ALERT_STATUSES = {"none": "normal", "water": "alert_water", "tsunami": "alert_tsunami", "quake": "alert_quake"}
state: dict = {}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    repo.init()
    state["region"] = load_region()
    state["transit"] = GtfsTransit(state["region"])
    state["provider"] = get_provider()
    yield


# 合言葉を設定して公開するときは、API の自動ドキュメントも出さない
_docs = {} if not settings.demo_passcode else {"docs_url": None, "redoc_url": None, "openapi_url": None}
app = FastAPI(title="宿の多言語カード", lifespan=lifespan, **_docs)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


_pass_fail: dict[str, deque] = defaultdict(deque)
PASS_FAIL_MAX, PASS_FAIL_WINDOW_S = 10, 600


def require_staff(request: Request, x_demo_passcode: str = Header(default="")) -> None:
    """担当者の操作の確認。合言葉が設定されていなければ（手元で動かすとき）素通り。

    合言葉を間違えるのは、送信元ごとに 10 分で 10 回まで。超えたら正しい合言葉でも 429 を返す。
    """
    if not settings.demo_passcode:
        return
    ip = request.client.host if request.client else "?"
    now = time.monotonic()
    q = _pass_fail[ip]
    while q and now - q[0] > PASS_FAIL_WINDOW_S:
        q.popleft()
    if len(q) >= PASS_FAIL_MAX:
        raise HTTPException(429, "合言葉の失敗が多すぎます。しばらくしてから試してください")
    if not hmac.compare_digest(x_demo_passcode.encode(), settings.demo_passcode.encode()):
        q.append(now)
        raise HTTPException(403, "合言葉が違う")


STAFF = [Depends(require_staff)]

# 回数制限（プロトタイプはメモリ上。再起動で戻る。本番は共有の保存先に置く）
_fb_hits: dict[str, deque] = defaultdict(deque)
FB_PER_IP, FB_WINDOW_S, FB_PER_DAY = 5, 600, 200
_daily: dict[str, int] = defaultdict(int)


def limit_feedback(request: Request) -> None:
    """フィードバックの送信: 送信元ごとに 10 分で 5 回、全体で 1 日 200 回まで。

    送信元は request.client.host。VPS では uvicorn の --proxy-headers で Caddy が付けた値になる。
    Caddy は受け取った転送ヘッダを接続元で上書きするので、利用者は偽装できない。
    """
    ip = request.client.host if request.client else "?"
    now = time.monotonic()
    q = _fb_hits[ip]
    while q and now - q[0] > FB_WINDOW_S:
        q.popleft()
    day = f"fb:{date.today().isoformat()}"
    if len(q) >= FB_PER_IP or _daily[day] >= FB_PER_DAY:
        raise HTTPException(429, "送信が多すぎます。しばらくしてから送ってください")
    q.append(now)
    _daily[day] += 1


def limit_generation() -> None:
    day = f"gen:{date.today().isoformat()}"
    if _daily[day] >= settings.max_generations_per_day:
        raise HTTPException(429, "今日の生成回数の上限に達しました")
    _daily[day] += 1


def _facility(fid: int) -> dict:
    f = repo.get_facility(fid)
    if not f:
        raise HTTPException(404, "施設が見つからない")
    return f


# 画面 -------------------------------------------------------------------

@app.get("/")
def landing_page():
    return FileResponse(STATIC / "landing.html")


@app.get("/demo")
def demo_page():
    """災害時の見え方を、合言葉なしで切り替えて見る（地域の警報の状態は変えない）。"""
    return FileResponse(STATIC / "demo.html")


@app.get("/dashboard")
def dashboard_page():
    return FileResponse(STATIC / "dashboard.html")


@app.get("/inn")
@app.get("/inn/{facility_id}")
def inn_page(facility_id: int | None = None):
    return FileResponse(STATIC / "index.html")


@app.get("/card/{facility_id}")
def card_page(facility_id: int):
    _facility(facility_id)
    return FileResponse(STATIC / "card.html")


@app.get("/card/{facility_id}/3d")
def card3d_page(facility_id: int):
    """訪日客向けの 3D（PLATEAU の建物の上に宿と避難場所）。重いのでカードのボタンから開いたときだけ読む。"""
    _facility(facility_id)
    return FileResponse(STATIC / "card3d.html")


# 設定・住所 ----------------------------------------------------------------

@app.get("/api/config")
def config():
    r = state["region"]
    return {"region": {k: r.get(k) for k in ("id", "name", "map_center", "map_zoom", "jma_area_code", "jma_area_name", "demo_facility", "params", "plateau")},
            "languages": [{"code": c, "label": langpacks.get(c)["label"]} for c in langpacks.LANGUAGES],
            "modes": {k: v["ja"] for k, v in factmod.MODES.items()},
            "ai": {"enabled": state["provider"] is not None, "model": settings.openrouter_model or None},
            "passcode_required": bool(settings.demo_passcode)}


@app.get("/api/staff/check", dependencies=STAFF)
def staff_check():
    return {"ok": True}


@app.get("/api/geocode", dependencies=STAFF)
async def geocode(q: str):
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get("https://msearch.gsi.go.jp/address-search/AddressSearch", params={"q": q})
    r.raise_for_status()
    return [{"title": f["properties"]["title"], "lon": f["geometry"]["coordinates"][0], "lat": f["geometry"]["coordinates"][1]}
            for f in r.json()[:10]]


# 施設と根拠 ---------------------------------------------------------------

class FacilityIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    name_en: str = Field(default="", max_length=100)
    lat: float = Field(ge=20, le=46)
    lon: float = Field(ge=122, le=154)
    owner_note: str = Field(default="", max_length=300)


@app.get("/api/facilities")
def facilities():
    """公開してよい項目だけを返す（組織や作成日時などは出さない）。"""
    return [{k: f[k] for k in ("id", "name", "name_en", "lat", "lon", "jma_area_code", "owner_note")} for f in repo.list_facilities()]


@app.post("/api/facilities", dependencies=STAFF)
def create_facility(body: FacilityIn):
    r = state["region"]
    org = repo.ensure_org("デモ", r["id"])
    fid = repo.create_facility(org, body.name, body.lat, body.lon, r["id"], r["jma_area_code"], body.owner_note, body.name_en)
    return repo.get_facility(fid)


@app.get("/api/facts", dependencies=STAFF)
def preview_facts(lat: float, lon: float, note: str = ""):
    """登録前の確認用。地図に出す点と、平時モードの根拠。"""
    r = state["region"]
    raw = factmod.collect(r, state["transit"], lat, lon, note[:300])
    return {"raw": raw, "facts": factmod.facts_for_mode(raw, "normal"),
            "shelters_nearby": shelters.within(lat, lon, r["params"]["shelter_radius_m"]),
            "disaster_names": {n: d["ja"] for n, d in shelters.DISASTERS.items()}}


# カード ------------------------------------------------------------------

@app.post("/api/facilities/{facility_id}/cards", dependencies=STAFF + [Depends(limit_generation)])
async def make_cards(facility_id: int):
    f = _facility(facility_id)
    return await generate_all(f, state["region"], state["transit"], state["provider"])


@app.get("/api/facilities/{facility_id}/cards")
def get_cards(facility_id: int, lang: str | None = None):
    f = _facility(facility_id)
    if lang and lang not in langpacks.LANGUAGES:
        raise HTTPException(400, "言語が不正")
    flags = {x["fact_key"] for x in repo.open_flags(facility_id)}
    cards = []
    for c in repo.latest_cards(facility_id, lang):
        fs = json.loads(c["facts_json"])
        cards.append({"id": c["id"], "language": c["language"], "mode": c["mode"], "method": c["method"], "model": c["model"],
                      "body": json.loads(c["body_json"]), "facts": fs, "validation": json.loads(c["validation_json"]),
                      "flagged_fact_ids": [x["id"] for x in fs if x["key"] in flags],
                      "prompt_version": c["prompt_version"], "glossary_version": c["glossary_version"], "created_at": c["created_at"]})
    snap = repo.snapshot_for_card(cards[0]["id"]) if cards else None
    return {"facility": {k: f[k] for k in ("id", "name", "name_en", "lat", "lon", "jma_area_code")},
            "cards": cards,
            "sources": snap["sources"] if snap else [],
            "collected_on": snap["collected_on"] if snap else None,
            "points": factmod.map_points(snap) if snap else [],
            # 避難場所の名前の訳（AI の訳。日本語の正式名と併記する）
            "name_translations": {c: {s["name"]: names.load(c)[s["name"]] for s in (snap["shelters"] if snap else [])
                                      if s["name"] and s["name"] in names.load(c)}
                                  for c in ([lang] if lang else langpacks.LANGUAGES)},
            "ui": {c: langpacks.get(c)["ui"] for c in ([lang] if lang else langpacks.LANGUAGES)},
            "headings": {c: langpacks.get(c)["headings"] for c in ([lang] if lang else langpacks.LANGUAGES)}}


# 警報（プロトタイプはモック。仕様 4.2、5.5） ---------------------------------------

@app.get("/api/alerts/{area_code}")
def get_alert(area_code: str):
    a = repo.get_alert(area_code)
    status = a["status"] if a else "none"
    return {"area_code": area_code, "status": status, "mode": ALERT_STATUSES.get(status, "normal"),
            "source": a["source"] if a else "mock", "updated_at": a["updated_at"] if a else None}


class AlertIn(BaseModel):
    status: str


@app.post("/api/alerts/{area_code}/simulate", dependencies=STAFF)
def simulate_alert(area_code: str, body: AlertIn):
    if body.status not in ALERT_STATUSES and body.status != "unavailable":
        raise HTTPException(400, "status が不正")
    repo.set_alert(area_code, body.status, "simulated")
    return get_alert(area_code)


# フィードバック --------------------------------------------------------------

class FeedbackIn(BaseModel):
    card_id: int
    rating: str | None = None
    message: str = Field(default="", max_length=1000)


@app.post("/api/facilities/{facility_id}/feedback", dependencies=[Depends(limit_feedback)])
async def post_feedback(facility_id: int, body: FeedbackIn):
    _facility(facility_id)
    card = repo.get_card(body.card_id, facility_id)
    if not card:
        raise HTTPException(404, "カードが見つからない")
    return await feedback.submit(state["provider"], facility_id, card, card["language"], body.rating or "", body.message)


@app.get("/api/facilities/{facility_id}/feedback", dependencies=STAFF)
def list_feedback(facility_id: int):
    _facility(facility_id)
    out = []
    for fb in repo.list_feedback(facility_id):
        fb["ai"] = json.loads(fb.pop("ai_json") or "null")
        fb["category_ja"] = feedback.CATEGORY_JA.get(fb["category"] or "", "")
        out.append(fb)
    return out


class ApproveIn(BaseModel):
    action: str
    source_text: str | None = None
    preferred_text: str | None = None
    fact_key: str | None = None


@app.post("/api/facilities/{facility_id}/feedback/{feedback_id}/approve", dependencies=STAFF)
def approve_feedback(facility_id: int, feedback_id: int, body: ApproveIn):
    f = _facility(facility_id)
    try:
        return feedback.approve(feedback_id, f, body.action, body.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/facilities/{facility_id}/glossary", dependencies=STAFF)
def get_glossary(facility_id: int):
    f = _facility(facility_id)
    return {c: repo.glossary(facility_id, f["region_id"], c) for c in langpacks.LANGUAGES}


# 閲覧の記録と地域ダッシュボード ---------------------------------------------------

_view_hits: dict[str, deque] = defaultdict(deque)


class ViewIn(BaseModel):
    language: str
    mode: str
    source: str = "web"


@app.post("/api/facilities/{facility_id}/views", status_code=204)
def post_view(facility_id: int, body: ViewIn, request: Request):
    """カードが開かれた（またはモードが切り替わった）ことを記録する。送信元ごとに 10 分で 30 回まで。"""
    _facility(facility_id)
    if body.language not in langpacks.LANGUAGES or body.mode not in factmod.MODES or body.source not in ("web", "qr", "embed"):
        raise HTTPException(400, "値が不正")
    ip = request.client.host if request.client else "?"
    now = time.monotonic()
    q = _view_hits[ip]
    while q and now - q[0] > 600:
        q.popleft()
    if len(q) >= 30:
        return None  # 数えないだけで、カードの表示は止めない
    q.append(now)
    repo.add_view(facility_id, body.language, body.mode, body.source)
    return None


@app.get("/api/region/overview", dependencies=STAFF)
def region_overview():
    """地域ダッシュボード: 今の警報で、どの宿がどの避難場所へ案内しているか。"""
    r = state["region"]
    alert = get_alert(r["jma_area_code"])
    mode = alert["mode"]
    since = alert["updated_at"] if mode != "normal" else None
    views_all = repo.view_counts()
    views_since = repo.view_counts(since) if since else []
    fb = repo.feedback_counts()

    inns, shelters_agg = [], {}
    for f in repo.list_facilities():
        cards = repo.latest_cards(f["id"])
        if not cards:
            continue
        flags = {x["fact_key"] for x in repo.open_flags(f["id"])}
        card = next((c for c in cards if c["mode"] == mode and c["language"] == "en"), None)             or next((c for c in cards if c["mode"] == mode), None)
        snap = repo.snapshot_for_card(cards[0]["id"])
        pts = {p["key"]: p for p in factmod.map_points(snap)} if snap else {}
        targets = []
        for fact in json.loads(card["facts_json"]) if card else []:
            if fact["kind"] != "shelter" or fact["key"] not in pts:
                continue
            p = pts[fact["key"]]
            agg = shelters_agg.setdefault(fact["key"], {"key": fact["key"], "name": fact["name"], "lat": p["lat"], "lon": p["lon"],
                                                         "disasters": set(), "inns": [], "flagged": False})
            agg["disasters"].update(fact["disasters"])
            agg["inns"].append({"id": f["id"], "name": f["name"], "walk_min": fact["walk_min"], "distance_m": fact["distance_m"]})
            agg["flagged"] = agg["flagged"] or fact["key"] in flags
            targets.append(fact["key"])
        by_lang: dict[str, int] = defaultdict(int)
        for v in views_all:
            if v["facility_id"] == f["id"]:
                by_lang[v["language"]] += v["n"]
        inns.append({
            "id": f["id"], "name": f["name"], "name_en": f.get("name_en") or "", "lat": f["lat"], "lon": f["lon"],
            "ready": card is not None,
            # 照合通過率は AI を使うカード（平時）だけで数える。警報時は定型文に固定なので分母に入れない
            "cards": sum(c["method"] != "fixed" for c in cards), "ai_cards": sum(c["method"] == "ai" for c in cards),
            "targets": targets, "flags": len(flags),
            "feedback_new": fb.get(f["id"], {}).get("new", 0),
            "views": sum(by_lang.values()), "views_by_lang": by_lang,
            "views_since_alert": sum(v["n"] for v in views_since if v["facility_id"] == f["id"] and v["mode"] != "normal"),
        })
    shelters_list = sorted(({**a, "disasters": sorted(a["disasters"])} for a in shelters_agg.values()), key=lambda a: -len(a["inns"]))
    lang_total: dict[str, int] = defaultdict(int)
    for i in inns:
        for k, v in i["views_by_lang"].items():
            lang_total[k] += v
    return {
        "region": {"name": r["name"], "area": r["jma_area_name"], "center": r["map_center"], "jma_area_code": r["jma_area_code"]},
        "alert": alert, "mode": mode, "mode_ja": factmod.MODES[mode]["ja"],
        "kpi": {
            "inns": len(inns),
            "inns_ready": sum(i["ready"] for i in inns),
            "views_since_alert": sum(i["views_since_alert"] for i in inns),
            "views_total": sum(i["views"] for i in inns),
            "flags": sum(i["flags"] for i in inns),
            "feedback_new": sum(i["feedback_new"] for i in inns),
            "ai_rate": round(100 * sum(i["ai_cards"] for i in inns) / max(1, sum(i["cards"] for i in inns))),
        },
        "inns": inns, "shelters": shelters_list,
        "views_by_lang": lang_total,
        "recent_views": repo.recent_views(15), "recent_feedback": repo.recent_feedback(8),
        "languages": {c: langpacks.get(c)["label"] for c in langpacks.LANGUAGES},
    }
