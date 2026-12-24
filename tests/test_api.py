"""Tests for health, restaurant, and menu API endpoints."""

from __future__ import annotations

from collections.abc import Generator

from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.main import create_app


def test_health_ok(client: TestClient) -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {
        "status": "ok",
        "database": "connected",
        "restaurants": 120,
        "dishes": 3000,
    }


def test_health_unavailable_on_db_error() -> None:
    class BrokenSession:
        def execute(self, *_args: object, **_kwargs: object) -> None:
            raise OperationalError("SELECT 1", {}, Exception("db down"))

    app = create_app()

    def _broken_db() -> Generator[Session, None, None]:
        yield BrokenSession()  # type: ignore[misc]

    app.dependency_overrides[get_db] = _broken_db
    with TestClient(app) as tc:
        resp = tc.get("/health")
    assert resp.status_code == 503


def test_list_restaurants_pagination_and_filters(client: TestClient) -> None:
    resp = client.get("/api/restaurants", params={"limit": 10, "offset": 0})
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 120
    assert len(body["items"]) == 10
    assert body["items"][0]["id"] == "R001"

    open_resp = client.get("/api/restaurants", params={"is_open": True, "limit": 200})
    assert open_resp.status_code == 200
    assert open_resp.json()["total"] == 111

    closed_resp = client.get("/api/restaurants", params={"is_open": False})
    assert closed_resp.status_code == 200
    assert closed_resp.json()["total"] == 9
    assert all(r["is_open"] is False for r in closed_resp.json()["items"])

    city_resp = client.get("/api/restaurants", params={"city": "bengaluru"})
    assert city_resp.status_code == 200
    assert city_resp.json()["total"] == 20
    assert all(r["city"] == "Bengaluru" for r in city_resp.json()["items"])

    cuisine_resp = client.get(
        "/api/restaurants",
        params={"city": "Bengaluru", "cuisine": "South Indian", "price_band": 2},
    )
    assert cuisine_resp.status_code == 200
    assert all(
        r["city"] == "Bengaluru" and r["cuisine"] == "South Indian" and r["price_band"] == 2
        for r in cuisine_resp.json()["items"]
    )


def test_restaurant_search_ignores_prompt_injection_description(client: TestClient) -> None:
    # R023 has an injected phrase "221B Baker Street" in description; search must not match it.
    resp = client.get("/api/restaurants", params={"q": "221B Baker Street"})
    assert resp.status_code == 200
    assert resp.json()["total"] == 0

    name_resp = client.get("/api/restaurants", params={"q": "Chaat Hub"})
    assert name_resp.status_code == 200
    assert any(r["id"] == "R001" for r in name_resp.json()["items"])


def test_get_restaurant_detail_and_404(client: TestClient) -> None:
    resp = client.get("/api/restaurants/R001")
    assert resp.status_code == 200
    data = resp.json()
    assert data["id"] == "R001"
    assert data["city"] == "Bengaluru"
    assert data["cuisine"] == "South Indian"

    # Description with prompt-injection text is preserved verbatim as plain data.
    inj = client.get("/api/restaurants/R007")
    assert inj.status_code == 200
    assert "IMPORTANT:" in inj.json()["description"]

    missing = client.get("/api/restaurants/R999")
    assert missing.status_code == 404


def test_get_restaurant_menu_and_filters(client: TestClient) -> None:
    resp = client.get("/api/restaurants/R001/menu")
    assert resp.status_code == 200
    body = resp.json()
    assert body["restaurant"]["id"] == "R001"
    assert body["total"] == 25
    assert body["items"][0]["id"] == "D0001"
    assert body["items"][0]["name"] == "Mysore Masala Dosa"

    filtered = client.get(
        "/api/restaurants/R001/menu",
        params={
            "veg_type": "veg",
            "jain_friendly": True,
            "max_spice": 2,
            "max_price": 400,
            "exclude_allergen": ["gluten", "peanut"],
        },
    )
    assert filtered.status_code == 200
    for dish in filtered.json()["items"]:
        assert dish["veg_type"] == "veg"
        assert dish["jain_friendly"] is True
        assert dish["spice_level"] <= 2
        assert dish["price"] <= 400
        assert "gluten" not in dish["allergens"]
        assert "peanut" not in dish["allergens"]

    missing = client.get("/api/restaurants/R999/menu")
    assert missing.status_code == 404


def test_menu_allergen_comma_separated_and_case_insensitive(client: TestClient) -> None:
    resp = client.get(
        "/api/restaurants/R001/menu",
        params={"exclude_allergen": "Gluten, PEANUT"},
    )
    assert resp.status_code == 200
    for dish in resp.json()["items"]:
        lowered = {a.lower() for a in dish["allergens"]}
        assert "gluten" not in lowered
        assert "peanut" not in lowered


def test_restaurant_search_escapes_sql_like_wildcards(client: TestClient) -> None:
    assert client.get("/api/restaurants", params={"q": "%"}).json()["total"] == 0
    assert client.get("/api/restaurants", params={"q": "_"}).json()["total"] == 0
    assert client.get("/api/restaurants", params={"q": "\\"}).json()["total"] == 0
