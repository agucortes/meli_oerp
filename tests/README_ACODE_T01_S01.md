# T01 y S01 — uso y validación aislada

Baseline: rama `18.0`, commit `219159761b12c6f6ab2813b6ca9399e427a4ede8`, manifest original `18.0.26.376`. Tras autorización expresa se actualizó a `18.0.26.376.1`, author `Moldeo Interactive, ACode Solutions` y maintainer `ACode Solutions`. El cambio local previo que habilita settings permanece intacto; licencia, precio y demás metadatos no se alteraron.

## Transporte NoSDK

`MeliApiNoSDK` conserva sus retornos y `.json()`/`.rjson`. Agrega:

- `status_code`: código real; `None` si no hubo respuesta HTTP. El campo `status: 0` de los errores legacy permanece dentro del cuerpo por compatibilidad y no es un código HTTP.
- `response_headers`: claves en minúsculas, restringidas a content-type, retry-after, x-request-id, x-correlation-id y x-version. No almacena cookies ni headers de autenticación.
- `error_kind`: `http`, `transport`, `invalid_json`, `api` o `None`; `json_valid` diferencia JSON real de un error sintético/string legacy.
- `snapshot()`: copia independiente de la última operación terminada, o `None` antes de una respuesta. Incluye `.json()`, `.rjson`, metadatos y `.ok`. `.ok` no valida sincronización funcional ni warnings.

```python
client.get(path, params)
first = client.snapshot()
client.get(other_path, params)
# first conserva su cuerpo/metadatos, aunque client.rjson ya sea otra respuesta.
```

El cliente sigue siendo secuencial y devuelve `self`: guardar solamente `first = client.get(...)` conserva el comportamiento mutable antiguo. Los snapshots no contienen una sesión; el cuerpo puede contener datos sensibles y no debe loguearse. Cada snapshot y su `.json()` son copias; sus mutaciones no contaminan al cliente.

Se captura/reseteará estado en CRUD, aliases mini, uploads, OAuth y consulta de stock versionado para que ninguna operación NoSDK herede metadatos anteriores. No cambia autorización, URLs, argumentos enviados, política de retries ni decisiones de negocio. Los retornos especiales dict/tupla de OAuth/stock se conservan. El SDK opcional queda sin adaptar conforme al alcance explícito de esta etapa: no usar allí esta interfaz nueva hasta validar esa integración.

## Normalizador puro

`models/shipment_contract.py` no importa Odoo ni requests y no está conectado a `fetch_shipment`:

- `normalize_shipment(payload, expected_id=None)` → `{values, receiver, logistic, warnings}`. Exige ID/estado, valida ID esperado, mapea únicamente datos nuevos disponibles. `values` contiene actualizaciones parciales, no defaults destinados a borrar datos anteriores.
- `normalize_destination(destination)` → dirección interna parcial o `None` si no disponible. Nombre/teléfono se toman del nodo destination. Vacío `{}` es distinguible de null; una lista/string en lugar de objeto es error.
- `normalize_logistic(logistic)` → mode/type/direction y advertencias. Valores desconocidos se conservan sin clasificarlos como Full/Flex.
- `normalize_datetime(value, path='date')` → datetime UTC sin tzinfo, compatible con Odoo, conservando microsegundos. Null es ausencia; fecha sin zona horaria o inválida es error.
- `normalize_shipment_orders(rows, seller_id)` → references/order_ids/pack_ids. Filtra mediante validación estricta del seller: un seller ajeno invalida el conjunto. Deduplica referencias idénticas, rechaza contradicciones y conserva cantidades sin sumarlas arbitrariamente. No consulta/importa órdenes ni une `/items`.
- `normalize_history(events)` → eventos ordenados y valores de primeras transiciones. No deduce el estado actual desde el historial. Primera visita y `date_returned` quedan sin derivar por falta de equivalencia documentada inequívoca.
- `ShipmentContractError`: excepción con `path` y `code`, sin incluir valores personales del payload.

Ausentes/null opcionales se omiten. Excepción deliberada: `substatus: null` explícito produce `False` para limpiar el subestado actual; substatus ausente no se incluye. Cero numérico se conserva. Dirección parcial genera advertencia; no se decide crear/actualizar un contacto. JSON antiguo se rechaza; no hay fallback ni adaptador PASIVA todavía.

`pack_id` ausente/null se acepta como dato no disponible; no se confunde tipo String con obligatoriedad. Un ID presente inválido se rechaza. Packs conocidos contradictorios para una misma orden siguen siendo error. Referencias idénticas con información parcial se deduplican conservando el pack explícito, sin sumar cantidades; una línea distinta no recibe un pack inferido. Variation/user_product aceptan null. Lista de órdenes vacía es válida pero no autoriza unlink. `None` no se interpreta como 204: el futuro consumidor HTTP deberá distinguir ese caso. No se crean costos legacy a partir de declared_value/gross_amount, ni se convierte buffering en SLA. Evidencia y límites en [fixtures](fixtures/acode/README.md).

## Ejecución

Desde `new-addons/meli_oerp`:

```sh
../../.venv/bin/python -B -m unittest discover -s tests -p 'test_acode_*.py' -v
```

La revisión final ejecutó la misma suite con bloqueo de red también durante discovery e imports:

```sh
PYTHONPATH=tests ../../.venv/bin/python -B - <<'PY'
import sys, unittest
from _acode_test_support import block_network
with block_network():
    suite = unittest.defaultTestLoader.discover('tests', pattern='test_acode_*.py')
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(not result.wasSuccessful())
PY
```

El transporte requiere requests; las pruebas puras de shipment también pueden ejecutarse con Python 3.12 estándar. No es necesario instalar paquetes, importar Odoo, registrar estos tests en su runner, ni crear BD. Se usan las clases productivas de transporte compiladas desde AST, siguiendo el patrón de tests puros existentes; no se copia su implementación. Esta técnica no acredita inicialización del addon, integración ORM o backend SDK.

Cada test bloquea requests reales, DNS y conexión/envío por sockets. Solo se usa una sesión mock. Los propios tests comprueban que intentos HTTP/DNS fallan antes de acceder a red. Los logs de error durante los casos fallidos simulados son esperados.

Revisión final del 2026-11-26 con Python 3.12.16 y requests 2.31.0: **55 tests ejecutados, 55 aprobados, 0 fallos, 0 errores, 0 omitidos** (18 transporte/consumidores y 37 normalización). Comando: el runner bloqueado indicado arriba. Los casos de transporte recorren todos los entry points y aliases; incluyen 400/401/403/404/429/503, timeout, cuerpo inválido/vacío, metadata residual y mutaciones de snapshots. Duración informada: 0,277 s, ejecución con mocks, no benchmark de API. Esta corrida reemplaza el resultado inicial de 44 tests.

También se comprobaron sintaxis Python 3.12 sin escribir bytecode y `git diff --check`. Los fixtures JSON no cambiaron desde su validación inicial. Comparación de bytes contra HEAD: shipment/orders/product/company/change y ambos controllers intactos. El manifest solo suma los tres cambios ahora autorizados al cambio previo de settings.

## Compatibilidad con consumidores existentes

La búsqueda dirigida verificó usos de `.json()`, `.rjson`, `.response`, `status_code`, OAuth y stock versionado. Se ejecutaron por AST los métodos productivos existentes, sin importar modelos ORM ni escribir datos:

| Consumidor | Resultado comprobado |
|---|---|
| `orders.py:_meli_cancel_fetch` | Sigue recibiendo cuerpo JSON, error legacy o respuesta vacía traducida al error existente |
| `orders.py:get_billing_info` y `_normalize_billing_info_v2` | Con NoSDK y header x-version, procesa el cuerpo nuevo sin pasar al endpoint alternativo |
| `product.py:_meli_backfill_fetch_item` | El getattr existente ahora ve el HTTP real: acepta 200 válido y rechaza 403/503 incluso con cuerpo engañoso |
| `change.py:_meli_change_get` | HTTP 401/429/503 se traduce a `_http_error`; 200 conserva el cuerpo |
| `meli_util.py:meli_is_auth_error`, OAuth y refresh | Clasificación de token y retornos dict/atributos conservados |
| `MeliApiNoSDK.get_sale_terms` | Sigue usando lista `.rjson`; los multiget de company.py también consumen ese formato, inspeccionado sin ejecutar escritura ORM |

El retorno `self` sigue siendo truthy incluso con error HTTP; `.json()` y `.rjson` comparten cuerpo como antes. `.response` conserva cuerpo parseado, no se convierte en requests.Response. Los consumidores que antes consultaban un status opcional ahora reciben el real: esto es efecto intencional de T01, no una modificación de sus métodos.

Límite detectado: `_meli_change_get` utiliza `getattr(status_code, 200) or 200`; ante timeout (status None), retorna el dict de error legacy, no `_http_error`. Se probó y preservó ese comportamiento. Corregir la política del consumidor queda fuera de T01/S01. Los tests no certifican todos los flujos ORM, consumidores de otros addons ni el SDK opcional.

## Base de testing solicitada

Se creó `meli_odoo` en PostgreSQL local, propietario `odoo18`, usando template0. La conexión de verificación confirmó **0 tablas de aplicación**. No se modificaron bases existentes, no se inicializó Odoo ni se instalaron módulos. Esta base no fue utilizada por las pruebas unitarias: no requieren BD.

Pendientes deliberados: instalación/upgrade ORM, adaptación SDK, hooks de shipment, headers en consultas reales, joins/carritos e integración completa (S02+). No se implementa automatización de precios. La búsqueda se realizó por lectura dirigida sin reindexar `ccc`, para no escribir su índice en el repositorio contenedor o configuración global fuera del directorio autorizado.
