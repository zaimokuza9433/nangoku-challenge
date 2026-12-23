# Access & Safety Cards ── 宿に貼る、多言語の行き方と避難案内

宿が自分のサイトに貼る、訪日客向けの多言語カード（英語・簡体字・繁体字・韓国語・日本語）のプロトタイプです。ふだんは空港からの行き方を案内し、警報が出ると同じカードが近くの避難場所の案内に変わります。避難場所・交通・3D 都市モデルはすべて公開データから作り、生成 AI は文章を書くことにだけ使います。

南国アールスタジオ株式会社 エンジニア採用課題（オープンデータや AI を活用したアプリの企画と簡易プロトタイプ）として作りました。

**公開中のデモ: https://nangoku.metaverse-tech.com**

| 画面 | URL | 合言葉 |
|---|---|---|
| トップ（何のサービスか・実物のカードの切り替え） | [/](https://nangoku.metaverse-tech.com/) | 不要 |
| 訪日客が見るカード | [/card/1?lang=en](https://nangoku.metaverse-tech.com/card/1?lang=en) | 不要 |
| 地域ダッシュボード（観光協会・自治体向け、2D と PLATEAU の 3D） | [/dashboard](https://nangoku.metaverse-tech.com/dashboard) | 必要（別途お知らせします） |
| 宿の担当者の画面 | [/inn/1](https://nangoku.metaverse-tech.com/inn/1) | 必要 |

警報は気象庁のデータにはまだつないでおらず、デモ用の「警報を再現」ボタンで動かしています。再現中のカードには「訓練表示・実際の警報ではありません」と出ます。宿の名前・英語名・位置は OpenStreetMap に登録されている実在のホテルですが、カードは宿が作成・提供しているものではありません（カードにも各言語でそう表示します）。避難場所・交通は公開データです。

![トップページ。「津波警報が出たら」を押すと、実物のカードが避難案内に切り替わる](docs/img/01_top_tsunami.jpg)

## 何ができるか

| 平時（英語） | 津波警報の再現（韓国語） |
|---|---|
| ![平時のカード](docs/img/02_card_normal_en.jpg) | ![津波警報時のカード](docs/img/03_card_tsunami_ko.jpg) |

1. **宿の住所から、公開データで根拠を集める。** 災害の種類ごとに一番近い指定緊急避難場所（国土地理院）、空港からの直通バスと最寄りの電停・バス停（GTFS-JP）。距離と徒歩時間は計算で出す
2. **AI は文章だけを書く。** 番号を振った根拠だけを渡し、1 文ごとに根拠の番号を付けて返させる
3. **AI の文を機械で照合する。** 数字と単位の組・避難場所の名前・災害名・禁止語（「安全」など）・書き漏らし。通らなければ定型文に差し替える
4. **警報時の避難案内は定型文に固定する。** 照合では文の意味までは保証できないため、警報時は AI を使わない
5. **訪日客の声を AI が訳して仕分け、宿の担当者が承認したものだけを反映する。** 言い回しは用語集に、情報の誤りは「確認中」の印に。公開データは書き換えない
6. **道のりと方角。** 距離と徒歩時間は OpenStreetMap の歩行経路の道のりで出し、地図には道に沿った線を引く。降りた停留所から宿へ「南西へ徒歩 2 分」のように、8 方位も計算して出す
7. **3D で見る。** カードから開く 3D 画面で、宿と避難場所を PLATEAU の建物の上に立てて見せる（津波なら避難ビルの位置と高さが分かる）
8. **地域ダッシュボード。** 警報を再現すると、地域の全部の宿のカードが避難モードに切り替わり、宿から案内先の避難場所への線と、同じ避難場所への集中が見える。3D は PLATEAU の建物と洪水浸水想定区域

![地域ダッシュボードの 3D。大雨・洪水の再現時に PLATEAU の洪水浸水想定区域を重ねる。8 軒中 6 軒が同じ避難場所へ案内している](docs/img/04_dashboard_3d_flood.jpg)

![訪日客向けの 3D（カードの「3D で見る」）。津波の再現時、宿（黄）から道のり 170m 先の避難場所（赤）](docs/img/05_card_3d_tsunami.jpg)

### 実測（2026-12-23、公開サーバー）

- 平時のカード 40 枚（宿 8 軒 × 5 言語）のうち 36 枚が、1 回目の生成で AI の文のまま照合を通過。止まった 4 枚（避難場所の名前の書き換えなど）はいったん定型文で出し、作り直しで AI がもう一度作った（4 枚とも通過）
- 警報時のカード 120 枚は定型文
- テスト 19 件（照合のすり抜けの再現、合言葉、回数制限などを含む）

## 資料

- 企画の 1 枚まとめ: [docs/plan.md](docs/plan.md)
- 仕様書（拡張を見すえた設計）: [docs/spec.md](docs/spec.md)
- 工夫した点・照合の限界・やらなかったこと・本番にするなら: [docs/notes.md](docs/notes.md)

## 手元で動かす

Python 3.12 以降（3.14 で確認）。

```bash
pip install -r requirements.txt
cp .env.example .env                 # OPENROUTER_API_KEY と OPENROUTER_MODEL を入れる（なくても定型文で動く）
python scripts/fetch_data.py kochi   # GTFS を data/gtfs/ に取り込む
uvicorn app.main:app --port 8000
python scripts/seed_demo.py http://localhost:8000   # デモの宿 8 軒（OpenStreetMap のホテル）を登録してカードを作る（任意）
```

http://localhost:8000 がトップ、/dashboard が地域ダッシュボード、/inn が宿の画面です。手元では合言葉なしで動きます（`.env` に `DEMO_PASSCODE` を入れると必要になる）。

テスト: `pip install -r requirements-dev.txt && python -m pytest tests -q`

公開サーバーへの置き方は `Dockerfile` と `deploy/` を参照（既存の Caddy に相乗りする構成）。

## 使ったデータ・API

| データ | 提供元 | ライセンス |
|---|---|---|
| 指定緊急避難場所データ（地理院タイル `skhb01`〜`08`） | 国土地理院 | 国土地理院コンテンツ利用規約 |
| 住所検索 API、地理院タイル | 国土地理院 | 同上 |
| 空港連絡バス・路面電車・路線バスの GTFS-JP | とさでん交通、高知駅前観光（GTFS データリポジトリ） | CC BY 4.0 |
| 3D 都市モデル（建物 LOD1、洪水浸水想定区域）高知市 2023 年度 | 国土交通省 Project PLATEAU | PLATEAU のサイトポリシーに従う |
| 宿の名前・英語名・位置、歩行経路（FOSSGIS の OSRM） | © OpenStreetMap contributors | ODbL |
| LLM | OpenRouter 経由の `anthropic/claude-haiku-5.5` | ― |

## 構成

```
app/
  main.py            API と画面（トップ・カード・宿の画面・地域ダッシュボード）
  sources/           データの取り込み口（避難場所タイル、GTFS）。地域ごとに差し替える
  regions/kochi.json 地域の設定（交通データ、気象庁の地域コード、PLATEAU）
  facts.py           根拠を集めて番号を振る
  langpacks/         言語パック（定型文、禁止語、災害名の訳）
  prompts/           プロンプト（版つき）
  llm/               AI の呼び出し口（OpenRouter）
  validate.py        AI の出力の照合
  generate.py        生成の流れ（警報時は定型文に固定、使い回し、記録）
  feedback.py        訪日客の声の仕分けと承認
  repo.py            保存処理（SQLite）
  static/            画面（landing / card / index / dashboard）
scripts/             データの取り込み、デモの宿の登録
deploy/              公開サーバー用の compose と Caddy の設定
tests/
```
