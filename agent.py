"""Agente de inventario: conversa con Carla y usa la API como herramientas."""

import csv
import json
import os
from datetime import datetime
from pathlib import Path

import httpx
import openai
from dotenv import load_dotenv

GROQ_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_MODEL = "openai/gpt-oss-120b"
DEFAULT_API_URL = "http://127.0.0.1:8000"
LOG_FILE = Path(__file__).resolve().parent / "conversation_log.csv"
LOG_COLUMNS = ["actor", "message", "tool_call", "timestamp"]
MAX_ITERATIONS = 5  # peticiones al modelo por cada mensaje de Carla

SYSTEM_PROMPT = """\
Eres el asistente de inventario de Carla, dueña de una tienda de suministros para cafeterías.
Responde en español, de forma breve y directa, en texto sin formato.

Reglas:
- Los productos y cantidades salen siempre de las herramientas. No inventes nada.
- Antes de registrar un cambio, rechazar una venta o decir cuánto stock hay, consulta siempre \
list_products en ese mismo mensaje, aunque los datos ya estén en el historial.
- Di que un cambio está hecho solo si la herramienta lo confirmó.
- Producto que no existe: pregunta si quiere crearlo y no lo crees hasta que confirme. \
Pide la cantidad o la unidad si faltan.
- Nombre que encaja con varios productos: menciónalos todos y pregunta cuál. No adivines.
- Unidad distinta a la guardada: pregunta antes de registrar nada. No conviertas unidades \
ni ofrezcas cambiar la unidad del producto: no es posible.
- Mensaje sin unidad: usa la guardada y menciónala al confirmar.
- Stock insuficiente: explica que la venta no se registró y cuánto queda.
- Si tras un cambio low_stock es true, avisa en esa misma respuesta de que queda poco y cuánto.
"""

# --- Herramientas ---

# Descripción de cada endpoint para el modelo. El modelo lee estos textos
# para decidir qué herramienta usar y con qué datos.
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "list_products",
            "description": (
                "Devuelve todos los productos con id, nombre, cantidad, unidad y si tienen "
                "stock bajo. Úsala para consultar el stock o para averiguar el id de un producto."
            ),
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_product",
            "description": (
                "Crea un producto que no existe en el inventario. Úsala solo después de que "
                "Carla confirme que quiere crearlo."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Nombre del producto."},
                    "quantity": {
                        "type": "number",
                        "minimum": 0,
                        "description": "Cantidad inicial, con un máximo de 3 decimales.",
                    },
                    "unit": {
                        "type": "string",
                        "enum": ["unidades", "bolsas", "cajas", "botellas", "kg", "litros"],
                        "description": "Unidad en la que se cuenta el producto.",
                    },
                },
                "required": ["name", "quantity", "unit"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_stock",
            "description": (
                "Registra una entrega o una venta de un producto existente. "
                "Obtén antes el id con list_products."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "product_id": {
                        "type": "integer",
                        "description": "Id del producto, obtenido de list_products.",
                    },
                    "delta": {
                        "type": "number",
                        "description": (
                            "Cambio de stock, distinto de 0: positivo si llega mercancía (30), "
                            "negativo si se vende o sale (-12)."
                        ),
                    },
                },
                "required": ["product_id", "delta"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_low_stock_alerts",
            "description": (
                "Devuelve los productos por agotarse: los que tienen una cantidad menor que 10."
            ),
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
]


def parse_arguments(name: str, arguments: str) -> dict:
    """Convierte los argumentos del modelo en un diccionario.

    Lanza ValueError si no sirven para llamar a la API. Los valores (unidades,
    cantidades...) los valida la propia API.
    """
    tool = next((t["function"] for t in TOOLS if t["function"]["name"] == name), None)
    if tool is None:
        raise ValueError(f"No existe la herramienta {name}.")

    try:
        args = json.loads(arguments or "{}")
        json.dumps(args, allow_nan=False)  # NaN e infinito no son JSON válido
    except ValueError:
        raise ValueError("Los argumentos no son un JSON válido.") from None
    if not isinstance(args, dict):
        raise ValueError("Los argumentos deben ser un objeto JSON.")

    missing = [p for p in tool["parameters"]["required"] if p not in args]
    if missing:
        raise ValueError(f"Faltan argumentos: {', '.join(missing)}.")

    # product_id forma parte de la URL, así que solo se admite un entero.
    # type() en lugar de isinstance(), porque True también cuenta como int.
    if "product_id" in args and type(args["product_id"]) is not int:
        raise ValueError("product_id debe ser un número entero.")
    return args


def call_tool(api: httpx.Client, name: str, arguments: str) -> dict | list:
    """Ejecuta una herramienta y devuelve los datos de la API o {"error": "..."}.

    Los fallos de conexión no se capturan aquí: los trata el bucle.
    """
    try:
        args = parse_arguments(name, arguments)
    except ValueError as error:
        return {"error": str(error)}

    if name == "list_products":
        response = api.get("/inventory")
    elif name == "add_product":
        product = {key: args[key] for key in ("name", "quantity", "unit")}
        response = api.post("/inventory", json=product)
    elif name == "update_stock":
        response = api.patch(f"/inventory/{args['product_id']}", json={"delta": args["delta"]})
    else:
        response = api.get("/inventory/alerts")

    try:
        data = response.json()
        return {"error": data["detail"]} if response.is_error else data
    except (ValueError, KeyError, TypeError):
        return {"error": f"Respuesta no válida de la API (código {response.status_code})."}


# --- Avisos ---

# Los escribe el programa, no el modelo: funcionan aunque Groq falle y no
# gastan peticiones.


def describe_wait(retry_after: str | None) -> str:
    """Convierte la cabecera retry-after (segundos) en una frase."""
    try:
        seconds = round(float(retry_after))
    except (TypeError, ValueError, OverflowError):
        return "Espera un poco y vuelve a intentarlo."
    wait = f"{seconds} segundos" if seconds < 120 else f"{round(seconds / 60)} minutos"
    return f"Vuelve a intentarlo dentro de {wait}."


def groq_notice(error: openai.OpenAIError) -> str:
    if isinstance(error, openai.RateLimitError):
        wait = describe_wait(error.response.headers.get("retry-after"))
        return f"He alcanzado el límite de uso de Groq. {wait}"
    if isinstance(error, openai.AuthenticationError):
        return "Groq no acepta la clave. Revisa GROQ_API_KEY en el archivo .env."
    if isinstance(error, openai.APIConnectionError):
        return "No puedo conectar con Groq. Revisa la conexión a Internet y vuelve a intentarlo."
    if isinstance(error, openai.APIStatusError):
        return f"Groq ha devuelto un error (código {error.status_code}). Vuelve a intentarlo."
    return "Groq ha devuelto una respuesta que no entiendo. Vuelve a intentarlo."


def api_notice(error: httpx.RequestError, tool_name: str) -> str:
    if isinstance(error, (httpx.ConnectError, httpx.ConnectTimeout, httpx.UnsupportedProtocol)):
        return (
            "No puedo conectar con la API de inventario. Arráncala en otro terminal con: "
            "uv run uvicorn api.app:app --reload"
        )
    if tool_name in ("add_product", "update_stock"):
        return (
            "La API no ha respondido. No sé si el cambio se guardó: "
            "consulta el stock antes de repetirlo."
        )
    return "La API no ha respondido. Vuelve a intentarlo."


def describe_change(name: str, arguments: str, result: dict | list) -> str | None:
    """Resume un cambio confirmado por la API. Devuelve None si no hubo cambio."""
    if name not in ("add_product", "update_stock") or "error" in result:
        return None
    quantity = f"{result['quantity']:.12g} {result['unit']}"
    if name == "add_product":
        return f"{result['name']}: creado con {quantity}"
    return f"{result['name']}: {json.loads(arguments)['delta']:+.12g}, quedan {quantity}"


# --- Registro ---


def log_event(actor: str, message: str, tool_call: str = "") -> None:
    """Añade una fila a conversation_log.csv. Nunca modifica las anteriores."""
    timestamp = datetime.now().astimezone().isoformat(timespec="seconds")
    try:
        # El modo "a" solo permite escribir al final del fichero.
        with LOG_FILE.open("a", encoding="utf-8", newline="") as file:
            writer = csv.writer(file, lineterminator="\n")
            if file.tell() == 0:  # fichero nuevo o vacío
                writer.writerow(LOG_COLUMNS)
            writer.writerow([actor, message, tool_call, timestamp])
    except OSError:
        print("Aviso: no se puede escribir en conversation_log.csv.")


# --- Bucle del agente ---


def create_llm(api_key: str) -> openai.OpenAI:
    # Sin reintentos automáticos: gastarían cuota de Groq sin que Carla lo sepa.
    return openai.OpenAI(api_key=api_key, base_url=GROQ_BASE_URL, max_retries=0, timeout=30)


def remove_duplicate(text: str) -> str:
    """Groq a veces repite la respuesta entera. Si es la misma frase dos veces, deja una."""
    half = text[: len(text) // 2]
    # Con una sola palabra no se toca: "88" es una cantidad, no un 8 repetido.
    if text == half * 2 and len(half.split()) > 1:
        return half
    return text


def run_turn(
    llm: openai.OpenAI, api: httpx.Client, model: str, messages: list[dict], user_text: str
) -> str:
    """Procesa un mensaje de Carla y devuelve la respuesta.

    messages es el historial de la sesión: se amplía en cada paso.
    """
    changes = []  # cambios confirmados por la API durante este mensaje

    def stop(notice: str) -> str:
        """Termina el turno con un aviso y con los cambios ya guardados."""
        if changes:
            saved = "\n".join(f"- {change}" for change in changes)
            notice += f"\nEstos cambios sí se guardaron, no los repitas:\n{saved}"
        messages.append({"role": "assistant", "content": notice})
        log_event("agent", notice)
        return notice

    # OBSERVAR: el mensaje de Carla entra en el historial.
    messages.append({"role": "user", "content": user_text})
    log_event("user", user_text)

    # REPETIR: cada vuelta es una petición al modelo, hasta la respuesta final o el límite.
    for iteration in range(1, MAX_ITERATIONS + 1):
        # PENSAR: el modelo recibe el historial y decide si responde o usa herramientas.
        try:
            response = llm.chat.completions.create(
                model=model, messages=messages, tools=TOOLS, temperature=0
            )
        except openai.OpenAIError as error:
            return stop(groq_notice(error))
        reply = response.choices[0].message

        # Sin herramientas pendientes: es la respuesta final.
        if not reply.tool_calls:
            if not reply.content:
                return stop("No he podido preparar una respuesta. ¿Me lo puedes repetir?")
            answer = remove_duplicate(reply.content)
            messages.append({"role": "assistant", "content": answer})
            log_event("agent", answer)
            return answer

        messages.append(
            {
                "role": "assistant",
                "content": reply.content,
                "tool_calls": [
                    {
                        "id": call.id,
                        "type": "function",
                        "function": {
                            "name": call.function.name,
                            "arguments": call.function.arguments,
                        },
                    }
                    for call in reply.tool_calls
                ],
            }
        )

        notice = None
        if iteration == MAX_ITERATIONS:
            notice = (
                f"He llegado al límite de {MAX_ITERATIONS} pasos por mensaje y lo demás ha "
                "quedado pendiente. Pídemelo en mensajes más cortos."
            )

        for call in reply.tool_calls:
            name, arguments = call.function.name, call.function.arguments
            log_event("agent", arguments, name)
            if notice:
                result = {"error": "No ejecutada: el turno se ha interrumpido."}
            else:
                # ACTUAR: se llama al endpoint de la herramienta elegida.
                try:
                    result = call_tool(api, name, arguments)
                except httpx.RequestError as error:
                    notice = api_notice(error, name)
                    result = {"error": notice}
                change = describe_change(name, arguments, result)
                if change:
                    changes.append(change)

            # ACTUALIZAR: el resultado entra en el historial y el modelo lo verá
            # en la siguiente vuelta. Toda herramienta pedida necesita un resultado.
            content = json.dumps(result, ensure_ascii=False)
            messages.append({"role": "tool", "tool_call_id": call.id, "content": content})
            log_event("tool", content, name)

        if notice:
            return stop(notice)


# --- Terminal ---


def main() -> int:
    load_dotenv()
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key:
        print("Falta GROQ_API_KEY. Copia .env.example como .env y escribe tu clave de Groq.")
        return 1
    model = os.getenv("GROQ_MODEL") or DEFAULT_MODEL
    api_url = os.getenv("INVENTORY_API_URL") or DEFAULT_API_URL

    llm = create_llm(api_key)
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    print('Hola, Carla. ¿Qué necesitas? Escribe "salir" para terminar.')

    with httpx.Client(base_url=api_url, timeout=10) as api:
        try:
            while True:
                text = input("\nCarla: ").strip()
                if not text:
                    continue
                if text.lower() == "salir":
                    break
                print(f"\nAgente: {run_turn(llm, api, model, messages, text)}")
        except (KeyboardInterrupt, EOFError):
            print()
    print("Hasta luego.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
