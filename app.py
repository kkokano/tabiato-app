import json
import os
import secrets
import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import uuid4

from flask import (
    Flask,
    abort,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

REGIONS = {
    r["id"]: r
    for r in json.loads(
        (Path(__file__).parent / "static/data/regions.json").read_bytes()
    )
}
JAPAN = "world:392"
FIELDS = ("name", "start_date", "end_date", "memo")
SCHEMA = """
CREATE TABLE IF NOT EXISTS regions(id TEXT PRIMARY KEY, kind TEXT CHECK(kind IN ('pref','world')), name TEXT, name_en TEXT);
CREATE TABLE IF NOT EXISTS manual_visits(region_id TEXT PRIMARY KEY REFERENCES regions(id));
CREATE TABLE IF NOT EXISTS trips(id TEXT PRIMARY KEY, name TEXT, start_date TEXT, end_date TEXT, memo TEXT);
CREATE TABLE IF NOT EXISTS trip_regions(
 trip_id TEXT REFERENCES trips(id) ON DELETE CASCADE,
 region_id TEXT REFERENCES regions(id) ON DELETE CASCADE,
 PRIMARY KEY(trip_id,region_id));
"""


def db():
    if "db" not in g:
        from flask import current_app

        g.db = sqlite3.connect(current_app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys=ON")
    return g.db


def trips():
    rows = {
        r["id"]: dict(r, region_ids=[])
        for r in db().execute("SELECT * FROM trips ORDER BY rowid DESC")
    }
    for link in db().execute("SELECT * FROM trip_regions ORDER BY rowid"):
        rows[link["trip_id"]]["region_ids"].append(link["region_id"])
    return list(rows.values())


def marks():
    return [
        r[0]
        for r in db().execute("SELECT region_id FROM manual_visits ORDER BY region_id")
    ]


def expanded(ids):
    result = set(ids)
    if any(i.startswith("pref:") for i in result):
        result.add(JAPAN)
    return result


def map_for(ids):
    return "world" if any(i.startswith("world:") for i in ids) else "japan"


def describe(t):
    ids = t["region_ids"]
    places = "、".join(REGIONS[i]["name"] for i in ids)
    day = t["start_date"] or t["end_date"]
    return dict(
        t,
        places=places,
        title=t["name"].strip() or places or "無題の旅行",
        year=day[:4],
        day=day,
        dates="〜".join(filter(None, [t["start_date"], t["end_date"]])) or "日付なし",
        map=map_for(ids),
    )


def valid_date(value):
    try:
        return not value or date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def validate(t, allow_empty=False):
    if not all(isinstance(t.get(k), str) for k in FIELDS):
        raise ValueError("旅行名・日付・メモは文字列で指定してください")
    ids = t.get("region_ids")
    if not isinstance(ids, list):
        raise ValueError("行き先は配列で指定してください")
    for i in ids:
        if not isinstance(i, str) or i not in REGIONS:
            raise ValueError(f"行き先に不明な地域IDがあります（{str(i)[:80]}）")
    if not allow_empty and not ids and not t["name"].strip():
        raise ValueError("旅行名か行き先を入力してください")
    for field, label, limit in [("name", "旅行名", 100), ("memo", "メモ", 1000)]:
        if len(t[field]) > limit:
            raise ValueError(f"{label}は{limit}文字以内にしてください")
    for field, label in [("start_date", "開始日"), ("end_date", "終了日")]:
        if not valid_date(t[field]):
            raise ValueError(f"{label}は実在する日付（YYYY-MM-DD）を入力してください")
    if t["end_date"] and t["end_date"] < t["start_date"]:
        raise ValueError("終了日は開始日以降にしてください")


def save_trip(t, editing=False):
    if editing:
        db().execute(
            "UPDATE trips SET name=:name,start_date=:start_date,end_date=:end_date,memo=:memo WHERE id=:id",
            t,
        )
        db().execute("DELETE FROM trip_regions WHERE trip_id=?", (t["id"],))
    else:
        db().execute(
            "INSERT INTO trips VALUES(:id,:name,:start_date,:end_date,:memo)", t
        )
    db().executemany(
        "INSERT INTO trip_regions VALUES(?,?)",
        [(t["id"], i) for i in dict.fromkeys(t["region_ids"])],
    )


def aliases(legacy=False):
    result = {}
    if legacy:
        result["Ashmore and Cartier Is.".casefold()] = "world:036"
    for key, r in REGIONS.items():
        names = [key, r["name"], r["name_en"]]
        if legacy:
            if r["kind"] == "pref":
                names.append(r["name"][:-1])
            elif r["country_code"]:
                names.extend(
                    [
                        r["alpha2"],
                        r["alpha3"],
                        r["country_code"],
                        str(int(r["country_code"])),
                    ]
                )
        for name in names:
            result[name.casefold()] = key
    return result


def array(obj, key):
    values = obj.get(key, [])
    if not isinstance(values, list):
        raise ValueError(f"{key} は配列で指定してください")
    return values


def legacy_ids(obj, keys):
    lookup = aliases(True)
    for key in keys:
        for value in array(obj, key):
            region = lookup.get(str(value).strip().casefold())
            if not region:
                raise ValueError(f"旧版の不明な地域です（{str(value)[:80]}）")
            yield region


def check_unicode(value):
    # JSONのエスケープから復元された孤立サロゲートも保存前に検出する。
    if isinstance(value, str):
        value.encode("utf-8")
    elif isinstance(value, list):
        for item in value:
            check_unicode(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            key.encode("utf-8")
            check_unicode(item)


def import_records(data):
    check_unicode(data)
    if (
        not isinstance(data, dict)
        or data.get("app") != "tabiato"
        or type(data.get("version")) != int
        or data["version"] not in (1, 2)
    ):
        raise ValueError("たびあと形式（version 1 または 2）を選んでください")
    old = data["version"] == 1
    if old:
        keys = ["manual_visits", "visited_prefectures", "visited_countries"]
        if not any(k in data for k in keys + ["trips"]):
            raise ValueError("記録の項目がありません")
        visits = list(legacy_ids(data, keys))
    else:
        if not {"trips", "manual_visits"} <= data.keys():
            raise ValueError("旅行または訪問マークの項目がありません")
        visits = array(data, "manual_visits")
    added = marked = 0
    records = array(data, "trips")
    with db():
        for t in records:
            if not isinstance(t, dict):
                raise ValueError("旅行の形式が違います")
            if old:
                old_id = t.get("id")
                if type(old_id) is int:
                    old_id = str(old_id)
                t = dict(
                    id=old_id or str(uuid4()),
                    name=t.get("name", t.get("title", "")),
                    memo=t.get("memo", t.get("note", "")),
                    start_date=t.get(
                        "start_date", t.get("startDate", t.get("date", ""))
                    ),
                    end_date=t.get("end_date", t.get("endDate", "")),
                    region_ids=list(
                        legacy_ids(
                            t,
                            [
                                "prefectures",
                                "countries",
                                "regions",
                                "destinations",
                                "region_ids",
                            ],
                        )
                    ),
                )
            key = t.get("id")
            if (
                not isinstance(key, str)
                or not key.strip()
                or "/" in key
                or key in (".", "..")
                or any(ord(c) < 32 for c in key)
            ):
                raise ValueError("旅行IDが不正です")
            # 旧版から引き継いだ全項目が空の旅行も再取り込みできるようにする
            validate(t, allow_empty=True)
            if not db().execute("SELECT 1 FROM trips WHERE id=?", (key,)).fetchone():
                save_trip(t)
                added += 1
        for i in visits:
            if not isinstance(i, str) or i not in REGIONS:
                raise ValueError(f"訪問マークに不明な地域IDがあります（{str(i)[:80]}）")
            marked += (
                db()
                .execute("INSERT OR IGNORE INTO manual_visits VALUES(?)", (i,))
                .rowcount
            )
    return f"旅行を{added}件追加（重複{len(records) - added}件）／訪問マークを{marked}件追加（重複{len(visits) - marked}件）"


def create_app(database=None):
    app = Flask(__name__)
    app.json.ensure_ascii = False
    app.secret_key = os.getenv("TABIATO_SECRET_KEY") or secrets.token_hex(32)
    Path(app.instance_path).mkdir(exist_ok=True)
    app.config.update(
        DATABASE=database or Path(app.instance_path) / "tabiato.sqlite3",
        MAX_CONTENT_LENGTH=21 * 1024**2,
    )
    app.jinja_env.globals["regions"] = REGIONS

    @app.teardown_appcontext
    def close(error):
        conn = g.pop("db", None)
        if conn:
            conn.close()

    with app.app_context(), db():
        db().executescript(SCHEMA)
        db().executemany(
            """INSERT INTO regions VALUES(:id,:kind,:name,:name_en)
  ON CONFLICT(id) DO UPDATE SET kind=excluded.kind,name=excluded.name,name_en=excluded.name_en""",
            REGIONS.values(),
        )

    @app.before_request
    def csrf():
        session.setdefault("csrf", secrets.token_hex(32))
        if request.method == "POST" and not secrets.compare_digest(
            session["csrf"].encode(), request.form.get("csrf_token", "").encode()
        ):
            abort(400, "ページを再読み込みしてください")

    @app.get("/")
    def home():
        args = request.args
        rows = sorted(map(describe, trips()), key=lambda t: t["day"], reverse=True)
        selected = next((t for t in rows if t["id"] == args.get("trip")), None)
        region = REGIONS.get(args.get("region"))
        query = args.get("q", "").strip()
        if query:
            region = REGIONS.get(aliases().get(query.casefold()))
            if not region:
                flash("該当する地域が見つかりません")
        mode = "world" if args.get("map") == "world" else "japan"
        if region:
            mode = map_for([region["id"]])
        elif selected and "map" not in args:
            mode = selected["map"]
        manual = marks()
        visited = expanded(manual + [i for t in rows for i in t["region_ids"]])
        prefs = sum(i.startswith("pref:") for i in visited)
        count = (
            f"{prefs} / 47 都道府県"
            if mode == "japan"
            else f"{len(visited) - prefs}の国・地域"
        )
        related = [
            t for t in rows if region and region["id"] in expanded(t["region_ids"])
        ]
        focus = expanded(selected["region_ids"]) if selected else set()
        return render_template(
            "home.html",
            rows=rows,
            trip=selected,
            region=region,
            related=related,
            manual=manual,
            visited=sorted(visited),
            focus=sorted(focus),
            mode=mode,
            count=count,
        )

    @app.post("/regions/<region_id>/<action>")
    def mark(region_id, action):
        if region_id not in REGIONS or action not in ("mark", "unmark"):
            abort(404)
        adding = action == "mark"
        with db():
            db().execute(
                "INSERT OR IGNORE INTO manual_visits VALUES(?)"
                if adding
                else "DELETE FROM manual_visits WHERE region_id=?",
                (region_id,),
            )
        flash("訪問マークを付けました" if adding else "訪問マークを外しました")
        return redirect(url_for("home", map=map_for([region_id]), region=region_id))

    def find_trip(key):
        return next((t for t in trips() if t["id"] == key), None) or abort(404)

    @app.route("/trips/new", methods=["GET", "POST"])
    @app.route("/trips/<key>/edit", methods=["GET", "POST"])
    def edit(key=None):
        region = request.args.get("region")
        t = find_trip(key) if key else dict.fromkeys(FIELDS, "")
        if not key:
            t["region_ids"] = [region] if region in REGIONS else []
        if request.method == "POST":
            t = {k: request.form.get(k, "") for k in FIELDS}
            t.update(
                id=key or str(uuid4()), region_ids=request.form.getlist("region_ids")
            )
            try:
                validate(t)
            except ValueError as error:
                flash(str(error))
            else:
                with db():
                    save_trip(t, bool(key))
                flash("旅行を保存しました")
                return redirect(
                    url_for("home", trip=t["id"], map=map_for(t["region_ids"]))
                )
        return render_template(
            "edit.html", t=t, editing=bool(key), valid_date=valid_date
        )

    @app.route("/trips/<key>/delete", methods=["GET", "POST"])
    def delete(key):
        t = find_trip(key)
        if request.method == "POST":
            with db():
                db().execute("DELETE FROM trips WHERE id=?", (key,))
            flash("旅行を削除しました")
            return redirect(url_for("home"))
        return render_template("delete.html", t=describe(t))

    @app.get("/settings")
    def settings():
        return render_template("settings.html")

    @app.get("/settings/export.json")
    def export():
        response = jsonify(
            app="tabiato",
            version=2,
            exported_at=datetime.now(UTC).isoformat(),
            trips=trips(),
            manual_visits=marks(),
        )
        response.headers["Content-Disposition"] = (
            "attachment; filename=tabiato-export.json"
        )
        return response

    @app.errorhandler(413)
    def oversized(error):
        flash("ファイルは20MB以内にしてください")
        return redirect(url_for("settings"))

    @app.post("/settings/import")
    def upload():
        file = request.files.get("file")
        try:
            if not file:
                raise ValueError("JSONファイルを選択してください")
            raw = file.read()
            if len(raw) > 20 * 1024**2:
                abort(413)
            flash(import_records(json.loads(raw)))
        except (json.JSONDecodeError, UnicodeError, RecursionError):
            flash("JSONファイルが壊れています")
        except ValueError as error:
            flash(str(error))
        return redirect(url_for("settings"))

    return app
