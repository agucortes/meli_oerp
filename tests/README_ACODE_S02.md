# S02 — consultas de envíos y asociaciones con órdenes

**Actualización 2026-11-27:** corregido el bloqueo de settings. Instalación completa, incluida la vista, y 62 tests ORM aprobados sin exclusiones de XML. Ver la sección final; los resultados del 2026-11-26 se conservan como antecedentes.

Fecha de trabajo: 2026-11-26, Argentina. Base: rama `18.0`, HEAD `219159761b12c6f6ab2813b6ca9399e427a4ede8`.

## Alcance y conservación

Se implementa S02 sobre T01/S01 existentes. No se modificó el transporte T01, manifest, autoría, licencia, core de Odoo, otros addons ni documentos del repositorio contenedor. No se hicieron commits ni cambios de rama. El manifest conserva versión `18.0.26.376.1`, ambos autores, maintainer ACode y la habilitación previa de settings.

Hashes SHA256 al inicio y al cierre para comprobar conservación:

- `__manifest__.py`: `41a0b556e1bb812b21d2be60fb215e10b3b9affc8aa22a16a5cc936ef82566ae`.
- `models/meli_util.py`: `bddc27f27b9bd7e393f1c0ce5e4b72e5562edd12e68dabaabdd995fe6538f391`.

No se reindexó ccc: su índice/configuración están fuera del directorio autorizado. Se usaron búsquedas dirigidas con rg y lectura de código. No se emplearon agentes adicionales.

## Código implementado

| Archivo / métodos | Cambio |
|---|---|
| `models/shipment.py`: `_meli_get_shipment_resource` | Wrapper GET del cliente existente. Copia headers, captura snapshot T01 inmediatamente y admite caché explícita de una sola operación, separada por instancia de cliente, shipment y recurso. No cambia host, retries ni sesión. Clientes sin snapshot se rechazan antes de llamar a red. |
| `_meli_shipment_resource_json` | Requiere HTTP 200, JSON válido y ausencia de error de transporte/API. 204 es ausencia explícita, no lista vacía; 401/403/404/429/5xx/timeout no se convierten en datos. Diagnóstico sin cuerpo ni tokens. |
| `_meli_shipment_receiver` | Reutiliza S01 para la lectura temprana; valida seller si origin lo proporciona, logística conocida y dirección utilizable. No crea contactos ni usa formato remoto antiguo. |
| `_meli_shipment_bundle` | Obtiene shipment, orders, items, history y costs. Solo solicita lead_time separado si falta el objeto embebido; SLA es opcional, previo al despacho, excluye Full/cancelados/desconocidos. Todos usan wrapper y snapshots. |
| `_meli_passive_shipment` | Productor local explícito PASIVA con órdenes/líneas reales de la misma compañía/envío. Sin HTTP, dirección ficticia ni asociación por primera línea. No habilita fallback remoto legacy. |
| `_meli_resolve_shipment_orders` | Resuelve por orden + compañía, y cuenta cuando existe el campo. Comprueba seller remoto y local, shipping_id, pack conocido, identidad y cantidad de cada línea. Exige todas las líneas de cada orden representada. |
| `fetch_shipment`, `_meli_fetch_shipment` | Savepoint para revertir asociaciones ambiguas; conserva guard de Moldeo, suma clave de lock por shipment para packs nulos. Reemplaza el bloque de parsing antiguo por S01 y helpers; mantiene el bloque comercial restante. No arma ventas con órdenes incompletas. |
| `update_item` | Clave exacta shipment/orden/item/variante. Null persiste como False, nunca string `None`; repara exclusivamente la codificación nula antigua cuando la coincidencia es inequívoca. Guarda referencia completa, requested_quantity y evidencia `/items` en `data` JSON. |
| `_meli_shipment_sale_line` y bucle del pack | Procesa todas las líneas de todas las órdenes. No colapsa dos órdenes del mismo producto: guarda `sale_line_id` en el JSON existente de shipment.item, comprueba pertenencia al pedido/compañía/ítem/variante. No agrega campos/tablas ni modifica cálculo de precio/descuento. Vínculos legacy ambiguos quedan pendientes. |
| `_meli_resync_status_vals` | Estado del recurso principal y fechas del historial S01; jamás usa el último evento como estado actual. Conserva datos ausentes y la fecha anterior si un historial truncado ofrece una transición posterior. No infiere devolución ni visita. Logística desconocida falla de forma segura. |
| `models/orders.py`: `orders_update_order_json` | Lectura temprana mediante el wrapper/S01; caché local pasada a fetch_shipment. Valida seller y compañía, acota búsquedas y propaga resultado pendiente. No crea otro parser. |
| `_meli_cancel_fetch`, `_meli_cancel_context` | Shipment e historia validados antes de formar la estructura interna de la política existente. Error, logística desconocida o contexto incompleto impiden confirmar. Varios shipments en una venta requieren revisión; no se toma el primero como representativo. |

Extensión pequeña de S01: `associate_shipment_items` valida identidad y suma de cantidades entre `/orders` y `/items`; `shipment_actionable` restringe acciones a logística/dirección/estado reconocidos. Se conservan las funciones anteriores sin reescribirlas.

Ajustes imprescindibles a consumidores, sin implementar S03:

- `partner_delivery_id` no procesa una dirección sin calle; `orders.city` tolera ciudad sin nombre.
- `_update_sale_order_shipping_info` recibe contexto desde S02 para no borrar dirección/ciudad/teléfono por ausencia de datos. Mantiene locks manuales y sus reglas económicas.
- `_meli_pack_receiver_cost` limita su lectura del costo previo a compañía y seller. Se conserva la política económica existente, incluida su consulta de lectura a MP en ejecución normal; en tests se bloquea/mockea esa red.

## Contrato y decisiones

Verificado mediante MCP oficial `mercadolibre-devsite`, página [Envíos](https://developers.mercadolibre.com.ar/es_ar/envios), consultada 2026-11-26. No se consultaron cuentas reales.

| GET | Headers / interpretación |
|---|---|
| `/shipments/{id}` | Bearer + `x-format-new: true`; destination/origin/logistic/source/lead_time mediante S01. |
| `/shipments/{id}/orders` | Además `X-New-Domain: true`; fuente única de order_id, pack_id, item_id, variation_id, user_product_id, seller_id y requested_quantity. |
| `/shipments/{id}/items` | Bearer + formato nuevo; descripción y evidencia de cantidad por item/variante, sin requerir order_id. |
| `/shipments/{id}/history` | Lista de eventos ordenada por S01. No se infiere date_returned. |
| `/shipments/{id}/costs` | Ausencia/fallo/costo no numérico impide completar fetch; nunca se transforma en costo cero. Cero explícito sigue siendo válido. |
| `/shipments/{id}/lead_time` | Consulta solo si falta el objeto principal; se vuelve a pasar por S01. |
| `/shipments/{id}/sla` | Opcional; una falla no borra fecha confirmada. No se consulta en Full ni cancelados, conforme a la documentación. |

No se agrega el header a publicaciones/OAuth. Los headers recibidos por el caller no se mutan. El wrapper no introduce nuevos reintentos; conserva el transporte y sus límites existentes, incluido Retry-After en snapshot.

`pack_id` no es obligatorio por inferencia del tipo documentado. Ausente/null no impide asociar una orden inequívoca. No se infiere sender_id si falta origin; para validar shipment.item se pasa el vendedor comprobado en `/orders`.

La unión de `/items` comprueba que la suma de cantidades por item/variante coincide con `/orders`, sin asignar filas por posición. Conserva cada cantidad de orden en su asociación; no suma duplicados idénticos ni confunde variante nula con cualquiera.

Las búsquedas existentes resuelven órdenes ya importadas. Una orden todavía ausente deja el fetch pendiente para los mecanismos existentes de importación/reintento; no se incorpora import recursivo, scheduler nuevo ni otro camino de creación que eluda los locks. Dos órdenes del mismo pack, varias líneas por orden y dos órdenes del mismo producto tienen pruebas ORM.

Casos deliberadamente diferidos, con motivo explícito:

- 204, lista vacía, datos inválidos, seller distinto, órdenes/líneas faltantes o ambiguas.
- Packs divididos que ya tienen otra shipping_id o solo parte de la cantidad de una orden. No se contabiliza una venta parcial como completa.
- Varios pack_id conocidos diferentes dentro de un mismo shipment: se conservan asociaciones verificadas, pero no se combinan las ventas de packs distintos.
- Cambio del conjunto de miembros de una venta ya vinculada: se conserva la venta previa, sin crear otra por cambiar la cadena de IDs.
- Vínculo legacy de varias líneas del mismo producto sin identificación de la orden: requiere revisión; no se elige la primera coincidencia.
- Origen sin seller confirmado en una resincronización de estado: se difiere; no se afirma propiedad sin evidencia suficiente.
- Logística/dirección/estado desconocidos o insumos comerciales incompletos: no se ejecutan acciones comerciales/logísticas. El snapshot válido puede conservarse, devolviendo `shipment_pending`.

No hay campo nuevo de sincronización: el retorno `error`/`shipment_pending` y el log funcional permiten al consumidor conservar el estado pendiente. No se cambia globalmente la política de notificaciones.

## Pruebas y reproducción

Baseline T01/S01 reejecutado antes de cambios: 55 aprobados, 0 fallos, 0 errores, 0 omitidos. Python 3.12.16, requests 2.31.0 y core Odoo 18 local. No se instalaron paquetes Python ni se descargaron dependencias.

Desde la carpeta del addon, suite sin BD con bloqueo de red durante discovery y ejecución:

```sh
PYTHONPATH=tests ../../.venv/bin/python -B - <<'PY'
import sys, unittest
from _acode_test_support import block_network
with block_network():
    suite = unittest.TestSuite()
    for pattern in ('test_acode_*.py', 'test_*pure.py'):
        suite.addTests(unittest.defaultTestLoader.discover('tests', pattern=pattern))
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    sys.exit(not result.wasSuccessful())
PY
```

Comprende T01/S01, wrapper/headers/snapshots/errores/joins S02, y regresiones puras existentes de direcciones, facturación, cancelación y costos. Compila los métodos productivos para las pruebas sin ORM; no afirma registro completo de modelos.

Runner ORM:

```sh
ACODE_SKIP_SETTINGS_VIEW=1 ACODE_WITH_SALE_MARGIN=1 \
ACODE_TEST_TAGS='acode_s02,meli_K13_lock,meli_26367,meli_K03,meli_26350_envio_costo,meli_K02_envio,meli_K21e1,meli_K15_envio,meli_696_partner' \
../../.venv/bin/python -B tests/run_s02_orm.py
```

El runner crea una base única `meli_s02_test_<uuid>` a partir de template0 y la elimina al finalizar, con filestore temporal exclusivo. Solo lee los datos de conexión PostgreSQL local del archivo de workspace; Odoo arranca con `/dev/null` como configuración, addons locales, sin demos, crons ni servidor HTTP. El test mode de Odoo intentaría arrancar HTTP incluso con `--no-http`: el runner lo desactiva en memoria. Requests, DNS y sockets externos están bloqueados; solo PostgreSQL local está permitido. Los tokens son sintéticos. No se abre `meli_odoo`, ni otra BD de aplicación existente.

`ACODE_WITH_SALE_MARGIN=1` instala únicamente el addon ya disponible en el core local dentro de la BD desechable para probar purchase_price; no instala software del sistema ni modifica ese addon.

### Bloqueo previo de instalación

La ejecución sin excepción de vista falló antes de correr tests: `views/res_config_settings.xml:3`, campo `mercadolibre_client_id` inexistente en `res.config.settings`. Esa vista estaba habilitada en el manifest antes de T01/S01. Se conserva intacta. `ACODE_SKIP_SETTINGS_VIEW=1` omite exactamente ese XML **solo en el cargador en memoria del runner**. No altera el manifest ni la vista en disco. Por ello las pruebas ORM no certifican instalación limpia ni upgrade del artefacto completo.

El setup upstream de `test_26367_pack_split_gemela_legacy.py` asignaba `mercadolibre_invoice_cancel_mode`, ausente en Community local. Se condicionó esa asignación a la existencia del campo; la política productiva ya usa el fallback `manual`. No se cambió su política ni sus asserts.

La primera regresión nueva detectó un mock que no incluía `include_attributes=all`; se corrigió la ruta simulada. La primera ejecución de costos omitió cuatro casos por falta de sale_margin; la ejecución final con el addon local cubre esa limitación. Esos intentos no se presentan como aprobaciones.

### Resultado final

| Suite final | Ejecutados | Aprobados | Fallos | Errores | Omitidos |
|---|---:|---:|---:|---:|---:|
| Sin BD: T01/S01/S02 + regresiones puras | 161 | 161 | 0 | 0 | 0 |
| ORM: S02 + regresiones focalizadas | 60 | 60 | 0 | 0 | 0 |
| Total de casos de ambas suites | 221 | 221 | 0 | 0 | 0 |

Desglose sin BD: 55 T01/S01 (el test del consumidor cancelaciones se adapta a la nueva política S02), 9 wrapper/joins S02 y 97 regresiones puras existentes. Desglose ORM: 23 casos S02 y 37 regresiones existentes. Los mensajes de errores HTTP/timeout son respuestas sintéticas intencionales.

Última ejecución ORM: `meli_s02_test_a3d7841bc68f`, 60 post-tests, 9,69 s de tests (no incluye instalación), 26.850 consultas. El runner confirmó `Dropped disposable database: meli_s02_test_a3d7841bc68f`. Ningún directorio temporal `.s02-orm-*` quedó en tests. El log reproducible se conserva localmente en `tests/s02_orm_final.log` (ignorado por Git). El resumen usa `odoo.tests.result`, no el contador de estadísticas que incluye otros eventos.

`git diff --check`, compilación Python 3.12 sin bytecode y hashes de conservación: aprobados. La instalación sin exclusión de XML sigue **fallida/pediente**, separada de las suites aprobadas. No se ejecutó upgrade desde una BD de baseline ni aceptación con API real.

## Archivos y estado Git al cierre

Modificados durante S02:

- `models/shipment.py` y `models/orders.py`.
- `models/shipment_contract.py`: agregado de dos funciones puras; el archivo ya existía sin seguimiento por S01.
- `tests/__init__.py`: registro de la suite ORM nueva.
- `tests/test_acode_http_transport.py`: ajuste del test consumidor de cancelación por su nuevo comportamiento; ya existía sin seguimiento por T01.
- `tests/test_26367_pack_split_gemela_legacy.py`: compatibilidad del setup con campo opcional ausente.

Creados durante S02:

- `tests/test_acode_shipment_resources.py`.
- `tests/test_s02_shipment_orm.py`.
- `tests/run_s02_orm.py`.
- `tests/README_ACODE_S02.md`.

Conservados sin cambios de esta etapa: manifest, meli_util, tests S01, soporte de bloqueo, fixtures previos y documentación T01/S01. Git continúa en rama `18.0` y HEAD `219159761b12c6f6ab2813b6ca9399e427a4ede8`; los cambios anteriores siguen sin commit. En el repositorio contenedor permanecen `.codex` modificado y `docs/acode_meli_18/` sin seguimiento, como al inicio.

## Límites de aceptación y S03

Implementado no equivale a compatibilidad certificada con cuentas reales. Los fixtures nuevos son sintéticos basados en la documentación oficial. No se realizaron llamadas reales a Mercado Libre/Mercado Pago, escrituras API ni pruebas con tokens de producción.

No se implementaron precios, nueva estrategia de partners/facturación, conciliación, nuevos modelos ni reglas económicas. Quedan para S03 la integración completa y aceptación de contactos, flete/costos incompletos, pickings y facturas; los ajustes mínimos preventivos están enumerados arriba. El backend opcional SDK sin snapshot se rechaza; esta etapa usa NoSDK como pidió el alcance. Resolver la vista de settings y validar instalación/upgrade requieren trabajo separado.

Los campos económicos legacy que el contrato nuevo no informa no reciben valores fabricados. Al ser Float en el modelo existente, un registro nuevo puede mostrarlos con su default de Odoo; ese default no constituye un costo confirmado. Resolver esa presentación y su uso económico pertenece a S03.

## Corrección posterior: instalación de ajustes — 2026-11-27

Autorización: corregir la incompatibilidad preexistente que impedía instalar el módulo completo. No se avanzó a S03 ni a precios.

Causas verificadas:

1. `models/__init__.py` tenía comentada la importación de `res_config_settings`, aunque la vista estaba habilitada en el manifest.
2. Al registrar ese modelo, su campo `mercadolibre_sending_message_to_customer` apuntaba a un campo inexistente en res.company. No tiene consumidores activos en el módulo; la definición en company.py está comentada.

Corrección mínima:

- Activar la importación de `models/res_config_settings.py`.
- Retirar exclusivamente el campo related obsoleto y su setting XML. No se agregó un interruptor sin funcionalidad.
- Conservar los campos de credenciales y meli_api_url relacionados con la compañía seleccionada.
- Eliminar del runner la excepción `ACODE_SKIP_SETTINGS_VIEW`: ya no puede omitir ese XML.
- Registrar `tests/test_settings_orm.py`, con pruebas de persistencia por compañía y carga de vista/enmascaramiento de secretos.

Se conservaron el manifest, los cambios T01/S01/S02 y todos los datos existentes. No se cambió la rama ni se hicieron commits.

Comando ejecutado, desde el addon:

```sh
ACODE_WITH_SALE_MARGIN=1 \
ACODE_TEST_TAGS='acode_settings,acode_s02,meli_K13_lock,meli_26367,meli_K03,meli_26350_envio_costo,meli_K02_envio,meli_K21e1,meli_K15_envio,meli_696_partner' \
../../.venv/bin/python -B tests/run_s02_orm.py > tests/acode_settings_install.log 2>&1
```

Resultado: **instalación completa correcta; 62 aprobados, 0 fallos, 0 errores, 0 omitidos**. Incluye los 60 casos ORM de la validación anterior y dos nuevos de settings. Se cargó `views/res_config_settings.xml` mediante el cargador normal. Duración de tests: 10,89 s; 27.414 consultas. No se repitió la suite pura porque el cambio afecta al registro ORM y la vista, cubiertos por esta ejecución.

BD desechable `meli_s02_test_874b71c002d6`, eliminada al terminar. Sin HTTP externo, servidor HTTP, crons ni credenciales reales de Mercado Libre. No se modificó `meli_odoo` ni ninguna otra BD de aplicación existente. Log local: `tests/acode_settings_install.log` (ignorado por Git).

El bloqueo de instalación descrito en las secciones anteriores queda **resuelto**; aquellas omisiones pertenecen a ejecuciones históricas. Continúan pendientes el upgrade desde una BD con datos previos y la aceptación funcional de las siguientes fases. Esta corrección no afirma compatibilidad real con todas las modalidades de Mercado Libre.
