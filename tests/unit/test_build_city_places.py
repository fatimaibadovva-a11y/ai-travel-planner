"""The OSM → seed builder: pure functions on small fake OSM data (no network, no files)."""

import copy
import importlib.util
from pathlib import Path
from typing import Any

SCRIPT = Path(__file__).parents[2] / "scripts" / "build_city_places.py"
spec = importlib.util.spec_from_file_location("build_city_places", SCRIPT)
assert spec is not None and spec.loader is not None
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)

SOURCE = {
    "city_id": "90",
    "slug": "testtown",
    "name_az": "Şəhərı",
    "name_en": "Testtown",
    "radius_km": "5",
}
TOWN = {
    "type": "node",
    "id": 1,
    "lat": 40.0,
    "lon": 47.0,
    "tags": {"place": "town", "name": "Şəhərı", "name:en": "Testtown"},
}


def element(number: int, name: str, lat: float = 40.01, **tags: str) -> dict[str, Any]:
    tags = {"name": name, **{k.replace("_az", ":az"): v for k, v in tags.items()}}
    return {"type": "node", "id": number, "lat": lat, "lon": 47.01, "tags": tags}


def raw(*extra: dict[str, Any]) -> dict[str, Any]:
    elements = [
        TOWN,
        element(10, "Hotel One", tourism="hotel"),
        element(11, "Hotel Two", tourism="hostel"),
        *[element(20 + i, f"Yemək {i}", amenity="restaurant") for i in range(3)],
        element(30, "City Museum", tourism="museum", name_az="Şəhər Muzeyi"),
        element(31, "Green Park", leisure="park"),
        element(32, "Old Fort", historic="fort"),
        element(33, "Cümə Məscidi", amenity="place_of_worship"),
        *extra,
    ]
    return {"fetched_at": "2026-12-03T10:00:00+00:00", "elements": elements}


def test_city_is_built_with_names_settings_prices_and_aliases() -> None:
    data = raw()
    built = builder.build_city(SOURCE, data)

    places = {p["name"]: p for p in built["places"]}
    assert len(places) == 9 and built["city"]["osm_place_node"] == 1
    assert places["City Museum"]["name_az"] == "Şəhər Muzeyi"
    assert [places[n]["indoor_outdoor"] for n in ("City Museum", "Green Park", "Old Fort")] == [
        "indoor",
        "outdoor",
        "mixed",
    ]
    assert places["Green Park"]["estimated_price_max"] == "0"
    hotels = [int(places[n]["estimated_price_max"]) for n in ("Hotel One", "Hotel Two")]
    assert hotels == [130, 40]  # the dearest and the cheapest step of the "town" ladder
    aliases = {alias for _, alias, _, _ in built["aliases"]}
    assert {"Şəhərı", "Testtown", "Seheri", "Şəhəri"} <= aliases
    assert builder.build_city(SOURCE, copy.deepcopy(data)) == built  # same data, same output


def test_unusable_objects_are_left_out() -> None:
    data = raw(
        element(40, "Kafe", amenity="cafe"),
        element(41, "Azər Şadlıq Sarayı", amenity="restaurant"),
        element(42, "Гянджаланд", tourism="theme_park"),
        element(43, "Far Hotel", lat=41.0, tourism="hotel"),
        element(44, "Hotel One", tourism="hotel"),
    )

    assert builder.build_city(SOURCE, data)["places"] == builder.build_city(SOURCE, raw())["places"]


def test_city_below_the_minimum_gets_no_places_but_stays_known() -> None:
    data = raw()
    data["elements"] = [e for e in data["elements"] if e["id"] not in (20, 21)]

    built = builder.build_city(SOURCE, data)

    assert built["places"] == [] and "1 restaurant (min 3)" in built["short"]
    assert built["city"]["name"] == "Testtown" and built["aliases"]


def test_city_without_a_town_node_is_skipped() -> None:
    assert builder.build_city(SOURCE, {"fetched_at": "x", "elements": []}) == "no town node in OSM"


def test_price_ladder_follows_stars_then_name_keywords() -> None:
    data = raw(
        element(3, "Old Motel", tourism="hotel"),  # lowest ids: the old order put these first
        element(4, "Plain Otel", tourism="hotel"),
        element(50, "Sheraton Test", tourism="hotel"),
        element(60, "Star Otel", tourism="hotel", stars="4"),
        element(5, "Köşk Kafe", amenity="restaurant"),
    )
    data["elements"] = [e for e in data["elements"] if e["id"] not in (10, 11)]

    built = builder.build_city(SOURCE, data)["places"]

    price = {p["name"]: int(p["estimated_price_max"]) for p in built}
    hotels = [price[n] for n in ("Star Otel", "Sheraton Test", "Plain Otel", "Old Motel")]
    assert hotels == [130, 90, 60, 40]
    assert price["Köşk Kafe"] < min(price[f"Yemək {i}"] for i in range(3))


def test_castles_and_mausoleums_tagged_as_museum_are_mixed_but_museums_stay_indoor() -> None:
    data = raw(
        element(50, "15 əsr Qalası", tourism="museum"),
        element(51, "Nuh Peyqəmbər Türbəsi", tourism="museum"),
        element(52, "Qala Muzeyi", tourism="museum"),
        element(53, "Qala Restoranı", amenity="restaurant"),
    )

    setting = {p["name"]: p["indoor_outdoor"] for p in builder.build_city(SOURCE, data)["places"]}

    assert setting["15 əsr Qalası"] == setting["Nuh Peyqəmbər Türbəsi"] == "mixed"
    assert setting["Qala Muzeyi"] == setting["Qala Restoranı"] == "indoor"
