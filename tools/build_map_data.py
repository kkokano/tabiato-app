"""uv run --with shapely --with pyshp --with pycountry --with babel python tools/build_map_data.py"""

import argparse
import json
import re
import shutil
import tempfile
import zipfile
from pathlib import Path
from urllib.request import urlretrieve

import pycountry
import shapefile
from babel import Locale
from shapely import get_parts, set_precision, union_all
from shapely.geometry import Polygon, box, mapping, shape

OUT = Path(__file__).resolve().parents[1] / "static/data"
PREFS = [
    "Hokkaido",
    "Aomori",
    "Iwate",
    "Miyagi",
    "Akita",
    "Yamagata",
    "Fukushima",
    "Ibaraki",
    "Tochigi",
    "Gunma",
    "Saitama",
    "Chiba",
    "Tokyo",
    "Kanagawa",
    "Niigata",
    "Toyama",
    "Ishikawa",
    "Fukui",
    "Yamanashi",
    "Nagano",
    "Gifu",
    "Shizuoka",
    "Aichi",
    "Mie",
    "Shiga",
    "Kyoto",
    "Osaka",
    "Hyogo",
    "Nara",
    "Wakayama",
    "Tottori",
    "Shimane",
    "Okayama",
    "Hiroshima",
    "Yamaguchi",
    "Tokushima",
    "Kagawa",
    "Ehime",
    "Kochi",
    "Fukuoka",
    "Saga",
    "Nagasaki",
    "Kumamoto",
    "Oita",
    "Miyazaki",
    "Kagoshima",
    "Okinawa",
]
SPECIAL = {
    "Somaliland": "ソマリランド",
    "Kosovo": "コソボ",
    "N. Cyprus": "北キプロス",
    "Indian Ocean Ter.": "インド洋地域",
    "Siachen Glacier": "シアチェン氷河",
}
SHORT = {
    "US": "アメリカ",
    "HK": "香港",
    "MO": "マカオ",
    "PS": "パレスチナ",
    "VA": "バチカン",
    "GB": "イギリス",
}


def split_dateline(poly):
    # 南極の底辺は南極点を通るので、そのまま残す。
    ring = poly[0]
    if not any(abs(x - u) > 180 and y > -89 for (x, y), (u, _) in zip(ring, ring[1:])):
        return [poly]

    # 経度を0〜360度にそろえてから東経180度で切り、左右の端に戻す。
    rings = [[(x % 360, y) for x, y in points] for points in poly]
    land = Polygon(rings[0], rings[1:])
    parts = []
    for west, offset in [(0, 0), (180, 360)]:
        clipped = land.intersection(box(west, -90, west + 180, 90))
        for part in get_parts(clipped):
            if part.area:
                parts.append([
                    [[round(x - offset, 3), round(y, 3)] for x, y in points]
                    for points in mapping(part)["coordinates"]
                ])
    return parts


def world(path):
    data = json.loads(path.read_bytes())
    sx, sy = data["transform"]["scale"]
    tx, ty = data["transform"]["translate"]
    arcs = []
    for arc in data["arcs"]:
        x = y = 0
        points = []
        for dx, dy in arc:
            x += dx
            y += dy
            points.append([round(x * sx + tx, 3), round(y * sy + ty, 3)])
        arcs.append(points)

    def ring(indices):
        result = []
        for i in indices:
            # 負の番号はビット反転した番号の線を逆向きにたどる
            line = arcs[i] if i >= 0 else arcs[~i][::-1]
            result.extend(line[1:] if result else line)
        return result

    names = Locale.parse("ja").territories
    groups = {}
    for f in data["objects"]["countries"]["geometries"]:
        en = f["properties"]["name"]
        code = f.get("id")
        if code:
            country = pycountry.countries.get(numeric=code)
            a, b = country.alpha_2, country.alpha_3
            name = SHORT.get(a, names[a])
        else:
            a = b = None
            name = SPECIAL[en]
        key = "world:" + (code or "x-" + re.sub("[^a-z]+", "-", en.lower()).strip("-"))
        props = dict(
            id=key,
            kind="world",
            name=name,
            name_en=en,
            alpha2=a,
            alpha3=b,
            country_code=code,
        )
        _, polys = groups.setdefault(key, (props, []))
        for poly in [f["arcs"]] if f["type"] == "Polygon" else f["arcs"]:
            polys.extend(split_dateline([ring(r) for r in poly]))
    return sorted(groups.values(), key=lambda item: item[0]["name"])


def japan(path, tmp):
    with zipfile.ZipFile(path) as z:
        for ext in ("shp", "shx", "dbf"):
            filename = max(
                (n for n in z.namelist() if n.lower().endswith("." + ext)),
                key=lambda n: z.getinfo(n).file_size,
            )
            with z.open(filename) as src, (tmp / ("jp." + ext)).open("wb") as dst:
                shutil.copyfileobj(src, dst)
    groups = {}
    with shapefile.Reader(str(tmp / "jp.shp"), encoding="utf8") as reader:
        for row in reader.iterShapeRecords():
            code = row.record.N03_007[:2]
            name = row.record.N03_001
            geom = shape(row.shape.__geo_interface__)
            if not geom.is_valid:
                geom = geom.buffer(0)
            groups.setdefault((code, name), []).append(geom)
    for (code, name), parts in sorted(groups.items()):
        print(code, name, flush=True)
        merged = union_all(parts).simplify(0.01)
        polys = [
            mapping(p)["coordinates"]
            for p in get_parts(set_precision(merged, 0.0001))
            if p.area > 0.0001
        ]
        yield (
            dict(
                id="pref:" + code,
                kind="pref",
                name=name,
                name_en=PREFS[int(code) - 1],
                alpha2=None,
                alpha3=None,
                country_code=None,
            ),
            polys,
        )


def save(file, data):
    (OUT / file).write_text(
        json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf8"
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ksj-zip", type=Path)
    parser.add_argument("--world-json", type=Path)
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)

        def source(path, url):
            if path and path.exists():
                return path
            dest = tmp / url.split("/")[-1]
            urlretrieve(url, dest)
            return dest

        atlas = source(
            args.world_json,
            "https://cdn.jsdelivr.net/npm/world-atlas@2.0.2/countries-50m.json",
        )
        archive = source(
            args.ksj_zip,
            "https://nlftp.mlit.go.jp/ksj/gml/data/N03/N03-2024/N03-20240101_GML.zip",
        )
        regions = []
        for label, rows, count in [
            ("japan", japan(archive, tmp), 47),
            ("world", world(atlas), 240),
        ]:
            features = []
            for props, polys in rows:
                regions.append(props)
                features.append(
                    dict(
                        type="Feature",
                        properties={
                            k: props[k] for k in ("id", "kind", "name", "name_en")
                        },
                        geometry=dict(type="MultiPolygon", coordinates=polys),
                    )
                )
            assert len(features) == count
            save(label + ".geojson", dict(type="FeatureCollection", features=features))
        save("regions.json", regions)


if __name__ == "__main__":
    main()
