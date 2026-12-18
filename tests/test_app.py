import io
import json
import re
import sqlite3
from pathlib import Path
from uuid import UUID

import pytest

from app import REGIONS, create_app


@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path / "test.sqlite3")
    app.testing = True
    client = app.test_client()
    client.get("/")
    return client


def post(client, path, **values):
    with client.session_transaction() as session:
        values["csrf_token"] = session["csrf"]
    response = client.post(path, data=values, follow_redirects=True)
    assert response.status_code == 200
    return response.text


def export(client):
    return client.get("/settings/export.json").json


def upload(client, data):
    raw = data if isinstance(data, bytes) else json.dumps(data).encode()
    return post(client, "/settings/import", file=(io.BytesIO(raw), "test.json"))


def test_empty(client):
    for path in ("/", "/settings", "/trips/new"):
        assert client.get(path).status_code == 200
    assert "まだ旅行の記録がありません" in client.get("/").text
    assert client.post("/trips/new", data={"name": "架空"}).status_code == 400


def test_crud(client):
    assert "checked" in client.get("/trips/new?region=pref:26").text
    html = post(client, "/trips/new", region_ids=["pref:26", "pref:26"], memo="架空")
    assert "旅行を保存しました" in html and "1 / 47" in html
    t = export(client)["trips"][0]
    key = t["id"]
    UUID(key)
    assert t["region_ids"] == ["pref:26"]
    path = "/trips/" + key
    assert "架空" in client.get(path + "/edit").text
    html = post(
        client, path + "/edit", name="架空の旅", region_ids=["pref:01", "world:250"]
    )
    assert (
        "2の国・地域" in html
        and '"focus": ["pref:01", "world:250", "world:392"]' in html
    )
    assert "架空の旅" in client.get(path + "/delete").text
    assert len(export(client)["trips"]) == 1
    assert "0 / 47" in post(client, path + "/delete")
    with sqlite3.connect(client.application.config["DATABASE"]) as conn:
        assert not conn.execute("select * from trip_regions").fetchall()


def test_union(client):
    path = "/regions/pref:26/"
    assert "1 / 47" in post(client, path + "mark")
    for name in ("架空一", "架空二"):
        assert "1 / 47" in post(client, "/trips/new", name=name, region_ids="pref:26")
    assert "1 / 47" in post(client, path + "unmark")
    html = client.get("/?region=world:392").text
    assert "1の国・地域" in html and html.count("架空一") == 2
    for index, t in enumerate(export(client)["trips"]):
        assert f"{1 - index} / 47" in post(client, f"/trips/{t['id']}/delete")
    assert "0の国・地域" in client.get("/?map=world").text


def test_world_mark(client):
    assert "1の国・地域" in post(client, "/regions/world:392/mark")
    assert "0 / 47" in client.get("/").text
    assert "0の国・地域" in post(client, "/regions/world:392/unmark")


@pytest.mark.parametrize("query", ["京都府", "kyoto", "pref:26"])
def test_search(client, query):
    assert "/regions/pref:26/mark" in client.get("/", query_string={"q": query}).text
    assert "見つかりません" in client.get("/?q=xyzxyz").text


def test_order(client):
    post(client, "/trips/new", name="未定")
    post(
        client,
        "/trips/new",
        name="年越し",
        start_date="2024-12-31",
        end_date="2025-01-02",
    )
    post(client, "/trips/new", name="春旅", end_date="2024-03-01")
    post(client, "/trips/new", region_ids="pref:26", start_date="2025-01-01")
    html = client.get("/").text.split("<h1>旅の記録")[1]
    positions = [
        html.index(x)
        for x in [
            "2025年",
            ">京都府</a>",
            "2024年",
            "2024-12-31〜2025-01-02",
            "年越し",
            "2024-03-01",
            "春旅",
            "日付なし",
            "未定",
        ]
    ]
    assert positions == sorted(positions)


@pytest.mark.parametrize(
    "start,end,label",
    [
        ("2023-02-29", "", "開始日"),
        ("", "2024-13-01", "終了日"),
        ("20240102", "", "開始日"),
        ("2024-03-01", "2024-02-29", "終了日"),
    ],
)
def test_invalid(client, start, end, label):
    html = post(
        client,
        "/trips/new",
        name="仮の旅",
        memo="架空メモ",
        region_ids="pref:01",
        start_date=start,
        end_date=end,
    )
    assert (
        label + "は" in html
        and "仮の旅" in html
        and "架空メモ" in html
        and "checked" in html
    )
    assert (start or end) in html and not export(client)["trips"]


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"region_ids": "pref:99"},
        {"name": "名" * 101},
        {"name": "仮", "memo": "文" * 1001},
    ],
)
def test_validation(client, fields):
    post(client, "/trips/new", **fields)
    assert not export(client)["trips"]


def test_roundtrip(client):
    post(client, "/trips/new", name="仮の旅行", region_ids="pref:26")
    post(client, "/regions/world:250/mark")
    data = export(client)
    assert data["app"] == "tabiato" and data["version"] == 2 and data["exported_at"]
    assert data["manual_visits"] == ["world:250"]
    t = data["trips"][0]
    assert set(t) == {"id", "name", "memo", "start_date", "end_date", "region_ids"}
    data["trips"].append(dict(t, id="new"))
    t["name"] = "上書き禁止"
    data["manual_visits"].append("pref:02")
    assert "旅行を1件追加（重複1件）／訪問マークを1件追加（重複1件）" in upload(
        client, data
    )
    assert {t["name"] for t in export(client)["trips"]} == {"仮の旅行"}


@pytest.mark.parametrize(
    "bad",
    [
        {"manual_visits": ["pref:01", "world:999"]},
        {"manual_visits": "pref:01"},
        {"trips": [{}]},
        {"version": 3},
    ],
)
def test_rollback(client, bad):
    data = export(client)
    data["trips"] = [
        dict(id="test", name="架空", start_date="", end_date="", memo="", region_ids=[])
    ]
    data.update(bad)
    assert "件追加" not in upload(client, data)
    assert not export(client)["trips"] and not export(client)["manual_visits"]


def test_broken(client):
    assert "壊れ" in upload(client, b"{")
    assert "20MB" in upload(client, b" " * (20 * 1024**2 + 1))
    assert "開始日" in upload(
        client,
        dict(app="tabiato", version=1, trips=[dict(title="仮", date="2025-02-29")]),
    )


def test_old(client):
    data = dict(
        app="tabiato",
        version=1,
        trips=[
            dict(
                title="旧版",
                date="2020-01-01",
                endDate="2020-01-02",
                prefectures=["京都", "大阪府"],
                countries=[36, "392", "FR", "USA"],
                destinations=[
                    "Somaliland",
                    "Kosovo",
                    "N. Cyprus",
                    "Indian Ocean Ter.",
                    "Siachen Glacier",
                ],
            ),
            dict(note="メモだけ", id="old"),
            dict(name="行き先なし", startDate="2024-01-01"),
        ],
        visited_prefectures=["東京"],
        visited_countries=["Canada"],
        manual_visits=["004"],
    )
    assert "旅行を3件追加" in upload(client, data)
    result = export(client)
    assert set(result["manual_visits"]) == {"pref:13", "world:124", "world:004"}
    trips = {t["name"]: t for t in result["trips"]}
    assert trips[""]["memo"] == "メモだけ" and trips[""]["id"] == "old"
    assert trips["行き先なし"]["region_ids"] == []
    assert set(trips["旧版"]["region_ids"]) == {
        "pref:26",
        "pref:27",
        "world:036",
        "world:392",
        "world:250",
        "world:840",
    } | {i for i in REGIONS if i.startswith("world:x-")}
    assert "重複3件" in upload(client, result)


def test_maps():
    ids = set()
    for label, count, pattern in [
        ("japan", 47, r"pref:\d{2}"),
        ("world", 240, r"world:(\d{3}|x-[a-z-]+)"),
    ]:
        features = json.loads(Path(f"static/data/{label}.geojson").read_bytes())[
            "features"
        ]
        assert len(features) == count
        for f in features:
            props = f["properties"]
            key = props["id"]
            assert re.fullmatch(pattern, key) and key not in ids
            assert (
                props.items() <= REGIONS[key].items() and f["geometry"]["coordinates"]
            )
            ids.add(key)
    assert ids == REGIONS.keys()


def test_invalid_date_remains_editable(client):
    html = post(client, "/trips/new", name="仮", start_date="2025-02-29")
    assert 'type="text" name="start_date" value="2025-02-29"' in html
    assert 'type="date" name="end_date"' in html


def test_old_numeric_id(client):
    data = dict(app="tabiato", version=1, trips=[dict(id=0, title="仮")])
    upload(client, data)
    assert export(client)["trips"][0]["id"] == "0"
    assert "重複1件" in upload(client, data)


def test_empty_legacy_roundtrip(client):
    old = dict(app="tabiato", version=1, trips=[dict(id="empty")])
    assert "旅行を1件追加" in upload(client, old)
    backup = client.get("/settings/export.json")
    post(client, "/trips/empty/delete")
    assert not export(client)["trips"]
    assert "旅行を1件追加" in upload(client, backup.data)
    assert export(client)["trips"] == backup.json["trips"]


def test_export_utf8(client):
    post(client, "/trips/new", name="旅", memo="日本語のメモ")
    assert "日本語のメモ".encode() in client.get("/settings/export.json").data


def test_invalid_unicode(client):
    data = export(client)
    data["manual_visits"] = ["pref:01", "\ud800"]
    assert "JSONファイルが壊れています" in upload(client, data)
    assert export(client)["manual_visits"] == []


def test_legacy_ashmore(client):
    old = dict(app="tabiato", version=1, visited_countries=["Ashmore and Cartier Is."])
    upload(client, old)
    assert export(client)["manual_visits"] == ["world:036"]


def test_import_at_size_limit(client):
    data = export(client)
    data["manual_visits"] = ["pref:01"]
    raw = json.dumps(data).encode().ljust(20 * 1024**2)
    assert "訪問マークを1件追加" in upload(client, raw)
