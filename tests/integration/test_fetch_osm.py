"""End-to-end tests of scripts/fetch_osm.py with a mocked Overpass server (no network)."""

import json
import shutil
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from scripts.fetch_osm import main as fetch_main

from travel_planner.db.osm_import import read_csv, write_csv

FIXTURES = Path(__file__).parents[1] / "fixtures"
PRIMARY = "http://primary.test/api"
FALLBACK = "http://fallback.test/api"


def overpass_payload(name: str) -> dict:
    return json.loads((FIXTURES / "overpass" / name).read_text(encoding="utf-8"))


class FakeOverpass:
    """Answers city and place queries from fixtures. ``fail`` decides per call whether to fail."""

    def __init__(self, fail: Callable[[str, str], bool] = lambda url, query: False) -> None:
        self.fail = fail
        self.calls: list[tuple[str, str]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        query = httpx.QueryParams(request.content.decode()).get("data", "")
        url = str(request.url)
        self.calls.append((url, query))
        if self.fail(url, query):
            return httpx.Response(503)
        if "out tags bb" in query:
            return httpx.Response(200, json=overpass_payload("cities.json"))
        for relation in ("201", "202"):
            if f"area(3600000{relation})" in query:
                return httpx.Response(200, json=overpass_payload(f"places_{relation}.json"))
        return httpx.Response(400)


@pytest.fixture
def dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    monkeypatch.setenv("OVERPASS_URL_PRIMARY", PRIMARY)
    monkeypatch.setenv("OVERPASS_URL_FALLBACK", FALLBACK)
    monkeypatch.chdir(tmp_path)  # no real .env is picked up
    seed_dir = tmp_path / "seed"
    seed_dir.mkdir()
    for name in ("city_sources.csv", "categories.csv", "countries.csv"):
        shutil.copy(FIXTURES / "seed" / name, seed_dir / name)
    return seed_dir, tmp_path / "raw"


def run(dirs: tuple[Path, Path], fake: FakeOverpass, *extra: str) -> int:
    seed_dir, cache_dir = dirs
    argv = ["--seed-dir", str(seed_dir), "--cache-dir", str(cache_dir), *extra]
    return fetch_main(argv, transport=httpx.MockTransport(fake), backoff_s=0, pause_s=0)


def test_successful_fetch_writes_csvs_and_cache(dirs: tuple[Path, Path]) -> None:
    seed_dir, cache_dir = dirs
    fake = FakeOverpass()

    assert run(dirs, fake) == 0

    places = read_csv(seed_dir / "places.csv")
    assert [(p["place_id"], p["osm_id"]) for p in places] == [
        ("1", "1001"), ("2", "1005"), ("3", "1003"), ("4", "1002"), ("5", "2001"),
    ]  # fmt: skip
    assert [c["name"] for c in read_csv(seed_dir / "cities.csv")] == ["Alpha", "Beta"]
    assert len(read_csv(seed_dir / "price_estimates.csv")) == 2 * 4 * 3
    assert sorted(p.name for p in cache_dir.iterdir()) == [
        "_cities.json",
        "alpha.json",
        "beta.json",
    ]
    assert not list(seed_dir.glob("*.tmp"))
    assert len(fake.calls) == 3


def test_second_run_uses_the_cache(dirs: tuple[Path, Path]) -> None:
    run(dirs, FakeOverpass())
    fake = FakeOverpass()
    assert run(dirs, fake) == 0
    assert fake.calls == []


def test_force_refetches_and_keeps_developer_prices(dirs: tuple[Path, Path]) -> None:
    seed_dir, _ = dirs
    run(dirs, FakeOverpass())
    rows = read_csv(seed_dir / "places.csv")
    for row in rows:
        if row["osm_id"] == "1003":
            row.update(estimated_price_min="2", estimated_price_max="3", price_source="sign")
    write_csv(seed_dir / "places.csv", list(rows[0]), rows)

    fake = FakeOverpass()
    assert run(dirs, fake, "--force") == 0

    assert len(fake.calls) == 3
    viewpoint = next(r for r in read_csv(seed_dir / "places.csv") if r["osm_id"] == "1003")
    assert (viewpoint["place_id"], viewpoint["estimated_price_max"]) == ("3", "3")


def test_failed_city_leaves_existing_csvs_untouched(
    dirs: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    seed_dir, cache_dir = dirs
    (seed_dir / "places.csv").write_text("previous content\n", encoding="utf-8")
    fake = FakeOverpass(fail=lambda url, query: "area(3600000202)" in query)

    assert run(dirs, fake) == 1

    assert (seed_dir / "places.csv").read_text(encoding="utf-8") == "previous content\n"
    assert not (seed_dir / "cities.csv").exists()
    assert not list(seed_dir.glob("*.tmp"))
    assert (cache_dir / "alpha.json").exists()  # the successful city is cached for next time
    assert not (cache_dir / "beta.json").exists()
    err = capsys.readouterr().err
    assert "Beta: all endpoints failed" in err and "No CSV file was changed" in err

    # Next run only fetches the city that failed.
    retry = FakeOverpass()
    assert run(dirs, retry) == 0
    assert len(retry.calls) == 1 and "area(3600000202)" in retry.calls[0][1]


def test_fallback_endpoint_is_used_and_logged(
    dirs: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    _, cache_dir = dirs
    fake = FakeOverpass(fail=lambda url, query: url == PRIMARY and "area(3600000201)" in query)

    assert run(dirs, fake) == 0

    assert (
        json.loads((cache_dir / "alpha.json").read_text(encoding="utf-8"))["endpoint"] == FALLBACK
    )
    out = capsys.readouterr().out
    assert "Alpha      elements=8     attempts=3 " in out and f"endpoint={FALLBACK}" in out
