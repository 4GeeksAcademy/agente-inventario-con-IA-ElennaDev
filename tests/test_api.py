"""Pruebas de la API. Usan un CSV temporal, nunca products.csv."""

import pytest
from fastapi.testclient import TestClient

from api import app as api

CATALOG = """id,name,quantity,unit
1,Leche de avena,18,unidades
2,Azúcar moreno,9,kg
3,Filtros de papel,10,cajas
"""


@pytest.fixture
def csv_file(tmp_path, monkeypatch):
    file = tmp_path / "products.csv"
    file.write_text(CATALOG, encoding="utf-8")
    monkeypatch.setattr(api, "PRODUCTS_FILE", file)
    return file


@pytest.fixture
def client(csv_file):
    return TestClient(api.app)


def stock(client, product_id):
    products = client.get("/inventory").json()
    return next(p["quantity"] for p in products if p["id"] == product_id)


def assert_error(response, status, *texts):
    assert response.status_code == status
    detail = response.json()["detail"]
    assert isinstance(detail, str)
    for text in texts:
        assert text in detail


# --- GET /inventory ---


def test_list_products(client):
    response = client.get("/inventory")
    assert response.status_code == 200
    assert len(response.json()) == 3
    assert response.json()[0] == {
        "id": 1,
        "name": "Leche de avena",
        "quantity": 18,
        "unit": "unidades",
        "low_stock": False,
    }


def test_low_stock_is_strictly_below_ten(client):
    products = client.get("/inventory").json()
    assert [p["low_stock"] for p in products] == [False, True, False]


def test_missing_file_is_created_with_header(client, csv_file):
    csv_file.unlink()
    response = client.get("/inventory")
    assert response.status_code == 200
    assert response.json() == []
    assert csv_file.read_text(encoding="utf-8").splitlines() == ["id,name,quantity,unit"]


@pytest.mark.parametrize(
    "content",
    [
        "",
        "otra,cabecera\n1,2\n",
        "id,name,quantity,unit\n1,Leche,muchas,unidades\n",
        "id,name,quantity,unit\n1,Leche\n",
        "id,name,quantity,unit\n1,Leche,5,unidades,sobra\n",
    ],
)
def test_damaged_file_returns_500_and_is_not_modified(client, csv_file, content):
    csv_file.write_text(content, encoding="utf-8")
    new_product = {"name": "Té", "quantity": 1, "unit": "cajas"}
    assert_error(client.get("/inventory"), 500, "products.csv")
    assert_error(client.post("/inventory", json=new_product), 500, "products.csv")
    assert csv_file.read_text(encoding="utf-8") == content


def test_failed_write_returns_500_and_keeps_data(client, csv_file, monkeypatch):
    def fail(*args):
        raise OSError("disco lleno")

    monkeypatch.setattr(api.os, "replace", fail)
    response = client.patch("/inventory/1", json={"delta": 5})
    assert_error(response, 500, "products.csv")
    assert "disco lleno" not in response.json()["detail"]
    assert csv_file.read_text(encoding="utf-8") == CATALOG


# --- POST /inventory ---


def test_create_product(client):
    response = client.post(
        "/inventory", json={"name": "  Sirope, de vainilla ", "quantity": 4.5, "unit": "botellas"}
    )
    assert response.status_code == 201
    assert response.json() == {
        "id": 4,
        "name": "Sirope, de vainilla",
        "quantity": 4.5,
        "unit": "botellas",
        "low_stock": True,
    }
    assert client.get("/inventory").json()[-1] == response.json()


def test_first_product_gets_id_one(client, csv_file):
    csv_file.unlink()
    response = client.post("/inventory", json={"name": "Té", "quantity": 0, "unit": "cajas"})
    assert response.status_code == 201
    assert response.json()["id"] == 1


def test_duplicate_name_is_rejected(client):
    response = client.post(
        "/inventory", json={"name": " LECHE DE AVENA ", "quantity": 5, "unit": "unidades"}
    )
    assert_error(response, 409, "Leche de avena", "id 1")
    assert len(client.get("/inventory").json()) == 3


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"name": "   "}, "name"),
        ({"quantity": -1}, "quantity"),
        ({"quantity": 1.2345}, "quantity"),
        ({"quantity": "muchas"}, "quantity"),
        ({"unit": "sacos"}, "unit"),
        ({"unit": None}, "unit"),
    ],
)
def test_invalid_product_is_rejected(client, change, field):
    body = {"name": "Té verde", "quantity": 5, "unit": "cajas"} | change
    assert_error(client.post("/inventory", json=body), 422, field)
    assert len(client.get("/inventory").json()) == 3


def test_validation_errors_are_in_spanish(client):
    assert_error(client.post("/inventory", json={}), 422, "name", "quantity", "unit", "obligatorio")
    assert_error(
        client.post("/inventory", json={"name": "Té", "quantity": 1, "unit": "sacos"}),
        422,
        "botellas",
    )
    headers = {"Content-Type": "application/json"}
    assert_error(client.post("/inventory", content="{mal", headers=headers), 422, "JSON")
    assert_error(
        client.patch("/inventory/1", content='{"delta": NaN}', headers=headers), 422, "delta"
    )


# --- PATCH /inventory/{product_id} ---


@pytest.mark.parametrize(("delta", "expected"), [(30, 48), (-12, 6), (-18, 0), (0.125, 18.125)])
def test_update_stock(client, delta, expected):
    response = client.patch("/inventory/1", json={"delta": delta})
    assert response.status_code == 200
    assert response.json()["quantity"] == expected
    assert response.json()["low_stock"] == (expected < 10)
    assert stock(client, 1) == expected


def test_decimal_updates_leave_no_residue(client):
    client.patch("/inventory/2", json={"delta": -8.9})
    client.patch("/inventory/2", json={"delta": 0.2})
    assert stock(client, 2) == 0.3


def test_insufficient_stock_is_rejected(client):
    response = client.patch("/inventory/1", json={"delta": -20})
    assert_error(response, 409, "20", "18 unidades")
    assert stock(client, 1) == 18


def test_unknown_product(client):
    assert_error(client.patch("/inventory/99", json={"delta": 1}), 404, "99")


@pytest.mark.parametrize("body", [{"delta": 0}, {"delta": 0.0001}, {"delta": "x"}, {}])
def test_invalid_delta_is_rejected(client, body):
    assert_error(client.patch("/inventory/1", json=body), 422, "delta")
    assert stock(client, 1) == 18


def test_product_id_must_be_an_integer(client):
    assert_error(client.patch("/inventory/abc", json={"delta": 1}), 422, "product_id")


# --- GET /inventory/alerts ---


def test_alerts_use_ten_by_default(client):
    response = client.get("/inventory/alerts")
    assert response.status_code == 200
    assert [p["name"] for p in response.json()] == ["Azúcar moreno"]


def test_alerts_with_custom_threshold(client):
    products = client.get("/inventory/alerts", params={"threshold": 11}).json()
    assert [p["quantity"] for p in products] == [9, 10]
    # low_stock usa siempre 10, aunque cambie el umbral de la consulta.
    assert [p["low_stock"] for p in products] == [True, False]
    assert client.get("/inventory/alerts", params={"threshold": 0}).json() == []


@pytest.mark.parametrize("threshold", ["-1", "abc"])
def test_invalid_threshold_is_rejected(client, threshold):
    response = client.get("/inventory/alerts", params={"threshold": threshold})
    assert_error(response, 422, "threshold")


# --- Persistencia ---


def test_data_survives_a_new_client(client):
    client.post("/inventory", json={"name": "Té verde", "quantity": 5, "unit": "cajas"})
    client.patch("/inventory/1", json={"delta": -3})
    before = client.get("/inventory").json()
    assert TestClient(api.app).get("/inventory").json() == before
    assert stock(client, 1) == 15
