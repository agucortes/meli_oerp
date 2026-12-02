# S04 — Validación integral de envíos

Fecha: 2026-12-01. Rama: `18.0`. HEAD de inicio y cierre (sin commits):
`c8e6c64070d34820a37aadddc0c1d99200942076`.
Manifest conservado: `18.0.26.376.1`. Python: `3.12.16`.
Core Odoo 18 local: `e43b6e832a0f460970f3c41a004690145a92ab62` (sin modificar).
El addon estaba limpio al iniciar esta reanudación; las implementaciones previas
T01/S01/S02/S03 y parte de S04 ya estaban incorporadas en HEAD.

## Resultado y alcance

La validación automatizada del conector base pasa, incluida instalación y
actualización en una BD desechable. Quedan tres pruebas de diagnóstico de stock
dependientes del addon opcional `meli_oerp_stock` y la revisión visual/PDF
descrita al final. No se certifican modalidades con cuentas reales.

Se reutilizaron `test_s04_shipment_flow.py`, `run_s02_orm.py` y
`_s04_upgrade_support.py`, ya presentes. No se reimplementaron los normalizadores
ni el transporte. Los helpers de factura `_get_meli_shipment` y `_get_shipment`
también estaban incorporados en HEAD: esta ejecución valida su selección por
líneas de venta, fallback inequívoco por `invoice_origin` y compañía, y ausencia
de shipment. No cambia cálculos ni asientos de facturación.

## Correcciones necesarias para cerrar los fallos anteriores

| Archivo | Cambio y comprobación |
|---|---|
| `models/orders.py` | `orders_update_order_json` consulta las asociaciones mediante S02 y `normalize_shipment_orders` antes de crear/actualizar la venta. Un shipment con varias órdenes usa el circuito pack aunque falte el tag `pack_order`. Conserva el tag cuando existe. Una asociación incompleta, inválida o contradictoria deja pendiente el procesamiento; no fusiona ni borra ventas anteriores. Reutiliza la caché por operación. |
| `report/report_invoice_shipment_view.xml` | Sustituye el `to_text` no disponible en el contexto QWeb por `image_data_uri`, provisto por Odoo 18. No crea una imagen si falta la etiqueta. |
| `tests/test_s04_shipment_flow.py` | Añade el caso de pack con tag y verifica las ramas del reporte con/sin imagen mediante un PNG sintético de un píxel. Conserva el caso sin tag que detectó la venta parcial. |
| `tests/test_26306_full_return_legacy.py` | Condiciona el setup del campo opcional `mercadolibre_invoice_cancel_mode` a su existencia, igual que la regresión de packs previa. Community usa el fallback productivo `manual`. No se modifican los siete tests ni sus asserts ni la política de cancelación. |

El origen de asociaciones sigue siendo `/shipments/{id}/orders`, no `/items`
ni la presencia de un tag de la orden. Se conserva `pack_id` nullable; no se
afirma que Mercado Libre haya eliminado `pack_order`.
Referencias: [Envíos](https://developers.mercadolibre.com.ar/es_ar/envios) y
[Gestión de ventas](https://developers.mercadolibre.com.ar/es_ar/gestiona-ventas),
esta última consultada por MCP durante la reanudación. No se agregan endpoints,
writes remotos, campos ni nuevas reglas económicas.

## Cobertura ejecutada

- Nueve tests S04: orden real simulada → importador → shipment → venta → picking
  → factura publicada, para estándar, Flex y Full; tracking posterior con venta
  bloqueada y dirección manual; reporte HTML y sus relaciones; packs con y sin
  tag, espera de la segunda orden, mismo ítem en dos órdenes con cantidades
  diferentes y reimportación sin duplicados. Full no pide SLA y no habilita etiqueta.
- Regresiones T01/S01/S02/S03: snapshots y headers, contratos, errores parciales,
  costos, contactos y fiscalidad, multiempresa, import locks, packs divididos,
  flete facturado, cancelaciones/devoluciones y navegación/lista de precios.
- Instalación y `-u meli_oerp` en procesos separados. Entre ambas se persisten
  datos sintéticos con dirección manual, importes históricos, relaciones, líneas
  y lista de precios; se simula la ubicación anterior del menú. Después de
  actualizar se comparan snapshots y se verifica la nueva navegación.
- Bloqueo real PostgreSQL desde otra conexión: el refresco debe diferirse con
  lock y persistir tracking en shipment/picking al liberar el lock; una tercera
  conexión comprueba datos confirmados. No se sustituye la apertura de cursor.
- Sanitización: tres tests de secretos y dos de roles de reclamos, seleccionados
  por el mismo tag upstream `meli_26329`.

## Resultados comprobados

| Ejecución final | Aprobadas | Fallidas | Errores | Omitidas |
|---|---:|---:|---:|---:|
| Unitarias puras | 171 | 0 | 0 | 0 |
| ORM, fase instalación | 137 | 0 | 0 | 3 |
| Misma suite ORM, fase actualización | 137 | 0 | 0 | 3 |
| Regresión adicional `meli_26329` | 5 | 0 | 0 | 0 |

Son **313 casos distintos aprobados**; la repetición de 137 en actualización
no se suma como cobertura distinta. Los tres casos omitidos son los mismos en
ambas fases. `seed` y `verify` también terminaron con código 0; sus asserts de
persistencia/concurrencia no se cuentan como tests unitarios adicionales.

Evidencia local (logs ignorados por Git):

- `tests/acode_s04_pure_dec01.log`: 171 tests, OK.
- `tests/acode_s04_complete_final_dec01.log`: 140 seleccionados por fase,
  0 fallos/errores, tres `skipped`; cuatro fases aprobadas y eliminación de
  `meli_s02_test_04fa93683f53`.
- `tests/acode_s04_secrets_dec01.log`: cinco tests aprobados y eliminación de
  `meli_s02_test_5676d67ff6c5`.

El intento anterior `acode_s04_complete_dec01.log` registró un error en
`setUpClass` de devoluciones Full por el campo opcional ausente; no fue una
ejecución aprobada. Se corrigió el setup y se repitió el ciclo completo.
El ensayo focalizado anterior de ocho tests por fase tampoco sustituye los
resultados finales de la tabla.

## Comandos reproducibles

Desde `new-addons/meli_oerp`, con el entorno local ya preparado:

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
ACODE_TEST_TAGS='acode_settings,acode_s02,acode_s03,acode_s04,meli_K13_lock,meli_26367,meli_K03,meli_26350_envio_costo,meli_K02_envio,meli_K21e1,meli_K15_envio,meli_696_partner,meli_543_carrier,meli_K20,meli_26309,meli_billing_addr,meli_K01,meli_26306,meli_cancel_guarda_entregada,meli_26313' \
../../.venv/bin/python -B tests/run_s02_orm.py > tests/acode_s04_complete_final_dec01.log 2>&1

ACODE_TEST_TAGS='meli_26329' \
../../.venv/bin/python -B tests/run_s02_orm.py > tests/acode_s04_secrets_dec01.log 2>&1
```

El runner solo lee las claves de conexión PostgreSQL del archivo local para
crear una BD aleatoria `meli_s02_test_*` desde `template0`. Odoo arranca con
`--config=/dev/null`, filestore temporal, sin cron ni servidor HTTP. Los guards
Python bloquean `requests`, DNS y sockets salvo PostgreSQL local puerto 5432;
los transportes esperados son mocks estrictos. No se ejecutan clientes externos
ni renderizadores PDF como subprocesos. Esto no constituye un firewall del SO.
El runner elimina su BD y filestore al terminar; no abre `meli_odoo` ni bases de
clientes. No se utilizaron tokens reales ni se instalaron paquetes.

## Pendientes y límites

1. `TestStockDiagFull.test_1_stock_solo_en_full_no_reactiva`,
   `test_2_no_anota_reactivada_si_ml_sigue_pausada` y
   `test_3_reactiva_cuando_ml_la_activa` se omiten porque falta
   `mercadolibre_stock_location_to_post`, aportado por `meli_oerp_stock`.
   No se instala ni se modifica ese addon fuera del alcance. Las siete pruebas
   de devoluciones Full sí pasan, al igual que el flujo Full S04.
2. Se renderizó QWeb HTML con y sin etiqueta sintética. Quedan revisión visual
   en navegador, salida PDF/impresión y conversión de etiquetas PDF; el entorno
   informa `pdf2image` ausente. No se instaló esa dependencia.
3. La actualización parte de datos sintéticos en la versión actual, con algunos
   estados históricos representados. No demuestra migración desde todos los
   commits upstream ni desde una copia anonimizada de una instalación real.
4. Las ventas parciales ya existentes con asociaciones incompatibles se difieren;
   no se reparan ni se fusionan automáticamente. Requieren revisión específica.
5. No se consultaron cuentas reales. Estos resultados validan código y contratos
   simulados; no certifican respuestas de todas las modalidades en producción.

Los pendientes históricos de S03 sobre el helper de factura y el cursor de
refresco quedan cubiertos en el alcance automatizado indicado arriba. Se
detiene aquí el desarrollo: sin automatización de precios, cambios de manifest,
licencia, core, `web_responsive`, ramas o commits.
