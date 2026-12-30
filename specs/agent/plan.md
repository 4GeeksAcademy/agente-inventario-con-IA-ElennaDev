# Plan técnico: agente de inventario con IA

Desarrolla la [spec](spec.md). Si algo no coincide, manda la spec.

## 1. Arquitectura

```text
Carla (terminal)
   │
agent.py ──── openai ───► Groq (openai/gpt-oss-120b)
   │  └────── añade ────► conversation_log.csv
   │ httpx
   ▼
api/app.py ── lee/escribe ─► products.csv
```

Son dos procesos independientes. El agente solo accede al stock a través de la API: nunca lee ni escribe `products.csv`. La API no sabe nada de Groq.

## 2. Estructura de carpetas

```text
├── api/
│   └── app.py              # API completa
├── agent.py                # Agente completo
├── tests/
│   ├── test_api.py
│   └── test_agent.py
├── specs/agent/            # spec.md, plan.md, tasks.md
├── products.csv            # Catálogo inicial
├── conversation_log.csv    # Lo crea el agente
├── .env                    # Clave real, ignorado por Git
├── .env.example            # Sin claves reales
├── pyproject.toml
├── uv.lock
└── README.md
```

De la plantilla se eliminan dos archivos que dejan de tener uso:

- `main.py`: solo imprime "Hello World".
- `README.es.md`: el nuevo `README.md` se escribe en español, y mantener dos obligaría a actualizar ambos.

## 3. API (`api/app.py`)

El archivo contiene, en este orden: constantes, modelos de entrada y salida, lectura y escritura del CSV, manejo de errores y los cuatro endpoints.

| Decisión | Motivo |
|---|---|
| Leer el CSV en cada petición, sin copia en memoria | El fichero es la única fuente de datos. Con un catálogo pequeño, el coste es mínimo. |
| Escribir en un fichero temporal y reemplazar el original | Un fallo a mitad de escritura no deja `products.csv` dañado. |
| Un bloqueo (`threading.Lock`) alrededor de leer, modificar y guardar | FastAPI puede atender dos peticiones a la vez, y una pisaría el cambio de la otra. |
| Nuevo `id` = mayor `id` existente + 1 | Basta para no reutilizarlos, porque no se eliminan productos. |
| Cantidades como `float`, redondeadas a 3 decimales tras cada suma | Evita restos como `0.30000000000000004` y se devuelve como número en JSON. |
| Rechazar con `422` los valores no finitos y los de más de 3 decimales | No se redondea un dato de entrada sin avisar. |
| Manejador propio para los errores de validación | FastAPI devuelve por defecto una lista en inglés; la spec pide un texto en español. |
| Ruta del CSV en una constante, calculada desde la ubicación del archivo | No depende de la carpeta de arranque, y las pruebas pueden cambiarla por un fichero temporal. |

La API no usa `.env`: no necesita ninguna variable.

## 4. Agente (`agent.py`)

### Partes

| Parte | Responsabilidad |
|---|---|
| Constantes | Máximo de 5 iteraciones, ruta del registro e instrucciones del sistema |
| `TOOLS` | Definición de las cuatro herramientas |
| `log_event` | Añade una fila al registro |
| `call_tool` | Traduce una herramienta a una petición HTTP y devuelve el resultado |
| `run_turn` | Ejecuta el bucle para un mensaje de Carla |
| `main` | Lee la configuración, crea los clientes y mantiene la conversación |

`run_turn` recibe el cliente de Groq y el de la API como parámetros. Así las pruebas usan un modelo simulado sin tocar el código. La clave se lee en `main`, de modo que importar `agent.py` no la requiere.

### Cliente de Groq

- Librería `openai` con la URL base de Groq, `max_retries=0` y un tiempo máximo de espera de 30 segundos.
- Temperatura 0, para que las respuestas varíen lo menos posible.
- En el historial solo se guardan `role`, `content`, `tool_calls` y `tool_call_id`. No se reenvían otros campos de la respuesta, como el razonamiento del modelo.

### Instrucciones del sistema

Contienen las reglas de conversación de la sección 6 de la spec. Deben ser breves: se envían en cada petición y consumen parte de los 8.000 tokens por minuto.

La cantidad nunca negativa, los nombres únicos y las unidades válidas las garantiza la API. Preguntar ante la duda depende del modelo, y por eso se comprueba con Groq real.

### Validación de argumentos

El agente comprueba que los argumentos sean un objeto JSON, que no falte ninguno y que `product_id` sea un entero, porque forma parte de la URL. El resto lo valida la API, para no duplicar reglas.

### Cómo termina un turno

| Situación | Qué hace `run_turn` |
|---|---|
| El modelo responde sin herramientas | Devuelve esa respuesta |
| La API responde con un error (`404`, `409`, `422`, `500`) | Lo pasa al modelo y continúa el bucle |
| No hay conexión con la API | Termina con un aviso fijo: hay que arrancarla |
| La API no responde a tiempo | Termina con un aviso fijo: si era un cambio, el resultado es incierto |
| Groq responde `429` u otro error | Termina con un aviso fijo |
| La quinta respuesta pide herramientas | No las ejecuta y termina con un aviso fijo |

Los avisos fijos los escribe el programa, no el modelo. Funcionan aunque Groq no esté disponible, no gastan peticiones y, en el caso del resultado incierto, evitan que el modelo repita una venta por su cuenta.

Para que un turno interrumpido no rompa la conversación:

- Cada herramienta pedida recibe siempre un resultado en el historial. Si no se ejecutó, el resultado lo indica.
- El aviso se añade al historial como respuesta del agente.
- `run_turn` anota los cambios confirmados por la API y los incluye en el aviso.

### Registro

`log_event` abre el fichero en modo añadir, escribe la fila y lo cierra. Si el fichero no existe o está vacío, escribe antes la cabecera. Usa el módulo `csv` y la hora local con zona horaria.

## 5. Pruebas

| Archivo | Cómo funciona |
|---|---|
| `tests/test_api.py` | Cliente de pruebas de FastAPI y CSV temporal |
| `tests/test_agent.py` | Modelo simulado con respuestas preparadas, API de prueba y registro temporal |

- Se ejecutan con `uv run pytest`, sin servidor, clave ni conexión a Internet.
- `pyproject.toml` indica a `pytest` que la raíz del proyecto es importable.
- Los ocho criterios **[Groq]** se comprueban a mano. Se estiman unas 24 peticiones, de las 100 diarias. Hay que espaciarlos para no superar 10 peticiones u 8.000 tokens por minuto.

## 6. Riesgos

| Riesgo | Respuesta |
|---|---|
| Alguna dependencia no es compatible con Python 3.15 | Se comprueba al instalar, antes de escribir código. Si falla, se detiene el trabajo y se decide la versión. |
| La cuenta gratuita de Groq pide tarjeta o tiene otros límites | Se confirma en la cuenta durante la preparación. |
| El modelo no sigue alguna regla de conversación | Se ajustan las instrucciones o las descripciones de las herramientas. Si persiste, se prueba `openai/gpt-oss-20b` con `GROQ_MODEL`. |
| Una sesión larga supera los tokens por minuto | El agente avisa y la sesión sigue. Reiniciar el agente vacía el historial. |
| Se suben datos reales, porque los dos CSV están en Git | Solo se usan datos ficticios en este repositorio, y se revisan ambos ficheros antes de cada commit. El README lo advierte. |
