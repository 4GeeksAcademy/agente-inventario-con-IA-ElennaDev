"""Pruebas del agente. No usan Groq ni necesitan clave.

El modelo se simula con un servidor local que devuelve respuestas preparadas.
"""

import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import httpx
import pytest
from fastapi.testclient import TestClient

import agent
from api import app as api_module

CATALOG = """id,name,quantity,unit
1,Leche de avena,18,unidades
2,Azúcar moreno,7.5,kg
"""


@pytest.fixture
def requests_made():
    """Peticiones que el agente ha enviado a la API: (método, ruta, cuerpo)."""
    return []


@pytest.fixture
def api(tmp_path, monkeypatch, requests_made):
    """Cliente httpx conectado a la API real, con CSV temporal y sin servidor."""
    file = tmp_path / "products.csv"
    file.write_text(CATALOG, encoding="utf-8")
    monkeypatch.setattr(api_module, "PRODUCTS_FILE", file)
    server = TestClient(api_module.app)

    def forward(request):
        body = json.loads(request.content) if request.content else None
        requests_made.append((request.method, request.url.path, body))
        reply = server.request(request.method, request.url.path, json=body)
        return httpx.Response(reply.status_code, content=reply.content)

    with httpx.Client(base_url="http://api", transport=httpx.MockTransport(forward)) as client:
        yield client


# --- Definición de las herramientas ---


def test_tool_definitions():
    tools = {t["function"]["name"]: t["function"] for t in agent.TOOLS}
    assert set(tools) == {"list_products", "add_product", "update_stock", "get_low_stock_alerts"}
    assert all(t["type"] == "function" for t in agent.TOOLS)

    expected_types = {
        "list_products": {},
        "add_product": {"name": "string", "quantity": "number", "unit": "string"},
        "update_stock": {"product_id": "integer", "delta": "number"},
        "get_low_stock_alerts": {},
    }
    for name, types in expected_types.items():
        parameters = tools[name]["parameters"]
        assert tools[name]["description"]
        assert parameters["type"] == "object"
        assert {k: v["type"] for k, v in parameters["properties"].items()} == types
        assert all(v["description"] for v in parameters["properties"].values())
        assert set(parameters["required"]) == set(types)


def test_tool_units_match_the_api():
    tool = next(t["function"] for t in agent.TOOLS if t["function"]["name"] == "add_product")
    assert tool["parameters"]["properties"]["unit"]["enum"] == list(api_module.Unit.__args__)


# --- Cada herramienta llama a su endpoint ---


def test_list_products(api, requests_made):
    result = agent.call_tool(api, "list_products", "{}")
    assert requests_made == [("GET", "/inventory", None)]
    assert [p["name"] for p in result] == ["Leche de avena", "Azúcar moreno"]


def test_add_product(api, requests_made):
    product = {"name": "Té verde", "quantity": 5, "unit": "cajas"}
    result = agent.call_tool(api, "add_product", json.dumps(product))
    assert requests_made == [("POST", "/inventory", product)]
    assert result["id"] == 3


def test_update_stock(api, requests_made):
    result = agent.call_tool(api, "update_stock", '{"product_id": 1, "delta": -12}')
    assert requests_made == [("PATCH", "/inventory/1", {"delta": -12})]
    assert result["quantity"] == 6
    assert result["low_stock"] is True


def test_get_low_stock_alerts(api, requests_made):
    result = agent.call_tool(api, "get_low_stock_alerts", "")
    assert requests_made == [("GET", "/inventory/alerts", None)]
    assert [p["name"] for p in result] == ["Azúcar moreno"]


@pytest.mark.parametrize(
    ("name", "arguments", "text"),
    [
        ("update_stock", '{"product_id": 1, "delta": -20}', "quedan 18 unidades"),
        ("update_stock", '{"product_id": 99, "delta": 1}', "99"),
        ("add_product", '{"name": "Té", "quantity": 1, "unit": "sacos"}', "unit"),
    ],
)
def test_api_errors_are_returned_as_result(api, name, arguments, text):
    result = agent.call_tool(api, name, arguments)
    assert text in result["error"]


@pytest.mark.parametrize("content", ["<html>", '{"message": "otro formato"}', "[]"])
def test_unexpected_reply_is_returned_as_error(content):
    transport = httpx.MockTransport(lambda request: httpx.Response(502, text=content))
    with httpx.Client(base_url="http://api", transport=transport) as client:
        assert "502" in agent.call_tool(client, "list_products", "{}")["error"]


# --- Llamadas no válidas ---


@pytest.mark.parametrize(
    ("name", "arguments", "text"),
    [
        ("delete_product", "{}", "delete_product"),
        ("update_stock", "{mal", "JSON"),
        ("update_stock", "[1, 2]", "JSON"),
        ("update_stock", '{"product_id": 1, "delta": NaN}', "JSON"),
        ("update_stock", '{"product_id": 1}', "delta"),
        ("add_product", '{"name": "Té"}', "quantity, unit"),
        ("update_stock", '{"product_id": "1/../2", "delta": 1}', "product_id"),
        ("update_stock", '{"product_id": 1.5, "delta": 1}', "product_id"),
        ("update_stock", '{"product_id": true, "delta": 1}', "product_id"),
    ],
)
def test_invalid_calls_return_an_error_without_calling_the_api(
    api, requests_made, name, arguments, text
):
    result = agent.call_tool(api, name, arguments)
    assert text in result["error"]
    assert requests_made == []


# --- Modelo simulado ---


class FakeGroq:
    """Guarda las peticiones recibidas y contesta con las respuestas preparadas."""

    def __init__(self):
        self.requests = []
        self.replies = []

    def says(self, text):
        self.replies.append((200, {}, {"role": "assistant", "content": text}))

    def calls(self, *tools):
        """Cada herramienta es (nombre, argumentos)."""
        tool_calls = [
            {
                "id": f"call_{len(self.replies)}_{i}",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments)},
            }
            for i, (name, arguments) in enumerate(tools)
        ]
        message = {"role": "assistant", "content": None, "tool_calls": tool_calls}
        self.replies.append((200, {}, message | {"reasoning": "texto interno"}))

    def fails(self, status, headers=None):
        self.replies.append((status, headers or {}, None))

    def answer(self, request):
        self.requests.append(request)
        status, headers, message = self.replies.pop(0)
        if message is None:
            return status, headers, {"error": {"message": "fallo simulado"}}
        choice = {"index": 0, "finish_reason": "stop", "message": message}
        body = {"id": "x", "object": "chat.completion", "created": 0, "model": "m"}
        return status, headers, body | {"choices": [choice]}


@pytest.fixture
def groq(monkeypatch):
    fake = FakeGroq()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            status, headers, body = fake.answer(request)
            content = json.dumps(body).encode()
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    monkeypatch.setattr(agent, "GROQ_BASE_URL", f"http://127.0.0.1:{server.server_port}")
    yield fake
    server.shutdown()
    server.server_close()


class Session:
    """Una conversación: conserva el historial entre mensajes."""

    def __init__(self, api):
        self.api = api
        self.llm = agent.create_llm("clave-falsa")
        self.messages = [{"role": "system", "content": agent.SYSTEM_PROMPT}]

    def send(self, text):
        return agent.run_turn(self.llm, self.api, "modelo", self.messages, text)


@pytest.fixture
def session(groq, api):
    return Session(api)


def assert_valid_history(messages):
    """Cada herramienta pedida debe tener su resultado justo después."""
    pending = []
    for message in messages:
        if message["role"] == "tool":
            assert message["tool_call_id"] == pending.pop(0)
        else:
            assert pending == []
            pending = [call["id"] for call in message.get("tool_calls", [])]
    assert pending == []


def assert_session_continues(session, groq):
    """El siguiente mensaje funciona y envía un historial válido."""
    groq.replies.clear()
    groq.says("Aquí sigo.")
    assert session.send("¿Sigues ahí?") == "Aquí sigo."
    assert_valid_history(groq.requests[-1]["messages"])


def current_stock(session):
    return agent.call_tool(session.api, "list_products", "{}")[0]["quantity"]


SELL_12 = ("update_stock", {"product_id": 1, "delta": -12})


# --- Bucle ---


def test_direct_reply_ends_the_loop(session, groq):
    groq.says("Hola, Carla.")
    assert session.send("Hola") == "Hola, Carla."

    assert len(groq.requests) == 1
    request = groq.requests[0]
    assert request["model"] == "modelo"
    assert request["tools"] == agent.TOOLS
    assert [m["role"] for m in request["messages"]] == ["system", "user"]
    assert session.messages[-1] == {"role": "assistant", "content": "Hola, Carla."}


def test_tool_results_reach_the_model_before_the_next_request(session, groq):
    groq.calls(("list_products", {}))
    groq.calls(SELL_12)
    groq.says("Hecho: quedan 6.")
    assert session.send("Vendimos 12 de leche de avena") == "Hecho: quedan 6."

    second, third = groq.requests[1]["messages"], groq.requests[2]["messages"]
    assert [m["role"] for m in second] == ["system", "user", "assistant", "tool"]
    assert "Leche de avena" in second[-1]["content"]
    assert [m["role"] for m in third[4:]] == ["assistant", "tool"]
    assert json.loads(third[-1]["content"])["quantity"] == 6
    assert_valid_history(third)
    assert "reasoning" not in third[2]
    assert current_stock(session) == 6


def test_several_tools_in_one_reply(session, groq):
    groq.calls(SELL_12, ("update_stock", {"product_id": 2, "delta": 5}))
    groq.says("Hecho.")
    session.send("Dos cambios")
    assert_valid_history(groq.requests[1]["messages"])
    assert [m["role"] for m in groq.requests[1]["messages"][-2:]] == ["tool", "tool"]


def test_invalid_tool_does_not_stop_the_session(session, groq):
    groq.calls(("delete_product", {"product_id": 1}))
    groq.says("No puedo eliminar productos.")
    assert session.send("Borra la leche") == "No puedo eliminar productos."
    assert "delete_product" in groq.requests[1]["messages"][-1]["content"]
    assert_session_continues(session, groq)


def test_api_error_is_passed_to_the_model(session, groq):
    groq.calls(("update_stock", {"product_id": 1, "delta": -20}))
    groq.says("Solo quedan 18.")
    assert session.send("Vendimos 20") == "Solo quedan 18."
    assert "quedan 18 unidades" in groq.requests[1]["messages"][-1]["content"]


def test_history_is_kept_between_messages(session, groq):
    groq.says("Uno.")
    groq.says("Dos.")
    session.send("Primero")
    session.send("Segundo")
    contents = [m["content"] for m in groq.requests[1]["messages"][1:]]
    assert contents == ["Primero", "Uno.", "Segundo"]


def test_empty_reply_gets_a_notice(session, groq):
    groq.says("")
    assert "repetir" in session.send("Hola")
    assert_session_continues(session, groq)


# --- Límite de iteraciones ---


def test_loop_stops_after_five_requests(session, groq):
    for _ in range(10):
        groq.calls(("update_stock", {"product_id": 1, "delta": -1}))
    answer = session.send("No pares")

    assert len(groq.requests) == 5
    # La quinta petición de herramienta no se ejecuta: 18 - 4 = 14.
    assert current_stock(session) == 14
    assert "límite" in answer
    assert answer.count("Leche de avena") == 4
    assert_session_continues(session, groq)


# --- Errores de Groq ---


@pytest.mark.parametrize(
    ("status", "headers", "text"),
    [
        (429, {"retry-after": "7"}, "7 segundos"),
        (429, {"retry-after": "1800"}, "30 minutos"),
        (429, {}, "límite"),
        (401, {}, "GROQ_API_KEY"),
        (500, {}, "500"),
    ],
)
def test_groq_errors_are_not_retried(session, groq, status, headers, text):
    for _ in range(3):
        groq.fails(status, headers)
    answer = session.send("Hola")
    assert text in answer
    assert "clave-falsa" not in answer
    assert len(groq.requests) == 1
    assert_session_continues(session, groq)


def test_groq_unreachable(session, groq, monkeypatch):
    working_llm = session.llm
    monkeypatch.setattr(agent, "GROQ_BASE_URL", "http://127.0.0.1:1")
    session.llm = agent.create_llm("clave-falsa")
    assert "conectar con Groq" in session.send("Hola")
    session.llm = working_llm
    assert_session_continues(session, groq)


def test_groq_error_after_a_change_reports_the_change(session, groq):
    groq.calls(SELL_12)
    groq.fails(429)
    answer = session.send("Vendimos 12 de leche de avena")
    assert "Leche de avena: -12, quedan 6 unidades" in answer
    assert current_stock(session) == 6
    assert_session_continues(session, groq)


def test_groq_error_after_creating_reports_the_product(session, groq):
    groq.calls(("add_product", {"name": "Té verde", "quantity": 5, "unit": "cajas"}))
    groq.fails(429)
    assert "Té verde: creado con 5 cajas" in session.send("Crea té verde")


def test_change_notice_keeps_all_decimals():
    result = {"name": "Azúcar", "quantity": 12345.125, "unit": "kg"}
    text = agent.describe_change("update_stock", '{"delta": -1000.125}', result)
    assert text == "Azúcar: -1000.125, quedan 12345.125 kg"


# --- API apagada o sin respuesta ---


def broken_api(error):
    calls = []

    def fail(request):
        calls.append(request.method)
        raise error("fallo simulado", request=request)

    client = httpx.Client(base_url="http://api", transport=httpx.MockTransport(fail))
    return client, calls


def test_api_is_off(session, groq):
    session.api, _ = broken_api(httpx.ConnectError)
    groq.calls(("list_products", {}))
    answer = session.send("¿Qué hay?")
    assert "uvicorn api.app:app" in answer
    assert len(groq.requests) == 1
    assert_session_continues(session, groq)


def test_uncertain_change_is_not_retried(session, groq):
    session.api, calls = broken_api(httpx.ReadTimeout)
    groq.calls(SELL_12, SELL_12)
    answer = session.send("Vendimos 12")
    assert "No sé si el cambio se guardó" in answer
    assert calls == ["PATCH"]
    assert len(groq.requests) == 1
    assert_session_continues(session, groq)


def test_slow_query_is_not_reported_as_a_change(session, groq):
    session.api, _ = broken_api(httpx.ReadTimeout)
    groq.calls(("list_products", {}))
    answer = session.send("¿Qué hay?")
    assert "no ha respondido" in answer
    assert "cambio" not in answer


# --- Terminal ---


@pytest.fixture
def terminal(monkeypatch):
    """Prepara lo que escribe Carla y evita leer el .env real."""
    monkeypatch.setattr(agent, "load_dotenv", lambda: None)
    monkeypatch.setenv("GROQ_API_KEY", "clave-falsa")
    monkeypatch.setenv("GROQ_MODEL", "")
    monkeypatch.delenv("INVENTORY_API_URL", raising=False)

    def write(*lines):
        pending = list(lines)

        def fake_input(prompt=""):
            line = pending.pop(0)
            if isinstance(line, type):
                raise line
            return line

        monkeypatch.setattr("builtins.input", fake_input)

    return write


@pytest.mark.parametrize("key", [None, "", "  "])
def test_does_not_start_without_key(terminal, monkeypatch, capsys, key):
    terminal()  # si pidiera un mensaje, la prueba fallaría
    if key is None:
        monkeypatch.delenv("GROQ_API_KEY")
    else:
        monkeypatch.setenv("GROQ_API_KEY", key)
    assert agent.main() == 1
    assert "GROQ_API_KEY" in capsys.readouterr().out


def test_conversation_ignores_empty_messages(terminal, groq, capsys):
    groq.says("Hola, Carla.")
    terminal("", "   ", "Hola", " Salir ")
    assert agent.main() == 0
    assert len(groq.requests) == 1
    assert groq.requests[0]["model"] == "openai/gpt-oss-120b"
    assert "Hola, Carla." in capsys.readouterr().out


@pytest.mark.parametrize("ending", [KeyboardInterrupt, EOFError])
def test_ctrl_c_and_end_of_input_exit_cleanly(terminal, groq, capsys, ending):
    terminal(ending)
    assert agent.main() == 0
    assert "Hasta luego" in capsys.readouterr().out
    assert groq.requests == []
