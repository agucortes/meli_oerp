# Automatización de precios — ACode R01–R05

Fecha de trabajo: **2026-12-01, Argentina/Córdoba**. Los logs usan UTC y pueden
mostrar 2026-12-02. Fork `meli_oerp`, rama `18.0`, HEAD de referencia
`c8e6c64070d34820a37aadddc0c1d99200942076`, manifest `18.0.26.376.1`.
No se cambió el manifest, la licencia ni la autoría; no se realizaron commits.

## Comportamiento implementado

- Consultar automatización antes de escribir precios de publicaciones existentes.
  `ACTIVE` y `PAUSED` conservan la regla y omiten el precio. PAUSED se trata
  conservadoramente como regla asignada, no como automatización inexistente.
- Solo `404` con `error=automation_not_found` permite el flujo habitual.
  `item_not_found`, autenticación, estado desconocido, timeout y respuestas
  inválidas difieren el precio. No se crean, modifican ni eliminan reglas.
- Retirar `price`, `currency_id` y precios de variantes de payloads mixtos
  bloqueados, conservando otros atributos, incluido stock cero. Si el precio
  es inseparable de crear una variante, diferir esa operación completa.
- El alta inicial mantiene el precio obligatorio y no consulta automatización
  para un ID que todavía no existe. Verifica `/prices` después de recibir el ID.
- Un HTTP 200 no basta: revisar errores/warnings y verificar el precio estándar
  del canal marketplace y su moneda. No comparar contra el precio promocional.
- Conservar `pending_verification` o `mismatch` y reconciliar por lectura en
  operaciones posteriores; no repetir ciegamente el PUT. Un fallo posterior de
  preconsulta no borra el marcador. Un alta sin ID o creación incierta de variante
  requiere revisión: el precio del padre no prueba que se haya creado la variante.
- Mostrar conteos y advertencias en acciones manuales y wizards; almacenar
  resultado estructurado y mensaje funcional en `meli_price_error`, fecha de
  intento/verificación en `meli_price_update`. La plantilla agrega estados de
  sus variantes; la fecha no implica éxito. El lote registra resultados en las
  notificaciones internas existentes, sin enviar mensajes externos.
- Caché de 30 segundos limitada a una operación y separada por compañía/vendedor.
  Deduplicar el mismo ítem en lotes; objetivos contradictorios se rechazan antes
  de escribir. Mantener selección de hasta 80 candidatos por ejecución y rotación
  por último intento. Al recibir 429, detener nuevas consultas/escrituras del
  resto de esa operación y conservar `Retry-After`; no dormir workers.
- Reutilizar NoSDK y snapshots T01, sin cambiar el host. Solo las escrituras
  protegidas deshabilitan reintentos de transporte y redirects que podrían
  repetir un PUT/POST; se restaura el adaptador en `finally`. Las demás llamadas
  conservan su política anterior. El SDK opcional utiliza su fábrica NoSDK
  existente; si no hay transporte observable, se difiere el precio.

## Contratos oficiales

Verificados mediante MCP oficial `mercadolibre-devsite`, documentación `es_ar`,
MLA, durante este trabajo:

- [Automatizaciones de precios](https://developers.mercadolibre.com.ar/es_ar/automatizaciones-de-precios):
  `GET /pricing-automation/items/{id}/automation`, Bearer; ACTIVE/PAUSED,
  `automation_not_found`, 400 y 200 con `item.price.not_modifiable`. Una publicación
  tradicional puede devolver el ID efectivo de catálogo: se conservan ambos IDs
  en el resultado sin modificar el vínculo local.
- [API de precios](https://developers.mercadolibre.com.ar/es_ar/api-de-precios):
  `GET /items/{id}/prices`, `prices[].type/amount/currency_id/conditions`.
  Se elige estándar vigente de `channel_marketplace` o estándar general sin
  restricciones; ambigüedad, moneda incompatible o fecha inválida dejan pendiente.
  La documentación indica que escribir `/prices/standard` todavía no está
  disponible; se mantiene `PUT /items/{id}`.
- [Modificación de publicaciones](https://developers.mercadolibre.com.ar/es_ar/producto-sincroniza-modifica-publicaciones)
  y [rate limit](https://developers.mercadolibre.com.ar/es_ar/rate-limit-error-429)
  complementan el plan aprobado en `docs/acode_meli_18/` del proyecto.

Las consultas son autenticadas con el cliente actual. La consulta de pertenencia
`GET /items/{id}` verifica `seller_id` antes de escribir. Las consultas de stock
puro o título puro no consultan automatización. No se aplica un header de envíos
a estos endpoints. No se invocó ninguna API de cuentas reales para validarlos.

## Archivos y métodos de esta fase

| Archivo | Cambio |
|---|---|
| `models/price_sync_policy.py` (nuevo) | Clasificación de automatización, importes Decimal, extracción de precio estándar, warnings, separación de payloads, caché y conteos. Sin ORM ni IO. |
| `models/price_sync.py` (nuevo) | Extensión de `product.product`: `_meli_execute_item_write`, `_meli_get_price_automation`, `_meli_verify_price_write`, `_meli_record_price_sync_result`, `_meli_price_batch`, snapshots y notificaciones funcionales. |
| `models/__init__.py` | Registro de la extensión ORM. |
| `models/meli_util.py` | `_send_write` y flag optativo `no_retry` en `post/put` y mini; conserva `.json()`, `.rjson` y snapshots. |
| `models/product.py` | Integra política en `product_post_price`, `product_template_post_price`, publicación completa `_product_post/_meli_product_post_impl` y alta de variante desde `product_post_stock`. Comparte contexto y snapshot temprano. `set_meli_price` usa compañía de configuración para filtrar impuestos. |
| `models/product_post.py` | Ambos asistentes comparten operación, usan lote de precios y propagan advertencias. Conserva CRLF original. |
| `models/company.py` | Entrada y lote de precios usan compañía seleccionada, deduplicación, rotación y logs de resultados. Los ajustes de stock previos permanecen intactos. |
| `tests/test_acode_price_sync_policy.py` (nuevo) | Contratos puros, payloads, Decimal, warnings y caché con 10.000 entradas sintéticas. |
| `tests/test_price_sync_orm.py` (nuevo) | Consumidores reales con transporte NoSDK simulado y datos sintéticos. |
| `tests/test_acode_http_transport.py` | Prueba de no-replay y restauración del adaptador en éxito/timeout. |
| `tests/__init__.py` | Registro de pruebas ORM. |
| `tests/_price_upgrade_support.py` (nuevo), `tests/run_s02_orm.py` | Persistencia del marcador incierto a través de `-u`, solo cuando se selecciona `acode_price`. Reutiliza runner desechable existente. |
| `tests/README_ACODE_PRICES.md` (nuevo) | Evidencia y límites de esta entrega. |

Corrección mínima necesaria para probar las ramas reales de variantes:
`_update_row_size_grid_attribute` recibía un payload de actualización sin
`attribute_combinations` desde el publicador de variante única y recorría `False`.
Ahora ausencia/null equivale a ninguna combinación que revisar. Las pruebas del
publicador principal y de variante única alcanzan las escrituras protegidas.
No se rediseñó la gestión de talles.

Los cambios locales anteriores de envíos, reportes, pruebas S04 y el addon
`acode_meli_stock` se preservaron. Esta fase no modificó el addon de stock.

## Ejecución segura y comandos

Desde `new-addons/meli_oerp`, usando el entorno existente (sin instalar paquetes):

```bash
PYTHONPATH=tests ../../.venv/bin/python -B - <<'PY'
import sys, unittest
from _acode_test_support import block_network
with block_network():
    suite = unittest.TestSuite()
    for pattern in ('test_acode_*.py', 'test_*pure.py'):
        suite.addTests(unittest.defaultTestLoader.discover('tests', pattern=pattern))
    result = unittest.TextTestRunner().run(suite)
    sys.exit(not result.wasSuccessful())
PY

ACODE_VALIDATE_UPGRADE=1 ACODE_WITH_SALE_MARGIN=1 \
ACODE_TEST_TAGS='acode_price,acode_settings,acode_s02,acode_s03,acode_s04,meli_K13_lock,meli_26367,meli_K03,meli_26350_envio_costo,meli_K02_envio,meli_K21e1,meli_K15_envio,meli_696_partner,meli_543_carrier,meli_K20,meli_26309,meli_billing_addr,meli_K01,meli_26306,meli_cancel_guarda_entregada,meli_26313,meli_26329' \
../../.venv/bin/python -B tests/run_s02_orm.py

# Desde new-addons/acode_meli_stock:
../../.venv/bin/python -B tests/run_isolated.py
```

El runner crea una BD aleatoria `meli_s02_test_*` desde template0 y la elimina
junto con el filestore temporal. Configuración `/dev/null`, sin cron ni servidor
HTTP. Bloquea requests, DNS y sockets salvo PostgreSQL local puerto 5432; los
transportes permitidos son mocks sintéticos. No es un firewall del SO. No abre
`meli_odoo` ni bases de clientes. Los tests llaman el método del lote con mocks,
no ejecutan el scheduler. Los tokens usados son cadenas sintéticas.

## Resultados comprobados

| Suite final | Aprobadas | Fallidas / errores | Omitidas |
|---|---:|---:|---:|
| Unitarias puras, incluido T01 y política de precios | 179 | 0 / 0 | 0 |
| ORM del conector, instalación | 185 | 0 / 0 | 3 |
| Misma suite ORM, actualización | 185 | 0 / 0 | 3 |
| Regresión `acode_meli_stock`, instalación | 43 | 0 / 0 | 0 |
| Misma suite de stock, actualización | 43 | 0 / 0 | 0 |

Los 185 casos ORM aprobados incluyen **43 específicos de precios** y 142 de
regresión. No se suman las repeticiones de actualización como casos distintos.
Los tres omitidos son los mismos tests upstream `TestStockDiagFull.test_1/2/3`
que requieren el addon opcional del proveedor `meli_oerp_stock` y su campo de
ubicación; no se instalaron ni se sustituyeron sus contratos. El addon ACode
se valida por separado con sus propias 43 pruebas y mantiene Full para V2.

También pasaron `seed` y `verify`: conservación de datos anteriores, bloqueo
real entre cursores, configuración/rutas/reservas de stock y marcador de precio
incierto después de actualizar. Estos asserts no se suman como tests unitarios.
Ambos runners terminaron con código 0 y eliminaron sus bases desechables.

Evidencia local:

- `/tmp/acode_price_pure_final.log`: 179 tests, OK.
- `/tmp/acode_price_complete_final.log`: 188 seleccionados por fase, 0 fallos,
  0 errores, tres omitidos; cuatro fases aprobadas. Base
  `meli_s02_test_d59e435ef5c7` eliminada.
- `/tmp/acode_price_stock_regression.log`: 43 por fase, cuatro fases aprobadas;
  base `meli_s02_test_a96ecce39dfa` eliminada. Esta regresión pasó antes del
  último refuerzo de reconciliación de discrepancias/warnings; ese refuerzo está
  cubierto por la suite final del conector.
- `git -c core.whitespace=cr-at-eol diff --check`: sin errores. Se reconoce CRLF
  existente en `product_post.py`, sin normalizar el archivo entero.

Los ensayos `acode_price_trial*.log` tuvieron fallos durante el desarrollo:
fixtures de duplicación con `copy()` no representaban dos productos válidos,
una expectativa de redirects no coincidía con el transporte previo y las ramas
de variantes exponían el error de combinaciones ausentes descrito arriba.
Se corrigieron y se ejecutaron nuevamente; esos ensayos no se cuentan como
validaciones exitosas. No quedan fallos de tests de precios en la ejecución final.

## Límites y pendientes

- Validación automatizada con contratos sintéticos; falta prueba funcional
  controlada con cuenta de test y revisión visual de notificaciones. No implica
  certificación de todas las modalidades de catálogo/User Products ni del SDK
  opcional real: su ruta se prueba mediante un adaptador sintético.
- El escenario de 10.000 entradas valida la caché/deduplicación pura, no es un
  benchmark ORM de 10.000 productos ni una prueba de carga de Mercado Libre.
- Altas inciertas sin ID, variantes inciertas y discrepancias persistentes se
  dejan para reconciliación operativa. No se agregó una acción que borre estos
  marcadores ni una automatización que fuerce otro envío.
- No existe transacción distribuida entre PostgreSQL y Mercado Libre: caída del
  proceso o rollback total después del envío puede perder el marcador local.
  Se requiere reconciliación tras incidentes; no se afirma entrega exactamente
  una vez ni se implementa una cola transaccional nueva.
- Las reglas pueden cambiar entre preconsulta y escritura. Warnings y verificación
  posterior cubren esa carrera conservadoramente, sin desactivar automatizaciones.
- Las políticas generales de sincronización, listas, fórmulas de precios y reglas
  de impuestos se conservaron. Solo se corrigió la selección de compañía para
  impuestos del cálculo ya existente.
- No se despliega esta entrega en la base de trabajo ni se avanza a Full V2,
  nuevas funciones comerciales o cambios de licencia/versionado.

## Continuación 2026-12-02: acciones de la interfaz

Se agregó `tests/test_price_actions_orm.py`, registrado en `tests/__init__.py`.
Reutiliza los fixtures y NoSDK sintético de la suite de precios; invoca realmente
`web.controllers.dataset.DataSet.call_button`, `call_kw` y `clean_action` con
`MockRequest`. Verifica el contrato que recibe el cliente web, sin abrir un
servidor HTTP y sin sustituir los métodos de publicación por respuestas fijas.

Trece casos nuevos:

- Botón de precio: éxito, regla activa, regla pausada, autenticación fallida,
  HTTP 200 con warning y timeout. Verifica tipo de notificación, texto, persistencia
  en pantalla solicitada por `sticky` y serialización JSON sin tokens u objetos ORM.
- Ambos asistentes de precio y ambos asistentes de publicación completa:
  advertencias propagadas; publicación completa conserva otros atributos y omite
  el precio cuando hay automatización.
- Resolución de vistas finales, acciones y botones de producto/asistentes.
- Botón utilizado por un responsable de Ventas sin modo superusuario.
- Selección vacía del asistente: mensaje explícito y ninguna consulta remota.

Comando ejecutado desde el addon:

```bash
ACODE_WITH_SALE_MARGIN=1 \
ACODE_TEST_TAGS='acode_price_actions,acode_settings' \
../../.venv/bin/python -B tests/run_s02_orm.py
```

Resultado: **20 aprobadas, 0 fallidas, 0 errores, 0 omitidas** (13 nuevas y 7
regresiones de configuración/navegación). Log:
`/tmp/acode_price_actions_dec02_trial2.log`. Código de salida 0; BD desechable
`meli_s02_test_2ec0b0555f22` eliminada. No se repitieron las suites completas
anteriores porque no cambió código productivo.

El primer intento (`/tmp/acode_price_actions_dec02.log`) registró diez errores
al construir `MockRequest`: ese auxiliar de Odoo esperaba el puerto del servidor
HTTP, desactivado intencionalmente por el runner. Se sustituyó exclusivamente
`HttpCase.http_port` por cero dentro del auxiliar de prueba, manteniendo el
servidor desactivado. La ejecución posterior es la que acredita los resultados.

**La validación visual sigue pendiente.** El intento de conectar el navegador
respondió `The browser access host is unavailable`, sin navegadores disponibles.
No se inspeccionaron pantallas ni se ejecutó Owl; estas pruebas del controlador
no acreditan apariencia visual o comportamiento del navegador. La prueba con
cuenta de test de Mercado Libre también sigue pendiente. No se abrió `meli_odoo`,
no se usaron tokens reales y no se cambió lógica, manifest, rama ni commits.
