# Tareas: agente de inventario con IA

Basadas en la [spec](spec.md) y el [plan](plan.md). Se hacen en orden. Una tarea está terminada cuando se cumple su línea **Verificar**.

En las fases 2 a 5, las pruebas automáticas se escriben dentro de la propia tarea, antes que el código que comprueban.

## Fase 1. Preparación

- [x] **T01. Confirmar la cuenta de Groq** (a mano, la persona titular de la cuenta)
  - Comprobar que el plan gratuito funciona sin tarjeta y anotar los límites de `openai/gpt-oss-120b`.
  - **Verificar:** los límites coinciden con la sección 8 de la spec, o se actualiza la spec.
  - Depende de: nada. No bloquea las fases 2 a 5.

- [x] **T02. Instalar las dependencias**
  - Añadir `fastapi`, `uvicorn`, `openai`, `python-dotenv` y `httpx`, y `pytest` como dependencia de desarrollo. Configurar `pytest` en `pyproject.toml`.
  - **Verificar:** `uv sync` termina sin errores y todas se importan con Python 3.15.
  - Depende de: nada. CA: 22 (parcial).

- [x] **T03. Preparar los archivos base**
  - Crear `products.csv` con el catálogo de la spec. Completar `.env.example` con las tres variables. Eliminar `main.py`.
  - **Verificar:** el CSV tiene 10 productos, `.env.example` no contiene claves reales y `git check-ignore .env` confirma que `.env` está ignorado.
  - Depende de: nada. CA: 36 (parcial).

## Fase 2. API

- [x] **T04. Leer y guardar productos, y `GET /inventory`**
  - Incluye crear el CSV si no existe, la escritura segura y el cálculo de `low_stock`.
  - **Verificar:** las pruebas cubren el listado, el fichero inexistente y un fichero dañado, que devuelve `500`.
  - Depende de: T02. CA: 01.

- [x] **T05. Errores de validación en español**
  - Convertir los errores `422` en un `detail` de texto que indique campo y motivo.
  - **Verificar:** un `threshold` o cuerpo no válido devuelve un texto en español. Se completa con las pruebas de T06 a T08.
  - Depende de: T04. CA: 10 (parcial).

- [x] **T06. `POST /inventory`**
  - **Verificar:** las pruebas cubren creación, nombre duplicado, nombre vacío, cantidad negativa, más de 3 decimales, unidad no válida y `botellas`.
  - Depende de: T05. CA: 02, 03, 04, 10 (parcial).

- [x] **T07. `PATCH /inventory/{product_id}`**
  - **Verificar:** las pruebas cubren entrada, salida, stock exacto a 0, stock insuficiente sin cambios, `delta: 0` e id inexistente.
  - Depende de: T05. CA: 05, 06, 07, 08, 10 (parcial).

- [x] **T08. `GET /inventory/alerts`**
  - **Verificar:** las pruebas cubren cantidades 9 y 10 con el umbral por defecto y con `threshold=11`, y un umbral negativo.
  - Depende de: T05. CA: 09, 10.

- [x] **T09. Comprobar la persistencia**
  - **Verificar:** una prueba crea y actualiza productos y los lee desde un cliente nuevo. Además, a mano y con `uvicorn`, los datos siguen tras reiniciar. Al terminar, `products.csv` vuelve al catálogo inicial.
  - Depende de: T06, T07. CA: 11.

## Fase 3. Herramientas

- [ ] **T10. Definir las cuatro herramientas**
  - **Verificar:** una prueba comprueba nombres, descripciones, tipos, parámetros obligatorios y las seis unidades.
  - Depende de: T02. CA: 12.

- [ ] **T11. Conectar cada herramienta con su endpoint**
  - **Verificar:** las pruebas comprueban método, ruta y datos de cada una, y que un error de la API se devuelve como resultado.
  - Depende de: T08, T09, T10. CA: 13.

- [ ] **T12. Tratar las llamadas no válidas**
  - Cubrir herramienta inexistente, JSON mal formado, argumentos ausentes y `product_id` no entero.
  - **Verificar:** cada caso devuelve un error como resultado y no lanza una excepción.
  - Depende de: T11. CA: 14 (parcial).

## Fase 4. Bucle

- [ ] **T13. Bucle básico con modelo simulado**
  - Incluye las instrucciones del sistema y el historial en memoria.
  - **Verificar:** las pruebas cubren una respuesta directa, una con herramientas, una herramienta no válida y dos mensajes seguidos en la misma sesión.
  - Depende de: T12. CA: 14, 15, 16, 18.

- [ ] **T14. Límite de 5 iteraciones**
  - **Verificar:** con un modelo que siempre pide herramientas, hay exactamente 5 peticiones, un aviso con los cambios hechos y el siguiente mensaje funciona.
  - Depende de: T13. CA: 17.

- [ ] **T15. Errores de Groq**
  - Cubrir `429` con y sin `retry-after`, y otros errores de Groq o de red.
  - **Verificar:** cada error produce una sola petición y un aviso claro, incluye los cambios ya hechos y el siguiente mensaje funciona.
  - Depende de: T13. CA: 19, 20.

- [ ] **T16. API apagada o sin respuesta**
  - **Verificar:** las pruebas comprueban el aviso de API apagada, el aviso de resultado incierto sin reintento y que el siguiente mensaje funciona.
  - Depende de: T13. CA: 21.

- [ ] **T17. Conversación por terminal**
  - Leer la configuración, comprobar la clave, repetir el ciclo de preguntas y respuestas, y salir con `salir` o `Ctrl + C`.
  - **Verificar:** las pruebas comprueban que sin clave no arranca, que un mensaje vacío se ignora y que ambas salidas son limpias.
  - Depende de: T14, T15, T16.

## Fase 5. Registro

- [ ] **T18. Escribir filas en `conversation_log.csv`**
  - **Verificar:** las pruebas cubren cabecera única, hora con zona horaria, caracteres especiales y conservación de las filas anteriores.
  - Depende de: T02. CA: 24, 25 (parcial), 26.

- [ ] **T19. Registrar todos los eventos del bucle**
  - **Verificar:** un mensaje con herramienta genera las cuatro filas en orden, los avisos de error también se registran y una segunda sesión solo añade filas.
  - Depende de: T17, T18. CA: 23, 25.

## Fase 6. README y pruebas finales

- [ ] **T20. Escribir el README**
  - En español: instalación, `.env`, arranque y parada en dos terminales, ejemplos, pruebas, límites de Groq, stock único y aviso de no subir datos reales. Eliminar `README.es.md`.
  - **Verificar:** siguiendo solo el README, el sistema arranca y se detiene.
  - Depende de: T19. CA: 35.

- [ ] **T21. Pasar todas las pruebas automáticas**
  - **Verificar:** `uv run pytest` termina sin fallos y sin clave de Groq. `products.csv` no cambia. No hay frameworks de agentes en las dependencias ni en el código.
  - Depende de: T19. CA: 22.

- [ ] **T22. Probar con Groq real** (unas 24 peticiones)
  - Usar solo datos ficticios. Antes de cada criterio, restaurar el catálogo inicial e iniciar una sesión nueva. Espaciar las pruebas para respetar los límites por minuto.
  - **Verificar:** se cumplen los ocho criterios. Si uno falla, se ajustan las instrucciones y se repite.
  - Depende de: T01, T20, T21. CA: 27, 28, 29, 30, 31, 32, 33, 34.

- [ ] **T23. Revisar la entrega**
  - Restaurar el catálogo inicial. Conservar en `conversation_log.csv` las conversaciones ficticias de T22.
  - **Verificar:** los dos CSV y `.env.example` están incluidos en Git sin claves ni datos reales, y `.env` no lo está.
  - Depende de: T22. CA: 36.

## Cobertura de criterios

| Criterios | Tareas |
|---|---|
| CA-01 a CA-11 (API) | T04 a T09 |
| CA-12 a CA-14 (herramientas) | T10 a T13 |
| CA-15 a CA-21 (bucle) | T13 a T16 |
| CA-22 (sin frameworks) | T02, T21 |
| CA-23 a CA-26 (registro) | T18, T19 |
| CA-27 a CA-34 (Groq real) | T22 |
| CA-35 y CA-36 (entrega) | T03, T20, T23 |

T01 y T17 no cierran ningún criterio por sí solas: T01 confirma un supuesto de la sección 8 y T17 cubre las reglas de terminal de la sección 6.
