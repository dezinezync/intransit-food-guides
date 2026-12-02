#!/usr/bin/env python3
"""Build the published food guide JSON (v1) from the source files.

See docs/published-format.md for the output format.
Python 3.11+. Standard library only. `jsonschema` is optional.
"""

from __future__ import annotations

import argparse
import datetime
import difflib
import hashlib
import json
import math
import re
import shutil
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote

SCHEMA_VERSION = 1
LICENCE = "CC BY 4.0"
SLUG_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")

# Adjustable limits. A walk outside this pace is probably a typo.
MIN_METRES_PER_MINUTE = 30
MAX_METRES_PER_MINUTE = 120

# Adjustable limits for the walk against the straight-line distance (needs --stations).
MIN_WALK_RATIO = 0.8
MAX_WALK_RATIO = 4.0
MAX_WALK_EXTRA_METRES = 300

EARTH_RADIUS_METRES = 6_371_000
PLACEHOLDER_PREFIX = "REPLACEME"
HINT_COUNT = 3

SCHEMA_FILES = {
    "city": "city.schema.json",
    "guide": "guide.schema.json",
    "place": "place.schema.json",
    "community": "community.schema.json",
}

Json = dict[str, Any]


class Errors:
    """Collects `path: message` lines."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.items: list[str] = []

    def add(self, path: Path, message: str) -> None:
        try:
            shown = path.relative_to(self.root).as_posix()
        except ValueError:
            shown = path.as_posix()
        self.items.append(f"{shown}: {message}")

    def __bool__(self) -> bool:
        return bool(self.items)


class SchemaChecker:
    """Validates source files with `jsonschema`, offline."""

    def __init__(self, schema_dir: Path) -> None:
        import jsonschema  # noqa: PLC0415 (optional dependency)

        schemas = {p.name: json.loads(p.read_text("utf-8")) for p in schema_dir.glob("*.schema.json")}
        self._validators: dict[str, Any] = {}
        try:
            from referencing import Registry, Resource  # noqa: PLC0415

            registry = Registry().with_resources(
                (name, Resource.from_contents(schema)) for name, schema in schemas.items()
            )
            extra = {"registry": registry}
        except ImportError:  # jsonschema older than 4.18
            extra = {"resolver": jsonschema.RefResolver.from_schema(schemas["common.schema.json"], store=schemas)}
        for kind, filename in SCHEMA_FILES.items():
            self._validators[kind] = jsonschema.Draft202012Validator(schemas[filename], **extra)

    def problems(self, kind: str, data: Any) -> list[str]:
        found = sorted(self._validators[kind].iter_errors(data), key=lambda e: list(map(str, e.path)))
        return [f"{'/'.join(map(str, e.path)) or '(root)'}: {e.message}" for e in found]


def make_schema_checker(schema_dir: Path, require: bool) -> SchemaChecker | None:
    try:
        return SchemaChecker(schema_dir)
    except ImportError:
        if require:
            print("error: --require-schema is set but the jsonschema package is not installed", file=sys.stderr)
            sys.exit(1)
        print("warning: jsonschema is not installed, schema validation skipped", file=sys.stderr)
        return None


def norm(text: str) -> str:
    return " ".join(text.split()).casefold()


def haversine_metres(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_METRES * math.asin(math.sqrt(a))


def dump_bytes(data: Json) -> bytes:
    return (json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def drop_none(pairs: list[tuple[str, Any]]) -> Json:
    """Builds a dict in the given key order and leaves out absent (None) values."""
    return {key: value for key, value in pairs if value is not None}


class Context:
    """Everything one build run shares."""

    def __init__(
        self,
        root: Path,
        errors: Errors,
        schema: SchemaChecker | None,
        stations: dict[str, dict[tuple[str, str], Json]] | None,
        today: datetime.date,
    ) -> None:
        self.root = root
        self.errors = errors
        self.schema = schema
        self.stations = stations
        self.today = today
        self.communities: dict[str, Json] = {}
        self.used_communities: set[str] = set()


def load_source(ctx: Context, path: Path, kind: str) -> Json | None:
    """Reads a JSON file and runs the schema. Returns None when it is unusable."""
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        ctx.errors.add(path, f"cannot read JSON: {exc}")
        return None
    if ctx.schema:
        problems = ctx.schema.problems(kind, data)
        for problem in problems:
            ctx.errors.add(path, f"schema: {problem}")
        if problems:
            return None
    if not isinstance(data, dict):
        ctx.errors.add(path, "must be a JSON object")
        return None
    return data


def check_slug(ctx: Context, path: Path, name: str, what: str) -> bool:
    if SLUG_RE.fullmatch(name):
        return True
    ctx.errors.add(path, f"{what} '{name}' must be lowercase letters, digits and single hyphens")
    return False


def subdirs(path: Path) -> list[Path]:
    return sorted(p for p in path.iterdir() if p.is_dir() and not p.name.startswith(".")) if path.is_dir() else []


# Communities


def load_communities(ctx: Context) -> None:
    for folder in subdirs(ctx.root / "communities"):
        check_slug(ctx, folder, folder.name, "community folder")
        file = folder / "community.json"
        if not file.is_file():
            ctx.errors.add(folder, "community.json is missing")
            continue
        data = load_source(ctx, file, "community")
        if data is None:
            continue
        try:
            ctx.communities[folder.name] = {"name": data["name"], "url": data.get("url"), "dir": folder}
        except (KeyError, TypeError):
            ctx.errors.add(file, "malformed community")


def community_output(ctx: Context, community_id: str) -> Json:
    info = ctx.communities[community_id]
    logo: Json | None = None
    if (info["dir"] / "logo.png").is_file():
        logo = {"light": f"communities/{community_id}/logo.png"}
        if (info["dir"] / "logo-dark.png").is_file():
            logo["dark"] = f"communities/{community_id}/logo-dark.png"
    return drop_none([("id", community_id), ("name", info["name"]), ("url", info["url"]), ("logo", logo)])


# Places


def check_place_semantics(ctx: Context, path: Path, place: Json, region: str) -> None:
    errors = ctx.errors
    lat, lon = place["coordinate"]["latitude"], place["coordinate"]["longitude"]
    if lat == 0 and lon == 0:
        errors.add(path, "coordinate is (0, 0)")
    try:
        verified = datetime.date.fromisoformat(place["lastVerified"])
        if verified > ctx.today:
            errors.add(path, f"lastVerified {verified} is in the future")
    except ValueError:
        errors.add(path, f"lastVerified '{place['lastVerified']}' is not a real date")

    for key in ("applePlaceID", "googlePlaceID"):
        value = place.get("maps", {}).get(key)
        if isinstance(value, str) and value.startswith(PLACEHOLDER_PREFIX):
            errors.add(path, f"maps.{key} is still the placeholder '{value}'")

    pairs = [(norm(s["name"]), norm(s["line"])) for s in place["stations"]]
    if len(pairs) != len(set(pairs)):
        errors.add(path, "the stations are the same name and line")

    for station in place["stations"]:
        pace = station["walkMetres"] / station["walkMinutes"]
        if not MIN_METRES_PER_MINUTE <= pace <= MAX_METRES_PER_MINUTE:
            errors.add(
                path,
                f"station '{station['name']}': walking pace {pace:.0f} m/min is outside "
                f"{MIN_METRES_PER_MINUTE}-{MAX_METRES_PER_MINUTE}",
            )
        if ctx.stations is not None:
            check_station_lookup(ctx, path, place, station, region)


def check_station_lookup(ctx: Context, path: Path, place: Json, station: Json, region: str) -> None:
    row = lookup_station(ctx, path, station, region)
    if row is None:
        return
    straight = haversine_metres(
        place["coordinate"]["latitude"], place["coordinate"]["longitude"], row["latitude"], row["longitude"]
    )
    walk = station["walkMetres"]
    if walk < MIN_WALK_RATIO * straight:
        ctx.errors.add(
            path,
            f"station '{station['name']}': walkMetres {walk} is under {MIN_WALK_RATIO} x the "
            f"straight-line distance ({straight:.0f} m)",
        )
    elif walk > MAX_WALK_RATIO * straight + MAX_WALK_EXTRA_METRES:
        ctx.errors.add(
            path,
            f"station '{station['name']}': walkMetres {walk} is over {MAX_WALK_RATIO} x the "
            f"straight-line distance ({straight:.0f} m) + {MAX_WALK_EXTRA_METRES} m",
        )


def lookup_station(ctx: Context, path: Path, station: Json, region: str) -> Json | None:
    assert ctx.stations is not None
    rows = ctx.stations.get(norm(region))
    if rows is None:
        ctx.errors.add(path, f"region '{region}' is not in the station lookup")
        return None
    row = rows.get((norm(station["name"]), norm(station["line"])))
    if row is None:
        names = sorted({r["name"] for r in rows.values()})
        close = difflib.get_close_matches(station["name"], names, n=HINT_COUNT, cutoff=0.5)
        hint = f" Close names in {region}: {', '.join(close)}." if close else ""
        ctx.errors.add(path, f"station '{station['name']}' on '{station['line']}' is not in the lookup.{hint}")
    return row


def place_output(ctx: Context, place_id: str, place: Json, region: str) -> Json:
    stations = []
    for station in place["stations"]:
        row = ctx.stations.get(norm(region), {}).get((norm(station["name"]), norm(station["line"]))) if ctx.stations else None
        stations.append(
            drop_none(
                [
                    ("name", station["name"]),
                    ("line", station["line"]),
                    ("stationID", row["stationID"] if row else None),
                    ("lineID", row["lineID"] if row else None),
                    ("walkMinutes", station["walkMinutes"]),
                    ("walkMetres", station["walkMetres"]),
                    ("exit", station.get("exit")),
                ]
            )
        )
    return drop_none(
        [
            ("id", place_id),
            ("name", place["name"]),
            ("localName", place.get("localName")),
            ("area", place.get("area")),
            ("coordinate", {"latitude": place["coordinate"]["latitude"], "longitude": place["coordinate"]["longitude"]}),
            ("stations", stations),
            ("maps", map_links(place)),
            ("mustTry", place["mustTry"]),
            ("note", place.get("note")),
            ("diet", place.get("diet")),
            ("priceBand", place.get("priceBand")),
            ("payments", place.get("payments")),
            ("lastVerified", place["lastVerified"]),
        ]
    )


def map_links(place: Json) -> Json:
    lat, lon = place["coordinate"]["latitude"], place["coordinate"]["longitude"]
    ids = place.get("maps", {})
    if ids.get("applePlaceID"):
        apple = f"https://maps.apple.com/place?place-id={quote(ids['applePlaceID'], safe='')}"
    else:
        apple = f"https://maps.apple.com/?ll={lat},{lon}&q={quote(place['name'], safe='')}"
    google = f"https://www.google.com/maps/search/?api=1&query={lat},{lon}"
    if ids.get("googlePlaceID"):
        google += f"&query_place_id={quote(ids['googlePlaceID'], safe='')}"
    return {"apple": apple, "google": google}


def build_places(ctx: Context, guide_dir: Path, region: str) -> list[Json]:
    places_dir = guide_dir / "places"
    if not places_dir.is_dir():
        return []
    out: list[Json] = []
    for file in sorted(places_dir.iterdir()):
        if file.name == ".gitkeep":
            continue
        if file.suffix != ".json" or not file.is_file():
            ctx.errors.add(file, "only place .json files are allowed here")
            continue
        place_id = file.stem
        if not check_slug(ctx, file, place_id, "place file name"):
            continue
        place = load_source(ctx, file, "place")
        if place is None:
            continue
        if place.get("closed") is True:
            continue
        try:
            check_place_semantics(ctx, file, place, region)
            out.append(place_output(ctx, place_id, place, region))
        except (KeyError, TypeError, ValueError, AttributeError):
            ctx.errors.add(file, "malformed place (install jsonschema for details)")
    return sorted(out, key=lambda p: p["id"])


# Guides and cities


def check_guide_communities(ctx: Context, path: Path, guide: Json) -> None:
    listed = guide.get("communities", [])
    for community_id in listed:
        if community_id not in ctx.communities:
            ctx.errors.add(path, f"community '{community_id}' is not in /communities")
    for contributor in guide.get("contributors", []):
        community_id = contributor.get("community")
        if community_id is None:
            continue
        if community_id not in ctx.communities:
            ctx.errors.add(path, f"contributor '{contributor.get('name')}': community '{community_id}' is not in /communities")
        elif community_id not in listed:
            ctx.errors.add(
                path,
                f"contributor '{contributor.get('name')}': community '{community_id}' is not in this guide's communities",
            )


def build_guide(ctx: Context, guide_dir: Path, region: str) -> Json | None:
    file = guide_dir / "guide.json"
    if not file.is_file():
        ctx.errors.add(guide_dir, "guide.json is missing")
        return None
    guide = load_source(ctx, file, "guide")
    places = build_places(ctx, guide_dir, region)
    if guide is None:
        return None
    try:
        check_guide_communities(ctx, file, guide)
        listed = [c for c in guide.get("communities", []) if c in ctx.communities]
        ctx.used_communities.update(listed)
        return drop_none(
            [
                ("id", guide_dir.name),
                ("name", guide["name"]),
                ("summary", guide.get("summary")),
                ("communities", [community_output(ctx, c) for c in listed]),
                ("contributors", [drop_none([(k, c.get(k)) for k in ("name", "url", "community")]) for c in guide["contributors"]]),
                ("places", places),
            ]
        )
    except (KeyError, TypeError, AttributeError):
        ctx.errors.add(file, "malformed guide (install jsonschema for details)")
        return None


def build_city(ctx: Context, city_dir: Path) -> Json | None:
    check_slug(ctx, city_dir, city_dir.name, "city folder")
    file = city_dir / "city.json"
    if not file.is_file():
        ctx.errors.add(city_dir, "city.json is missing")
        return None
    city = load_source(ctx, file, "city")
    if city is None:
        return None
    try:
        region, listed = city["region"], list(city["guides"])
    except (KeyError, TypeError):
        ctx.errors.add(file, "malformed city")
        return None

    folders = {p.name: p for p in subdirs(city_dir / "guides")}
    for guide_id in listed:
        if guide_id not in folders:
            ctx.errors.add(file, f"guide '{guide_id}' has no folder in guides/")
    for name, folder in folders.items():
        check_slug(ctx, folder, name, "guide folder")
        if name not in listed:
            ctx.errors.add(folder, "guide folder is not listed in city.json")

    guides = [g for gid in listed if gid in folders and (g := build_guide(ctx, folders[gid], region))]
    return {"schemaVersion": SCHEMA_VERSION, "region": region, "licence": LICENCE, "guides": guides}


def check_unique_regions(ctx: Context, cities: dict[str, Json]) -> None:
    seen: dict[str, str] = {}
    for slug, city in sorted(cities.items()):
        key = norm(city["region"])
        if key in seen:
            ctx.errors.add(ctx.root / "cities" / slug, f"region '{city['region']}' is also used by '{seen[key]}'")
        seen[key] = slug


def load_station_lookup(path: Path) -> dict[str, dict[tuple[str, str], Json]]:
    data = json.loads(path.read_text("utf-8"))
    return {
        norm(region): {(norm(row["name"]), norm(row["line"])): row for row in rows}
        for region, rows in data["regions"].items()
    }


# Output


def write_output(ctx: Context, out_dir: Path, cities: dict[str, Json]) -> list[str]:
    target = out_dir / "v1"
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    entries = []
    for slug, city in cities.items():
        payload = dump_bytes(city)
        (target / f"{slug}.json").write_bytes(payload)
        entries.append(
            {
                "region": city["region"],
                "file": f"{slug}.json",
                "sha256": hashlib.sha256(payload).hexdigest(),
                "guides": [
                    {"id": g["id"], "name": g["name"], "placeCount": len(g["places"])} for g in city["guides"]
                ],
            }
        )
    index = {"schemaVersion": SCHEMA_VERSION, "cities": sorted(entries, key=lambda e: e["region"])}
    (target / "index.json").write_bytes(dump_bytes(index))
    for community_id in sorted(ctx.used_communities):
        copy_logos(ctx.communities[community_id]["dir"], target / "communities" / community_id)
    return [
        f"{slug}: {city['region']}, {len(city['guides'])} guide(s), "
        f"{sum(len(g['places']) for g in city['guides'])} place(s)"
        for slug, city in cities.items()
    ]


def copy_logos(source: Path, dest: Path) -> None:
    for name in ("logo.png", "logo-dark.png"):
        if (source / name).is_file():
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / name, dest / name)


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    default_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description="Build the published food guide JSON.")
    parser.add_argument("--root", type=Path, default=default_root)
    parser.add_argument("--out", type=Path, default=None, help="default: <root>/dist")
    parser.add_argument("--stations", type=Path, default=None, help="private station lookup JSON")
    parser.add_argument("--require-schema", action="store_true", help="fail when jsonschema is missing")
    parser.add_argument("--check", action="store_true", help="validate only, write nothing")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    root = args.root.resolve()
    out_dir = (args.out or root / "dist").resolve()
    errors = Errors(root)
    schema = make_schema_checker(root / "schema", args.require_schema)
    stations = None
    if args.stations:
        try:
            stations = load_station_lookup(args.stations)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            print(f"error: cannot read the station lookup: {type(exc).__name__}", file=sys.stderr)
            return 1

    ctx = Context(root, errors, schema, stations, datetime.date.today())
    load_communities(ctx)
    cities = {}
    for city_dir in subdirs(root / "cities"):
        city = build_city(ctx, city_dir)
        if city is not None:
            cities[city_dir.name] = city
    check_unique_regions(ctx, cities)

    if errors:
        for line in errors.items:
            print(line, file=sys.stderr)
        print(f"{len(errors.items)} error(s)", file=sys.stderr)
        return 1
    if args.check:
        print(f"ok: {len(cities)} city(ies) checked, nothing written")
        return 0
    for line in write_output(ctx, out_dir, cities):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
