"""API REST de inventario. Guarda los productos en products.csv."""

import csv
import os
from pathlib import Path
from threading import Lock
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import AfterValidator, BaseModel, Field, StringConstraints, computed_field

PRODUCTS_FILE = Path(__file__).resolve().parent.parent / "products.csv"
COLUMNS = ["id", "name", "quantity", "unit"]
LOW_STOCK_THRESHOLD = 10

# FastAPI puede atender varias peticiones a la vez. El bloqueo evita que
# una sobrescriba los cambios de otra.
file_lock = Lock()

app = FastAPI(title="Inventario de la tienda de Carla")


# --- Modelos ---


def check_decimals(value: float) -> float:
    if round(value, 3) != value:
        raise ValueError("admite como máximo 3 decimales")
    return value


def check_not_zero(value: float) -> float:
    if value == 0:
        raise ValueError("no puede ser 0")
    return value


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Unit = Literal["unidades", "bolsas", "cajas", "botellas", "kg", "litros"]
Number = Annotated[float, Field(allow_inf_nan=False), AfterValidator(check_decimals)]
Quantity = Annotated[Number, Field(ge=0)]
Delta = Annotated[Number, AfterValidator(check_not_zero)]


class NewProduct(BaseModel):
    name: Name
    quantity: Quantity
    unit: Unit


class StockChange(BaseModel):
    delta: Delta


class Product(NewProduct):
    id: int = Field(gt=0)

    @computed_field
    @property
    def low_stock(self) -> bool:
        return self.quantity < LOW_STOCK_THRESHOLD


# --- Lectura y escritura del CSV ---


class StorageError(Exception):
    """products.csv no se puede leer o escribir."""


def format_number(value: float) -> str:
    """Escribe 18.0 como "18" y 7.5 como "7.5"."""
    return f"{value:.3f}".rstrip("0").rstrip(".")


def load_products() -> list[Product]:
    try:
        if not PRODUCTS_FILE.exists():
            save_products([])
        with PRODUCTS_FILE.open(encoding="utf-8", newline="") as file:
            reader = csv.DictReader(file)
            if reader.fieldnames != COLUMNS:
                raise ValueError("cabecera no válida")
            return [Product(**row) for row in reader]
    except (OSError, ValueError, TypeError, csv.Error) as error:
        raise StorageError from error


def save_products(products: list[Product]) -> None:
    # Se escribe en un fichero temporal y luego se reemplaza el original:
    # si algo falla a mitad, products.csv queda intacto.
    temp_file = PRODUCTS_FILE.with_suffix(".tmp")
    try:
        with temp_file.open("w", encoding="utf-8", newline="") as file:
            writer = csv.writer(file, lineterminator="\n")
            writer.writerow(COLUMNS)
            for p in products:
                writer.writerow([p.id, p.name, format_number(p.quantity), p.unit])
        os.replace(temp_file, PRODUCTS_FILE)
    except OSError as error:
        temp_file.unlink(missing_ok=True)
        raise StorageError from error


# --- Errores ---


def describe_error(error: dict) -> str:
    """Traduce un error de validación a un texto en español."""
    if error["type"] == "json_invalid":
        return "El cuerpo de la petición no es un JSON válido"

    context = error.get("ctx", {})
    reasons = {
        "missing": "es obligatorio",
        "string_type": "debe ser un texto",
        "string_too_short": "no puede estar vacío",
        "float_type": "debe ser un número",
        "float_parsing": "debe ser un número",
        "finite_number": "debe ser un número finito",
        "int_parsing": "debe ser un número entero",
        "greater_than_equal": "debe ser mayor o igual que 0",
        "literal_error": "debe ser uno de: unidades, bolsas, cajas, botellas, kg, litros",
        "value_error": str(context.get("error", "no es válido")),
    }
    return f"{error['loc'][-1]}: {reasons.get(error['type'], 'no es válido')}"


@app.exception_handler(RequestValidationError)
def handle_validation_error(request: Request, error: RequestValidationError) -> JSONResponse:
    detail = "; ".join(describe_error(e) for e in error.errors())
    return JSONResponse(status_code=422, content={"detail": detail})


@app.exception_handler(StorageError)
def handle_storage_error(request: Request, error: StorageError) -> JSONResponse:
    detail = "No se puede leer o guardar el fichero products.csv. Revisa que exista y no esté dañado."
    return JSONResponse(status_code=500, content={"detail": detail})


# --- Endpoints ---


@app.get("/inventory")
def list_products() -> list[Product]:
    """Devuelve todos los productos."""
    with file_lock:
        return load_products()


@app.post("/inventory", status_code=201)
def add_product(new: NewProduct) -> Product:
    """Añade un producto nuevo."""
    with file_lock:
        products = load_products()
        for p in products:
            if p.name.casefold() == new.name.casefold():
                raise HTTPException(409, f'Ya existe el producto "{p.name}" con id {p.id}.')

        next_id = max((p.id for p in products), default=0) + 1
        product = Product(id=next_id, name=new.name, quantity=new.quantity, unit=new.unit)
        save_products([*products, product])
        return product


@app.patch("/inventory/{product_id}")
def update_stock(product_id: int, change: StockChange) -> Product:
    """Suma delta al stock: positivo para entradas, negativo para salidas."""
    with file_lock:
        products = load_products()
        product = next((p for p in products if p.id == product_id), None)
        if product is None:
            raise HTTPException(404, f"No existe ningún producto con id {product_id}.")

        new_quantity = round(product.quantity + change.delta, 3)
        if new_quantity < 0:
            raise HTTPException(
                409,
                f"Stock insuficiente de {product.name}: se piden {format_number(-change.delta)} "
                f"y quedan {format_number(product.quantity)} {product.unit}.",
            )

        product.quantity = new_quantity
        save_products(products)
        return product


@app.get("/inventory/alerts")
def low_stock_alerts(
    threshold: Annotated[float, Query(ge=0, allow_inf_nan=False)] = LOW_STOCK_THRESHOLD,
) -> list[Product]:
    """Devuelve los productos con una cantidad menor que el umbral."""
    with file_lock:
        return [p for p in load_products() if p.quantity < threshold]
