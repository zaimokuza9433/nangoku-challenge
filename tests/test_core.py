"""距離・検証・キャッシュのキー・承認の反映のテスト。仕様 12。

実行: python -m pytest tests -q
"""
import json

import pytest

from app import geo
from app.generate import cache_key
from app.validate import validate

SHELTER = {"id": "F1", "kind": "shelter", "key": "shelter:はりまや橋小学校:1,1", "name": "はりまや橋小学校",
           "disasters": ["洪水"], "disasters_local": "flood", "distance_m": 400, "walk_min": 5, "straight_line": True}
STOP = {"id": "F2", "kind": "stop", "key": "stop:tram:はりまや橋", "name": "はりまや橋", "name_en": "Harimayabashi",
        "walk_m": 20, "walk_min": 1}
FACTS = [SHELTER, STOP]
BANNED = [r"\bsafe\b", "guarantee"]


def card(*sentences):
    return {"title": "t", "sections": [{"heading": "h", "sentences": [{"text": t, "facts": f} for t, f in sentences]}]}


GOOD = card(("For flood: はりまや橋小学校, about 5 min on foot (400 m in a straight line).", ["F1"]),
            ("Tram stop Harimayabashi (はりまや橋), 20 m, 1 min.", ["F2"]))


def test_distance_and_walk():
    # はりまや橋 → 高知駅 はおよそ 1km
    d = geo.distance_m(33.5597, 133.5426, 33.5672, 133.5436)
    assert 800 < d < 900
    assert geo.round10(94) == 90
    assert geo.walk_minutes(81) == 2       # 切り上げ
    assert geo.walk_minutes(0) == 1        # 0m でも 1 分


def test_good_card_passes():
    assert validate(GOOD, FACTS, BANNED)["ok"]


def test_number_not_in_facts():
    bad = card(("For flood: はりまや橋小学校, about 3 min on foot.", ["F1"]), ("Tram stop はりまや橋.", ["F2"]))
    v = validate(bad, FACTS, BANNED)
    assert not v["ok"] and any("3" in e for e in v["errors"])


def test_number_inside_name_is_ignored():
    facts = [{**SHELTER, "name": "第2小学校"}, STOP]
    ok = card(("For flood: 第2小学校, 400 m, 5 min.", ["F1"]), ("Tram stop はりまや橋, 1 min.", ["F2"]))
    assert validate(ok, facts, BANNED)["ok"]


def test_fullwidth_digits_are_checked():
    bad = card(("For flood: はりまや橋小学校, ４５０ m.", ["F1"]), ("Tram stop はりまや橋.", ["F2"]))
    assert not validate(bad, FACTS, BANNED)["ok"]


def test_shelter_name_must_be_kept():
    bad = card(("For flood: Harimayabashi Elementary School, 400 m.", ["F1"]), ("Tram stop はりまや橋.", ["F2"]))
    v = validate(bad, FACTS, BANNED)
    assert not v["ok"] and any("名前" in e for e in v["errors"])


def test_banned_word():
    bad = card(("はりまや橋小学校 is safe, 400 m.", ["F1"]), ("Tram stop はりまや橋.", ["F2"]))
    assert not validate(bad, FACTS, BANNED)["ok"]


def test_missing_and_unknown_ids():
    assert not validate(card(("はりまや橋小学校, 400 m.", ["F1"])), FACTS, BANNED)["ok"]          # F2 を書き漏らし
    assert not validate(card(("はりまや橋小学校, 400 m.", ["F1", "F9"]), ("x", ["F2"])), FACTS, BANNED)["ok"]
    assert not validate(card(("はりまや橋小学校, 400 m.", [])), FACTS, BANNED)["ok"]


def test_bad_shape():
    assert not validate({"foo": 1}, FACTS, BANNED)["ok"]
    assert not validate({"sections": [{"sentences": [{"text": 1}]}]}, FACTS, BANNED)["ok"]


def test_glossary_warning():
    g = [{"source_text": "400 m", "preferred_text": "400 meters"}]
    v = validate(GOOD, FACTS, BANNED, g)
    assert v["ok"] and v["warnings"]


def test_cache_key_changes_with_inputs():
    base = cache_key("h", "en", "normal", "m", "g0")
    assert base == cache_key("h", "en", "normal", "m", "g0")
    assert base != cache_key("h", "en", "normal", "m", "g1")    # 用語集が変わったら作り直す
    assert base != cache_key("h2", "en", "normal", "m", "g0")   # 根拠が変わったら作り直す
    assert base != cache_key("h", "ko", "normal", "m", "g0")


@pytest.fixture
def db(tmp_path, monkeypatch):
    from app import config, repo
    old = config.settings.db_path
    object.__setattr__(config.settings, "db_path", tmp_path / "t.sqlite3")  # Settings は frozen なので直接差し替える
    repo.init()
    yield repo
    object.__setattr__(config.settings, "db_path", old)


def test_feedback_approve_glossary_and_flag(db):
    from app import feedback
    org = db.ensure_org("o", "kochi")
    fid = db.create_facility(org, "宿", 33.5, 133.5, "kochi", "3920100", "")
    facility = db.get_facility(fid)
    fb = db.add_feedback(facility_id=fid, card_id=1, language="en", rating="bad", original_text="x")
    feedback.approve(fb, facility, "glossary", {"source_text": "a", "preferred_text": "b"})
    assert db.glossary(fid, "kochi", "en")[0]["preferred_text"] == "b"
    assert db.glossary(fid, "kochi", "ko") == []                     # 他の言語には効かない
    fb2 = db.add_feedback(facility_id=fid, card_id=1, language="ko", rating="wrong", original_text="y")
    feedback.approve(fb2, facility, "flag", {"fact_key": SHELTER["key"]})
    assert db.open_flags(fid)[0]["fact_key"] == SHELTER["key"]
    with pytest.raises(ValueError):
        feedback.approve(fb2, facility, "drop", {})


def test_feedback_ai_output_is_clamped():
    from app.feedback import _clean
    c = {"body_json": json.dumps(GOOD), "facts_json": json.dumps(FACTS)}
    # 選択肢にない分類、カードにない文言の言い換え、存在しない ID はすべて捨てる
    r = _clean({"category": "delete_everything", "suggestion": {"source_text": "nope", "preferred_text": "x"}, "fact_ids": ["F9"]}, c)
    assert r["category"] == "other" and r["suggestion"] is None and r["fact_ids"] == []
    r = _clean({"category": "wording", "suggestion": {"source_text": "400 m", "preferred_text": "400 meters"}}, c)
    assert r["suggestion"]["preferred_text"] == "400 meters"


def test_required_numbers_must_be_written():
    # 名前はあるが距離・徒歩時間がない避難案内は通さない（津波モードで実際に起きた）
    bad = card(("Tsunami evacuation site: はりまや橋小学校.", ["F1"]), ("Tram stop はりまや橋, 1 min.", ["F2"]))
    v = validate(bad, FACTS, BANNED)
    assert not v["ok"] and any("distance_m" in e for e in v["errors"])


def test_staff_endpoints_require_passcode(monkeypatch, tmp_path):
    """合言葉を設定したら、担当者の操作は合言葉なし・違う合言葉で 403、正しければ通る。"""
    from fastapi.testclient import TestClient

    from app import config, main
    object.__setattr__(config.settings, "demo_passcode", "right-pass")
    object.__setattr__(config.settings, "db_path", tmp_path / "t.sqlite3")
    try:
        with TestClient(main.app) as c:
            for method, path in [("post", "/api/facilities/1/cards"), ("post", "/api/alerts/3920100/simulate"),
                                 ("get", "/api/facilities/1/feedback"), ("get", "/api/staff/check"),
                                 ("post", "/api/facilities/1/feedback/1/approve"), ("get", "/api/geocode?q=x"),
                                 ("get", "/api/region/overview")]:
                assert c.request(method.upper(), path, json={}).status_code == 403
                assert c.request(method.upper(), path, json={}, headers={"X-Demo-Passcode": "wrong"}).status_code == 403
                main._pass_fail.clear()  # 失敗回数の制限は別のテストで確かめる
            assert c.get("/api/staff/check", headers={"X-Demo-Passcode": "right-pass"}).status_code == 200
            assert c.get("/api/config").status_code == 200          # 公開してよいもの
            assert c.get("/api/alerts/3920100").status_code == 200
    finally:
        object.__setattr__(config.settings, "demo_passcode", "")


def test_views_are_validated(tmp_path):
    """閲覧の記録は決めた値しか受け付けない（ダッシュボードの数字を汚させない）。"""
    from fastapi.testclient import TestClient

    from app import config, main, repo
    object.__setattr__(config.settings, "db_path", tmp_path / "v.sqlite3")
    with TestClient(main.app) as c:
        org = repo.ensure_org("o", "kochi")
        fid = repo.create_facility(org, "宿", 33.56, 133.54, "kochi", "3920100", "")
        assert c.post(f"/api/facilities/{fid}/views", json={"language": "en", "mode": "normal", "source": "qr"}).status_code == 204
        assert c.post(f"/api/facilities/{fid}/views", json={"language": "xx", "mode": "normal"}).status_code == 400
        assert c.post(f"/api/facilities/{fid}/views", json={"language": "en", "mode": "drop"}).status_code == 400
        assert c.post("/api/facilities/999/views", json={"language": "en", "mode": "normal"}).status_code == 404
        assert repo.view_counts() == [{"facility_id": fid, "language": "en", "mode": "normal", "n": 1}]


def test_swapped_units_are_caught():
    # Codex のレビューで実際にすり抜けた「距離と時間の入れ替え」（400 m・5 分 → 5 m・400 分）
    bad = card(("For flood: はりまや橋小学校, about 400 min on foot (5 m in a straight line).", ["F1"]),
               ("Tram stop Harimayabashi (はりまや橋), 20 m, 1 min.", ["F2"]))
    v = validate(bad, FACTS, BANNED)
    assert not v["ok"] and any("単位" in e for e in v["errors"])


def test_wrong_disaster_is_caught():
    # 洪水の避難場所を津波と書く誤り
    bad = card(("For tsunami: はりまや橋小学校, about 5 min on foot (400 m in a straight line).", ["F1"]),
               ("Tram stop Harimayabashi (はりまや橋), 20 m, 1 min.", ["F2"]))
    v = validate(bad, FACTS, BANNED)
    assert not v["ok"] and any("災害種別" in e for e in v["errors"])


def test_passcode_failures_are_limited(tmp_path):
    """合言葉を 10 回間違えたら、その送信元は正しい合言葉でも 429 になる（総当たり対策）。"""
    from fastapi.testclient import TestClient

    from app import config, main
    object.__setattr__(config.settings, "demo_passcode", "right-pass")
    object.__setattr__(config.settings, "db_path", tmp_path / "p.sqlite3")
    main._pass_fail.clear()
    try:
        with TestClient(main.app) as c:
            for _ in range(10):
                assert c.get("/api/staff/check", headers={"X-Demo-Passcode": "guess"}).status_code == 403
            assert c.get("/api/staff/check", headers={"X-Demo-Passcode": "guess"}).status_code == 429
            assert c.get("/api/staff/check", headers={"X-Demo-Passcode": "right-pass"}).status_code == 429
    finally:
        object.__setattr__(config.settings, "demo_passcode", "")
        main._pass_fail.clear()


def test_empty_extra_string_does_not_break_numbers():
    # 英語名が空の施設で、照合が数字を壊さない
    bad = card(("For flood: はりまや橋小学校, about 3 min on foot.", ["F1"]), ("Tram stop はりまや橋, 1 min.", ["F2"]))
    assert not validate(bad, FACTS, BANNED, extra_strings=["", "宿"])["ok"]
    assert validate(GOOD, FACTS, BANNED, extra_strings=["", "宿"])["ok"]


def test_japanese_per_day_phrase_is_allowed():
    # 「平日は1日36便」の「1日」は数量ではない
    facts = [{"id": "F1", "kind": "airport_direct", "key": "airport:x", "from": "高知龍馬空港", "to": "はりまや橋",
              "minutes": 28, "trips_per_weekday": 36, "walk_m": 110, "walk_min": 2, "walk_dir": "NE"}]
    ok = card(("高知龍馬空港からはりまや橋まで28分、平日は1日36便。降りて徒歩2分（110m）。", ["F1"]))
    assert validate(ok, facts, ["安全"])["ok"]


def test_name_translation_checks():
    """避難場所の名前の訳は、空・長すぎ・元にない数字・禁止語を通さない。"""
    from app.names import _ok
    banned = [r"\bsafe\b"]
    assert _ok("はりまや橋小学校", "Harimayabashi Elementary School", banned)
    assert not _ok("はりまや橋小学校", "", banned)
    assert not _ok("はりまや橋小学校", "x" * 81, banned)
    assert not _ok("第2公園", "Park No. 3", banned)          # 数字を変えた
    assert _ok("第2公園", "Park No. 2", banned)
    assert not _ok("中央公園", "Chuo Park (safe area)", banned)
