"""Tests for scripts/build.py. All fixture data is fake."""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("build", REPO / "scripts" / "build.py")
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)

PNG = b"\x89PNG\r\n\x1a\nfake"


def place(**overrides):
    data = {
        "name": "Example Misal House",
        "coordinate": {"latitude": 10.0, "longitude": 20.0},
        "stations": [{"name": "Central Station", "line": "Red Line", "walkMinutes": 5, "walkMetres": 400}],
        "mustTry": {"en": "Misal pav"},
        "lastVerified": "2026-01-01",
    }
    data.update(overrides)
    return data


class Fixture:
    """A fake source tree in a temp dir."""

    def __init__(self, test: unittest.TestCase) -> None:
        self.root = Path(tempfile.mkdtemp())
        test.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        shutil.copytree(REPO / "schema", self.root / "schema")
        self.out = self.root / "dist"
        self.write("cities/testville/city.json", {"region": "Testville", "guides": ["misal"]})
        self.write(
            "cities/testville/guides/misal/guide.json",
            {"name": {"en": "Test Misal Guide"}, "summary": {"en": "Fake."}, "contributors": [{"name": "Test Person"}]},
        )
        self.write("cities/testville/guides/misal/places/example-misal-house.json", place())

    def write(self, rel: str, data) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, bytes):
            path.write_bytes(data)
        else:
            path.write_text(json.dumps(data), "utf-8")
        return path

    def add_community(self, community_id="test-club", dark=False) -> None:
        self.write(
            f"communities/{community_id}/community.json",
            {"name": "Test Club", "url": "https://example.com", "logoPermission": {"grantedBy": "Nobody", "date": "2026-01-01"}},
        )
        self.write(f"communities/{community_id}/logo.png", PNG)
        if dark:
            self.write(f"communities/{community_id}/logo-dark.png", PNG)

    def set_guide(self, **fields) -> None:
        guide = json.loads((self.root / "cities/testville/guides/misal/guide.json").read_text())
        guide.update(fields)
        self.write("cities/testville/guides/misal/guide.json", guide)

    def lookup(self, **row_overrides) -> Path:
        row = {"stationID": 123, "name": "Central Station", "lineID": 4, "line": "Red Line", "latitude": 10.0009, "longitude": 20.0}  # about 100 m from the place
        row.update(row_overrides)
        return self.write("lookup.json", {"regions": {"Testville": [row]}})

    def run(self, *extra: str):
        err, out = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            code = build.main(["--root", str(self.root), "--out", str(self.out), *extra])
        return code, out.getvalue(), err.getvalue()

    def city(self) -> dict:
        return json.loads((self.out / "v1/testville.json").read_text("utf-8"))


class BuildTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fx = Fixture(self)

    def assertFails(self, *extra: str, containing: str) -> str:
        code, _, err = self.fx.run(*extra)
        self.assertEqual(code, 1, err)
        self.assertIn(containing, err)
        return err

    def test_happy_path_shape_and_key_order(self) -> None:
        code, out, err = self.fx.run()
        self.assertEqual(code, 0, err)
        self.assertIn("testville", out)
        city = self.fx.city()
        self.assertEqual(list(city), ["schemaVersion", "region", "licence", "guides"])
        guide = city["guides"][0]
        self.assertEqual(list(guide), ["id", "name", "summary", "communities", "contributors", "places"])
        p = guide["places"][0]
        self.assertEqual(list(p), ["id", "name", "coordinate", "stations", "maps", "mustTry", "lastVerified"])
        self.assertEqual(p["id"], "example-misal-house")
        self.assertEqual(list(p["stations"][0]), ["name", "line", "walkMinutes", "walkMetres"])
        index = json.loads((self.fx.out / "v1/index.json").read_text("utf-8"))
        self.assertEqual(list(index), ["schemaVersion", "cities"])
        self.assertEqual(list(index["cities"][0]), ["region", "file", "sha256", "guides"])
        self.assertEqual(index["cities"][0]["guides"], [{"id": "misal", "name": {"en": "Test Misal Guide"}, "placeCount": 1}])
        raw = (self.fx.out / "v1/testville.json").read_bytes()
        self.assertTrue(raw.endswith(b"}\n"))
        self.assertNotIn(b'": ', raw)
        self.assertNotIn(b'", ', raw)

    def test_deterministic(self) -> None:
        self.fx.run()
        first = {p.name: p.read_bytes() for p in (self.fx.out / "v1").iterdir() if p.is_file()}
        self.fx.run()
        second = {p.name: p.read_bytes() for p in (self.fx.out / "v1").iterdir() if p.is_file()}
        self.assertEqual(first, second)

    def test_index_sha256_matches_city_file(self) -> None:
        self.fx.run()
        index = json.loads((self.fx.out / "v1/index.json").read_text("utf-8"))
        digest = hashlib.sha256((self.fx.out / "v1/testville.json").read_bytes()).hexdigest()
        self.assertEqual(index["cities"][0]["sha256"], digest)

    def test_zero_place_guide(self) -> None:
        (self.fx.root / "cities/testville/guides/misal/places/example-misal-house.json").unlink()
        self.fx.write("cities/testville/guides/misal/places/.gitkeep", b"")
        code, _, err = self.fx.run()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.fx.city()["guides"][0]["places"], [])

    def test_closed_place_skipped(self) -> None:
        self.fx.write("cities/testville/guides/misal/places/closed-misal-house.json", place(name="Closed Misal House", closed=True))
        self.fx.run()
        ids = [p["id"] for p in self.fx.city()["guides"][0]["places"]]
        self.assertEqual(ids, ["example-misal-house"])
        self.assertNotIn(b"closed", (self.fx.out / "v1/testville.json").read_bytes())

    def test_places_sorted_by_id(self) -> None:
        self.fx.write("cities/testville/guides/misal/places/a-first.json", place(name="A First"))
        self.fx.run()
        ids = [p["id"] for p in self.fx.city()["guides"][0]["places"]]
        self.assertEqual(ids, ["a-first", "example-misal-house"])

    def test_map_urls_without_ids(self) -> None:
        self.fx.run()
        maps = self.fx.city()["guides"][0]["places"][0]["maps"]
        self.assertEqual(maps["apple"], "https://maps.apple.com/?ll=10.0,20.0&q=Example%20Misal%20House")
        self.assertEqual(maps["google"], "https://www.google.com/maps/search/?api=1&query=10.0,20.0")

    def test_map_urls_with_ids(self) -> None:
        self.fx.write(
            "cities/testville/guides/misal/places/example-misal-house.json",
            place(maps={"applePlaceID": "ABCDEFGH12", "googlePlaceID": "ChIJfakefakefake"}),
        )
        self.fx.run()
        maps = self.fx.city()["guides"][0]["places"][0]["maps"]
        self.assertEqual(maps["apple"], "https://maps.apple.com/place?place-id=ABCDEFGH12")
        self.assertEqual(
            maps["google"],
            "https://www.google.com/maps/search/?api=1&query=10.0,20.0&query_place_id=ChIJfakefakefake",
        )

    def test_station_lookup_adds_ids(self) -> None:
        lookup = self.fx.lookup(name="central  STATION")
        code, _, err = self.fx.run("--stations", str(lookup))
        self.assertEqual(code, 0, err)
        station = self.fx.city()["guides"][0]["places"][0]["stations"][0]
        self.assertEqual(list(station), ["name", "line", "stationID", "lineID", "walkMinutes", "walkMetres"])
        self.assertEqual((station["stationID"], station["lineID"]), (123, 4))

    def test_unresolved_station_fails_with_hint(self) -> None:
        lookup = self.fx.lookup(name="Central Stations", line="Blue Line")
        err = self.assertFails("--stations", str(lookup), containing="example-misal-house.json")
        self.assertIn("Central Stations", err)

    def test_region_missing_from_lookup_fails(self) -> None:
        lookup = self.fx.write("lookup.json", {"regions": {"Elsewhere": []}})
        self.assertFails("--stations", str(lookup), containing="not in the station lookup")

    def test_distance_limit_fails(self) -> None:
        far = self.fx.lookup(latitude=10.1)  # about 11 km away, walk says 400 m
        self.assertFails("--stations", str(far), containing="walkMetres")
        near_but_long = self.fx.lookup(latitude=10.0001)  # about 11 m away, walk says 400 m
        self.assertFails("--stations", str(near_but_long), containing="over")

    def test_pace_check_fails(self) -> None:
        bad = place(stations=[{"name": "Central Station", "line": "Red Line", "walkMinutes": 1, "walkMetres": 500}])
        self.fx.write("cities/testville/guides/misal/places/example-misal-house.json", bad)
        self.assertFails(containing="walking pace")

    def test_unknown_community_fails(self) -> None:
        self.fx.set_guide(communities=["no-such-club"])
        self.assertFails(containing="no-such-club")

    def test_contributor_community_must_be_listed(self) -> None:
        self.fx.add_community()
        self.fx.set_guide(contributors=[{"name": "Test Person", "community": "test-club"}])
        self.assertFails(containing="not in this guide's communities")

    def test_unlisted_guide_folder_fails(self) -> None:
        self.fx.write("cities/testville/guides/extra/guide.json", {"name": {"en": "Extra"}, "contributors": []})
        self.assertFails(containing="not listed in city.json")

    def test_listed_guide_without_folder_fails(self) -> None:
        self.fx.write("cities/testville/city.json", {"region": "Testville", "guides": ["misal", "ghost"]})
        self.assertFails(containing="ghost")

    def test_placeholder_maps_id_fails(self) -> None:
        self.fx.write(
            "cities/testville/guides/misal/places/example-misal-house.json",
            place(maps={"applePlaceID": "REPLACEME"}),
        )
        self.assertFails(containing="placeholder")

    def test_zero_coordinate_future_date_and_same_station_fail(self) -> None:
        station = {"name": "Central Station", "line": "Red Line", "walkMinutes": 5, "walkMetres": 400}
        bad = place(
            coordinate={"latitude": 0, "longitude": 0},
            lastVerified="2999-01-01",
            stations=[station, dict(station, name=" central  station ")],
        )
        self.fx.write("cities/testville/guides/misal/places/example-misal-house.json", bad)
        err = self.assertFails(containing="(0, 0)")
        self.assertIn("future", err)
        self.assertIn("same name and line", err)

    def test_not_a_real_date_fails(self) -> None:
        self.fx.write("cities/testville/guides/misal/places/example-misal-house.json", place(lastVerified="2026-02-30"))
        self.assertFails(containing="not a real date")

    def test_bad_slug_fails(self) -> None:
        self.fx.write("cities/testville/guides/misal/places/Bad_Name.json", place())
        self.assertFails(containing="Bad_Name")

    def test_duplicate_region_fails(self) -> None:
        self.fx.write("cities/other/city.json", {"region": "testville", "guides": ["g"]})
        self.fx.write("cities/other/guides/g/guide.json", {"name": {"en": "G"}, "contributors": []})
        self.assertFails(containing="is also used by")

    def test_logo_copy_and_dark_absence(self) -> None:
        self.fx.add_community("test-club")
        self.fx.add_community("dark-club", dark=True)
        self.fx.add_community("unused-club")
        self.fx.set_guide(communities=["test-club", "dark-club"])
        code, _, err = self.fx.run()
        self.assertEqual(code, 0, err)
        communities = self.fx.city()["guides"][0]["communities"]
        self.assertEqual(list(communities[0]), ["id", "name", "url", "logo"])
        self.assertEqual(communities[0]["logo"], {"light": "communities/test-club/logo.png"})
        self.assertNotIn("dark", communities[0]["logo"])
        self.assertEqual(communities[1]["logo"]["dark"], "communities/dark-club/logo-dark.png")
        v1 = self.fx.out / "v1/communities"
        self.assertEqual((v1 / "test-club/logo.png").read_bytes(), PNG)
        self.assertFalse((v1 / "test-club/logo-dark.png").exists())
        self.assertTrue((v1 / "dark-club/logo-dark.png").exists())
        self.assertFalse((v1 / "unused-club").exists())
        self.assertNotIn(b"logoPermission", (self.fx.out / "v1/testville.json").read_bytes())

    def test_check_writes_nothing(self) -> None:
        code, _, err = self.fx.run("--check")
        self.assertEqual(code, 0, err)
        self.assertFalse(self.fx.out.exists())

    def test_stale_output_is_wiped(self) -> None:
        self.fx.write("dist/v1/stale.json", {})
        self.fx.run()
        self.assertFalse((self.fx.out / "v1/stale.json").exists())

    def test_failed_build_keeps_old_output(self) -> None:
        self.fx.run()
        self.fx.set_guide(communities=["no-such-club"])
        self.fx.run()
        self.assertTrue((self.fx.out / "v1/index.json").exists())


class RealRepoTests(unittest.TestCase):
    def test_real_repo_check_passes(self) -> None:
        err, out = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            code = build.main(["--root", str(REPO), "--check"])
        self.assertEqual(code, 0, err.getvalue())


if __name__ == "__main__":
    unittest.main()
