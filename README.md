# たびあと

訪れた場所を地図に塗り、年ごとに旅行を振り返る、一人用の日本語Webアプリです。記録は自分のPCに保存します。

![架空の旅行を登録したホーム画面](docs/screenshot.png)

## 機能

- 日本・世界の地図を切り替え、拡大・縮小・移動しながら訪問済みの地域と訪問数を確認できます。地図を押すか、日本語名・英語名・地域IDで検索すると、訪問状態と関連する旅行が開きます。
- 地域だけを残したいときは、手動で訪問マークを付け外しできます。手動のマークと旅行の行き先を合わせ、同じ地域は1回だけ数えます。最後の記録を消すと未訪問に戻ります。
- 都道府県を1つでも訪れると世界地図で日本が1件になります。日本を直接登録しても都道府県は塗られません。
- 旅行の追加・編集・確認後の削除ができます。地域から追加するとその場所が選択済みになります。行き先は絞り込んで複数選べます。旅行名（100文字以内）か行き先が必須で、開始日・終了日・メモ（1000文字以内）は任意です。
- 年別一覧では旅行名が空なら地名を表示します。開始日の新しい順で、年越しは開始年、片方だけならその日を使い、日付なしは最後にまとめます。旅行を選ぶと詳細と行き先の輪郭を表示します。国・地域を含む旅行は世界地図で開き、都道府県も含む場合は日本も強調します。
- 設定で記録をJSONに書き出したり、別の環境の記録を追加したりできます。

## 起動方法

Python 3.11以上とuvを使います。WSLの作業フォルダで次を実行し、同じPCのブラウザから <http://localhost:5000> を開きます。

```sh
uv sync
uv run flask --app app run
```

初回起動時に SQLite の `instance/tabiato.sqlite3` が作られます。各POSTでセッションのCSRFトークンを検証します。環境変数 `TABIATO_SECRET_KEY` が未設定の場合は起動ごとに鍵が変わるので、再起動後は開いていたフォームを読み込み直してください。

## データの書き出し・取り込み

設定の「JSONを書き出す」でファイルを保存します。地域IDを使う version 2 の例です。

```json
{
  "app": "tabiato",
  "version": 2,
  "exported_at": "2025-04-01T00:00:00+00:00",
  "trips": [
    {
      "id": "fc5831a9-183d-4134-973e-ee5a10798338",
      "name": "架空の旅",
      "start_date": "2025-03-01",
      "end_date": "",
      "memo": "",
      "region_ids": ["pref:26", "world:250"]
    }
  ],
  "manual_visits": ["pref:01"]
}
```

書き出しは日本語をそのまま含むUTF-8形式です。取り込み時は旧版・現行版ともに旅行名・行き先・メモがすべて空の旅行も復元できます。

「記録の取り込み」で20MB以内のファイルを選びます。同じ旅行ID・訪問マークは既存の記録を優先し、追加数と重複数を表示します。不明な地域、無効な日付、壊れたJSONなどがあれば全体を取り消します。

旧版は `app` が `tabiato`、`version` が数値の `1` で、次の形式を想定しています。

- `trips` の各旅行は `id`（省略時はUUIDを発行）、`name` または `title`、`start_date`・`startDate`・`date` のいずれか、`end_date` または `endDate`、`memo` または `note` を持ちます。日付は YYYY-MM-DD または空文字です。行き先が空の旅行やメモだけの旅行も残します。
- 行き先は `prefectures`、`countries`、`regions`、`destinations` の配列をまとめます。都道府県名は「京都府」「京都」の両方、国は数値・3桁文字列・英字2文字・英字3文字のコードまたは地図の英語名で指定できます。
- Ashmore and Cartier Is. はオーストラリア（`world:036`）に変換します。国コードのない Somaliland、Kosovo、N. Cyprus、Indian Ocean Ter.、Siachen Glacier は英語名から固定IDに変換します。
- ファイル直下の `visited_prefectures`、`visited_countries`、`manual_visits` は同じ規則で手動マークに変換します。

## 地図データの出典・利用条件・加工内容

地図は同梱のGeoJSONとLeafletで描画し、外部タイルを使いません。

- 日本は国土交通省「[国土数値情報 行政区域データ（2024年）](https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-N03-2024.html)」を加工して作成しました。利用には同サイトの利用条件が適用されます。全国のシェープファイルを行政区域コードの先頭2桁と都道府県名でまとめ、境界を結合し、0.01度で簡略化しました。座標を小数4桁に揃え、面積0.0001平方度以下の微小ポリゴンを除きました。
- 世界は [World Atlas v2.0.2](https://github.com/topojson/world-atlas/tree/v2.0.2) の countries-50m.json を使用しました。元データは Natural Earth（パブリックドメイン）です。TopoJSONをGeoJSONに変換し、同一コードの地物をまとめ、コードのない地域に固定IDを付け、座標を小数3桁に丸めました。日本語名はBabelの地域名を一部短縮しています。
- [Leaflet 1.9.4](https://leafletjs.com/) はBSD-2-Clauseです。[ライセンス全文](static/vendor/LICENSE)を同梱しています。

### 再生成

通常の起動には再生成は不要です。次のコマンドは素材をダウンロードし、`static/data/` の日本・世界の地図と地域マスタを更新します。地図生成用ライブラリはこのコマンドだけで使います。

```sh
uv run --with shapely --with pyshp --with pycountry --with babel python tools/build_map_data.py
```

手元の素材を使う場合は末尾に `--ksj-zip ../raw/N03-20240101_GML.zip --world-json ../raw/countries-50m.json` を付けます。

## テスト

`uv run pytest` で一時データベースと架空の記録を使って検証します。

## Gitに入れないもの

本物の旅行記録、SQLite（instance/ 以下）、書き出したJSON、パスワード・APIキー・.env はローカルで管理してください。
