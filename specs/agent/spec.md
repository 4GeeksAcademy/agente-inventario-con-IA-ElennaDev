# Spec: agente de inventario con IA

## 1. Objetivo

Carla, dueña de una tienda de suministros para cafeterías, quiere consultar y actualizar su stock escribiendo en lenguaje natural, sin formularios ni hojas de cálculo.

El sistema tiene dos partes:

- **API REST** (`api/app.py`, FastAPI): gestiona los productos y los guarda en `products.csv`.
- **Agente** (`agent.py`, Python): conversa con Carla por terminal, usa la API como herramientas a través de un modelo de Groq y registra cada paso en `conversation_log.csv`.

## 2. Alcance

### Incluido

- Listar productos, crear productos, registrar entradas y salidas, y consultar el stock bajo.
- Conversación por terminal en español, con historial en memoria durante la sesión.
- Bucle del agente escrito a mano, con tool calling nativo mediante la librería `openai`.
- Persistencia en CSV y registro de conversación de solo adición.
- README con las instrucciones para arrancar la API y el agente.

### Fuera de alcance

- Stock separado por local: **hay un único stock para toda la tienda**. El README debe indicar esta limitación.
- Editar el nombre o la unidad de un producto, y eliminar productos.
- Conversión entre unidades.
- Previsión de consumo ("¿tengo suficiente para la semana?"). El agente puede dar el stock actual, pero no estimar cuánto durará.
- Umbral de stock bajo distinto por producto.
- Interfaz web, usuarios y autenticación. La API se usa solo en local.
- Recuperar conversaciones de sesiones anteriores.
- Frameworks de agentes (LangChain, LlamaIndex, AutoGen, etc.).

### Entorno

- Python 3.15 o superior, gestionado con `uv`.
- Dependencias: `fastapi`, `uvicorn`, `openai`, `python-dotenv` y `httpx`. El agente llama a la API con `httpx`.
- Dependencia de desarrollo: `pytest`.
- Variables de entorno, leídas de `.env`:

| Variable | Obligatoria | Valor por defecto |
|---|---|---|
| `GROQ_API_KEY` | Sí | Ninguno |
| `GROQ_MODEL` | No | `openai/gpt-oss-120b` |
| `INVENTORY_API_URL` | No | `http://127.0.0.1:8000` |

- `.env` nunca se sube al repositorio. `.env.example` sí se sube, con valores de ejemplo y sin claves reales. `products.csv` y `conversation_log.csv` sí se suben, siempre con datos ficticios.

## 3. Datos del producto

`products.csv` está en la raíz del proyecto, en UTF-8, con las columnas `id,name,quantity,unit`.

| Campo | Tipo | Restricciones |
|---|---|---|
| `id` | Entero positivo | Único. Lo genera la API. No cambia ni se reutiliza. |
| `name` | Texto | Obligatorio y no vacío. Se eliminan los espacios de los extremos. Único sin distinguir mayúsculas de minúsculas. |
| `quantity` | Decimal | Obligatoria. Mayor o igual que 0. Hasta 3 decimales. |
| `unit` | Texto | Obligatoria. Uno de: `unidades`, `bolsas`, `cajas`, `botellas`, `kg`, `litros`. |

### Stock bajo

- Un producto tiene stock bajo cuando `quantity < 10`. Con 10 exactos **no** hay aviso.
- El umbral es el mismo para todos los productos, sea cual sea su unidad.
- `low_stock` se calcula al responder. No se guarda en el CSV.

### Persistencia

- Cada cambio se guarda antes de responder con éxito.
- Una operación rechazada no modifica el fichero.
- Si `products.csv` no existe, la API lo crea vacío, solo con la cabecera.

### Catálogo inicial

| id | name | quantity | unit |
|---|---|---|---|
| 1 | Café arábica | 40 | bolsas |
| 2 | Café robusta | 25 | bolsas |
| 3 | Leche de avena | 18 | unidades |
| 4 | Leche entera | 36 | unidades |
| 5 | Leche de almendra | 6 | unidades |
| 6 | Sirope de vainilla | 12 | botellas |
| 7 | Sirope de caramelo | 4 | botellas |
| 8 | Azúcar moreno | 7.5 | kg |
| 9 | Vasos de cartón | 15 | cajas |
| 10 | Filtros de papel | 10 | cajas |

Incluye productos con stock bajo (5, 7 y 8), uno justo en el límite (10) y nombres que comparten palabras ("leche", "café", "sirope") para probar la ambigüedad. Las leches se cuentan en unidades (envases), como las nombra Carla en su correo.

## 4. Endpoints de la API

Los productos se devuelven siempre con `id`, `name`, `quantity`, `unit` y `low_stock`. En los productos, `low_stock` usa siempre el umbral 10.

| Método y ruta | Entrada | Éxito | Errores |
|---|---|---|---|
| `GET /inventory` | Ninguna | `200`, lista de productos (puede estar vacía) | `500` |
| `POST /inventory` | Cuerpo: `name`, `quantity`, `unit` | `201`, producto creado | `409`, `422`, `500` |
| `PATCH /inventory/{product_id}` | Cuerpo: `delta` | `200`, producto actualizado | `404`, `409`, `422`, `500` |
| `GET /inventory/alerts` | Consulta opcional: `threshold` (≥ 0, por defecto 10) | `200`, productos con `quantity < threshold` (puede estar vacía) | `422`, `500` |

### Reglas de `delta`

- Positivo para entradas, negativo para salidas, con hasta 3 decimales.
- `0` se rechaza con `422`.
- Si `quantity + delta < 0`, la operación completa se rechaza con `409`. No se vende una parte.
- Dejar el stock exactamente en 0 está permitido.

### Errores

Todos los errores devuelven `{"detail": "<mensaje en español>"}`, donde `detail` es siempre un texto.

| Código | Cuándo ocurre | El mensaje debe indicar |
|---|---|---|
| `404` | El `product_id` no existe | El id buscado |
| `409` | Stock insuficiente | Cantidad pedida, cantidad disponible y unidad |
| `409` | Nombre duplicado | El producto que ya existe y su id |
| `422` | Datos ausentes o no válidos | El campo y el motivo |
| `500` | `products.csv` no se puede leer o escribir | Que hay un problema con el fichero, sin detalles internos |

## 5. Herramientas del agente

| Herramienta | Endpoint | Parámetros | Cuándo se usa |
|---|---|---|---|
| `list_products` | `GET /inventory` | Ninguno | Consultar stock o averiguar el `id` de un producto |
| `add_product` | `POST /inventory` | `name` (texto), `quantity` (número ≥ 0), `unit` (una de las seis unidades) | Crear un producto nuevo, tras confirmarlo Carla |
| `update_stock` | `PATCH /inventory/{product_id}` | `product_id` (entero), `delta` (número distinto de 0) | Registrar entregas y ventas |
| `get_low_stock_alerts` | `GET /inventory/alerts` | Ninguno; usa el umbral 10 | Saber qué está por agotarse |

- Todas tienen `name`, `description` y `parameters` con tipos. Todos los parámetros indicados son obligatorios.
- La descripción de `update_stock` explica el signo de `delta` y que el `id` se obtiene de `list_products`.
- El resultado de cada herramienta, sea éxito o error, vuelve al modelo como resultado de esa llamada.
- Si el modelo pide una herramienta inexistente o envía argumentos no válidos, recibe un error como resultado y el programa no se cierra.

## 6. Comportamiento del agente

### Bucle

1. **Observar:** lee el mensaje de Carla y lo añade al historial.
2. **Pensar:** envía al modelo el historial completo y las herramientas.
3. **Actuar:** si el modelo pide una herramienta, llama al endpoint correspondiente.
4. **Actualizar:** añade el resultado al historial.
5. **Repetir** desde el paso 2 hasta que el modelo responda sin pedir herramientas.

**Límite:** 5 iteraciones por mensaje. Una iteración es una petición al modelo. Si la quinta respuesta todavía pide herramientas, no se ejecutan: el agente indica que alcanzó el límite, qué cambios quedaron hechos y que el resto está pendiente.

Con el modelo elegido, que no llama a herramientas en paralelo, un mensaje normal permite actualizar hasta 3 productos: una petición para listar, tres para actualizar y una para responder.

Tras cualquier interrupción (límite, error de Groq o error de la API), el historial debe seguir siendo válido para que Carla pueda continuar.

### Reglas de conversación

- Responde en español, de forma breve y directa.
- No inventa productos ni cantidades: los datos salen siempre de las herramientas.
- Solo afirma que un cambio está hecho si la API lo confirmó.
- **Producto desconocido:** pregunta antes de crearlo. Si faltan cantidad o unidad, las pide.
- **Nombre ambiguo:** si encajan varios productos, pregunta cuál. Nunca adivina.
- **Unidad distinta a la guardada:** pregunta. No convierte ni registra nada hasta aclararlo.
- **Sin unidad en el mensaje** ("vendimos 3 de arábica"): usa la unidad guardada y la menciona al confirmar.
- **Stock insuficiente:** informa de que la venta no se registró y de cuánto queda.
- **Aviso proactivo:** si tras una actualización `low_stock` es verdadero, lo avisa en esa misma respuesta con la cantidad restante.

### Terminal

- `salir` termina la sesión. `Ctrl + C` también, sin mostrar una traza de error.
- Un mensaje vacío se ignora: no se envía al modelo ni se registra.

### Errores

| Situación | Comportamiento |
|---|---|
| Falta `GROQ_API_KEY` | Mensaje claro y el agente no arranca |
| La API está apagada | Mensaje claro que indica que hay que arrancarla; la sesión sigue abierta |
| Groq responde `429` | Avisa de que se alcanzó el límite y, si Groq envía `retry-after`, de cuánto esperar; la sesión sigue abierta |
| Otro error de Groq o de red | Mensaje claro; la sesión sigue abierta |
| `update_stock` o `add_product` no recibe respuesta a tiempo | No se reintenta. Avisa de que el resultado es incierto y conviene consultar el stock |

- No hay reintentos automáticos a Groq. Los que la librería `openai` hace por defecto se desactivan, para no gastar cuota sin que Carla lo sepa.
- Si el error ocurre después de haber cambiado el stock, el aviso indica qué cambios sí quedaron hechos, para que Carla no los repita.
- Ningún mensaje muestra la clave de API.

## 7. Formato de `conversation_log.csv`

Está en la raíz del proyecto, en UTF-8, con las columnas `actor,message,tool_call,timestamp`.

| Evento | `actor` | `message` | `tool_call` |
|---|---|---|---|
| Mensaje de Carla | `user` | Texto escrito | Vacío |
| El modelo pide una herramienta | `agent` | Argumentos en JSON | Nombre de la herramienta |
| Resultado de una herramienta | `tool` | Respuesta o error de la API | Nombre de la herramienta |
| Respuesta final o aviso de error | `agent` | Texto mostrado a Carla | Vacío |

- `timestamp` usa ISO 8601 con zona horaria, por ejemplo `2026-12-30T10:46:00+01:00`.
- Cada evento se escribe en el momento en que ocurre, no al final de la sesión.
- La cabecera se escribe una sola vez, al crear el fichero.
- Las filas existentes nunca se modifican ni se borran.
- Comas, comillas y saltos de línea se escapan según el formato CSV.
- Nunca contiene claves ni datos reales.

## 8. Modelo de Groq y sus límites

Consultado en la documentación oficial de Groq el 30 de diciembre de 2026.

**Modelo elegido: `openai/gpt-oss-120b`**

- Figura como modelo de producción y no tiene fecha de retirada anunciada.
- Admite herramientas locales (tool calling), pero no llamadas en paralelo.
- Se usa con la librería `openai` y la URL base `https://api.groq.com/openai/v1`.

### Límites del plan gratuito

| Límite | Valor |
|---|---|
| Peticiones por minuto | 10 |
| Peticiones por día | 100 |
| Tokens por minuto | 8.000 |
| Tokens por día | 200.000 |

Se aplican a toda la organización, no a cada clave o usuario. Groq advierte de que puede haber excepciones: los valores exactos de la cuenta están en <https://console.groq.com/settings/limits>.

**Efecto práctico:** una actualización suele necesitar 3 peticiones (listar, actualizar y responder). Eso equivale a unas 33 actualizaciones al día y 3 por minuto, incluidas las pruebas. Las conversaciones largas pueden alcanzar antes el límite de tokens, porque el historial se envía completo en cada petición.

### Plan gratuito sin tarjeta

La documentación no dice literalmente "sin tarjeta". Sí indica que el método de pago se pide **al pasar** del plan gratuito al de desarrollador, de lo que se deduce que el gratuito no lo exige. Debe confirmarse en la cuenta de Groq antes de implementar.

### Alternativas consideradas

| Modelo | Motivo para no elegirlo |
|---|---|
| `openai/gpt-oss-20b` | Mismos límites gratuitos, pero es un modelo más pequeño. Es la alternativa si el elegido falla. |
| `qwen/qwen3.8-27b` | Mismos límites y admite llamadas en paralelo, pero está en fase preliminar y Groq no la recomienda para producción. |
| `llama-3.3-70b-versatile` y `llama-3.1-8b-instant` | Retirados el 16 de agosto de 2026 para los planes gratuito y de desarrollador. |

### Fuentes

- Modelos: <https://console.groq.com/docs/models>
- Límites: <https://console.groq.com/docs/rate-limits> (pestaña "Free Plan Limits")
- Herramientas: <https://console.groq.com/docs/tool-use>
- Retiradas: <https://console.groq.com/docs/deprecations>
- Facturación: <https://console.groq.com/docs/billing-faqs>
- Compatibilidad con `openai`: <https://console.groq.com/docs/openai>

## 9. Criterios de aceptación

### Condiciones de las pruebas

- Las pruebas de la API no usan Groq, no necesitan `GROQ_API_KEY` y trabajan con un CSV temporal, nunca con `products.csv`.
- Las pruebas del bucle usan un modelo simulado, sin gastar peticiones, y un registro temporal.
- Solo los criterios marcados con **[Groq]** se comprueban a mano con el modelo real.

### API

*Evalúa: cuatro endpoints con respuestas correctas y persistencia tras reiniciar.*

- [ ] **CA-01.** `GET /inventory` devuelve `200` y todos los productos con sus cinco campos.
- [ ] **CA-02.** `POST /inventory` con datos válidos devuelve `201` y el producto con un `id` nuevo.
- [ ] **CA-03.** `POST /inventory` con " LECHE DE AVENA " devuelve `409` si ya existe "Leche de avena".
- [ ] **CA-04.** `POST /inventory` con nombre vacío, cantidad negativa o unidad fuera de la lista devuelve `422`; con `botellas` devuelve `201`.
- [ ] **CA-05.** Con 18 unidades, `delta: 30` devuelve `200` y cantidad 48.
- [ ] **CA-06.** Con 18 unidades, `delta: -20` devuelve `409`, el mensaje indica que quedan 18 unidades y el stock sigue en 18.
- [ ] **CA-07.** Con 18 unidades, `delta: -18` devuelve `200` y cantidad 0.
- [ ] **CA-08.** `PATCH` con un id inexistente devuelve `404`; con `delta: 0` devuelve `422`.
- [ ] **CA-09.** `GET /inventory/alerts` incluye un producto con 9 y excluye uno con 10. Con `threshold=11` incluye ambos.
- [ ] **CA-10.** Todos los errores devuelven `detail` como texto en español.
- [ ] **CA-11.** Tras crear y actualizar productos, y reiniciar la API, `GET /inventory` devuelve los mismos datos.

### Herramientas

*Evalúa: definiciones fiables y llamada al endpoint correcto.*

- [ ] **CA-12.** Las cuatro herramientas tienen nombre, descripción y parámetros tipados como en la sección 5.
- [ ] **CA-13.** Cada herramienta llama al método y la ruta de la tabla de la sección 5, con los datos indicados por el modelo.
- [ ] **CA-14.** Una herramienta inexistente o con argumentos no válidos genera un error para el modelo y la sesión continúa.

### Bucle

*Evalúa: ciclo completo, resultados en el historial, varios pasos y ausencia de frameworks.*

- [ ] **CA-15.** El resultado de cada herramienta está en el historial antes de la siguiente petición al modelo.
- [ ] **CA-16.** El bucle termina cuando el modelo responde sin pedir herramientas.
- [ ] **CA-17.** Si el modelo pide herramientas sin parar, se hacen exactamente 5 peticiones, el agente avisa y el siguiente mensaje de Carla funciona.
- [ ] **CA-18.** El segundo mensaje de una sesión se envía al modelo junto con el intercambio anterior.
- [ ] **CA-19.** Ante un `429` simulado, se hace una sola petición, aparece un aviso claro y el siguiente mensaje funciona.
- [ ] **CA-20.** Si el `429` llega después de una actualización, el aviso indica que ese cambio sí quedó hecho.
- [ ] **CA-21.** Con la API apagada, el agente lo explica y la sesión sigue abierta.
- [ ] **CA-22.** Ni las dependencias ni el código incluyen frameworks de agentes.

### Registro

*Evalúa: cuatro campos en cada evento y solo adición entre sesiones.*

- [ ] **CA-23.** Un mensaje que usa una herramienta genera cuatro filas en este orden: `user`, `agent` con `tool_call`, `tool` y `agent`.
- [ ] **CA-24.** Todas las filas tienen los cuatro campos y un `timestamp` ISO 8601 con zona horaria.
- [ ] **CA-25.** Tras una segunda sesión, las filas de la primera siguen idénticas, las nuevas están al final y hay una sola cabecera.
- [ ] **CA-26.** Un mensaje con comas, comillas y saltos de línea se recupera intacto al leer el CSV.

### Conversación con el modelo real

*Evalúa: uso real e interacción de varios pasos. Se parte del catálogo inicial en cada criterio.*

- [ ] **CA-27 [Groq].** "Vendimos 12 bolsas de arábica hoy" deja el café arábica en 28 bolsas y el agente lo confirma.
- [ ] **CA-28 [Groq].** "¿Qué productos están por agotarse?" devuelve leche de almendra, sirope de caramelo y azúcar moreno, y ninguno más.
- [ ] **CA-29 [Groq].** "Vendimos 10 unidades de leche de avena" deja 8 unidades y el agente avisa del stock bajo en la misma respuesta.
- [ ] **CA-30 [Groq].** "Vendimos 50 unidades de leche entera" no cambia el stock y el agente informa de que quedan 36 unidades.
- [ ] **CA-31 [Groq].** "Llegaron 10 unidades de leche" hace que el agente pregunte qué leche, sin cambiar el stock.
- [ ] **CA-32 [Groq].** "Llegaron 5 kg de café arábica" hace que el agente pregunte por la unidad, sin cambiar el stock.
- [ ] **CA-33 [Groq].** "Llegaron 5 cajas de té verde" hace que el agente pregunte antes de crearlo. Tras un "sí", lo crea; al preguntar después por las alertas, el té verde aparece.
- [ ] **CA-34 [Groq].** "Acaban de llegar 30 unidades de leche de avena" deja 48 unidades y el agente lo confirma.

### Entrega

- [ ] **CA-35.** El README explica cómo instalar, configurar `.env`, arrancar la API y el agente en dos terminales y detenerlos, y menciona la limitación del stock único.
- [ ] **CA-36.** `products.csv` y `conversation_log.csv` están en el repositorio con datos ficticios. `.env.example` está sin claves reales, y `.env` no está.
