# Agente de inventario con IA

Un asistente para gestionar el stock de una tienda de suministros para cafeterías escribiendo en lenguaje natural. Carla, la dueña, puede escribir "vendimos 12 bolsas de arábica" o "¿qué está por agotarse?", y el agente consulta o actualiza el inventario.

## Cómo funciona

```text
Tú (terminal) ──► agent.py ──► Groq
                     │
                     ▼
                api/app.py ──► products.csv
```

- **La API** (`api/app.py`) guarda los productos en `products.csv` y aplica las reglas, como no vender más de lo que hay.
- **Groq** ejecuta el modelo de IA. Interpreta cada mensaje y decide qué hacer, pero no toca los datos.
- **El agente** (`agent.py`) los conecta: envía tu mensaje a Groq, llama a la API cuando el modelo lo pide y te muestra la respuesta. Registra cada paso en `conversation_log.csv`.

El bucle del agente está escrito a mano, sin frameworks de agentes.

## Instalación

Necesitas [uv](https://docs.astral.sh/uv/getting-started/installation/), que también instala Python 3.15 si no lo tienes, y una clave de API de [Groq](https://console.groq.com/keys).

1. Descarga el proyecto e instala las dependencias:

   ```bash
   git clone https://github.com/4GeeksAcademy/agente-inventario-con-IA-ElennaDev.git
   cd agente-inventario-con-IA-ElennaDev
   uv sync
   ```

2. Crea tu archivo `.env`:

   ```bash
   cp .env.example .env
   ```

3. Abre `.env` y sustituye `tu_clave_aqui` por tu clave de Groq. Las otras dos variables ya tienen valores que funcionan.

Git ignora `.env`. No pongas nunca tu clave en `.env.example`, que sí se sube al repositorio.

## Uso

Abre dos terminales en la carpeta del proyecto. Arranca primero la API.

**Terminal 1: API**

```bash
uv run uvicorn api.app:app --reload
```

**Terminal 2: agente**

```bash
uv run python agent.py
```

Para detenerlos, cierra primero el agente escribiendo `salir` o pulsando `Ctrl + C`. Después, pulsa `Ctrl + C` en el terminal de la API. Los productos y el registro se conservan.

Con la API en marcha, también puedes probar sus endpoints en <http://127.0.0.1:8000/docs>.

### Ejemplos de mensajes

| Mensaje | Qué hace el agente |
|---|---|
| Acaban de llegar 30 unidades de leche de avena | Suma 30 al stock |
| Vendimos 12 bolsas de arábica hoy | Resta 12 y avisa si quedan menos de 10 |
| ¿Qué productos están por agotarse? | Muestra los que tienen menos de 10 |
| Vendimos 500 cajas de vasos | No registra la venta y dice cuánto queda |
| Llegaron 10 unidades de leche | Pregunta qué leche es |
| Llegaron 5 cajas de té verde | Pregunta si quieres crear el producto |

## Pruebas

```bash
uv run pytest
```

No necesitan clave, no gastan peticiones de Groq y no modifican `products.csv` ni `conversation_log.csv`.

## Límites

- **Stock único.** Hay un solo stock para toda la tienda: no se separa por local.
- **Plan gratuito de Groq.** El modelo `openai/gpt-oss-120b` admite 10 peticiones por minuto y 100 al día (consultado en diciembre de 2026). Registrar una venta suele gastar 3. Al llegar al límite, el agente avisa y puedes continuar más tarde. Consulta los límites de tu cuenta en <https://console.groq.com/settings/limits>.
- **Mensajes largos.** El agente da un máximo de 5 pasos por mensaje. Si tienes que registrar más de 3 productos, repártelos en varios mensajes.
- **Sin memoria entre sesiones.** Al cerrar el agente, olvida la conversación, aunque quede guardada en el registro.
- **No subas datos reales.** `products.csv` y `conversation_log.csv` forman parte del repositorio. Usa solo datos ficticios y revisa ambos archivos antes de cada commit.

## Más información

La carpeta [`specs/agent/`](specs/agent/) contiene la [especificación](specs/agent/spec.md), el [plan técnico](specs/agent/plan.md) y las [tareas](specs/agent/tasks.md).
