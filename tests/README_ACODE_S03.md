# S03 — Integración de envíos con los consumidores de Odoo

Actualización posterior: [validación S04 del 2026-12-01](README_ACODE_S04.md).
Ese informe registra la instalación/actualización, reporte HTML y conexiones
independientes ya comprobados, y los pendientes actuales. Los resultados y
límites que siguen corresponden a la revisión histórica del 2026-11-27.

Fecha de revisión: 2026-11-27. Rama: `18.0`.
HEAD al retomar: `cf0bb76248d7637c57a8afce82ec5340d6569e96`.
Versión del manifest: `18.0.26.376.1`. Runtime: Odoo Community 18.0 local,
Python del entorno `.venv` del proyecto.

## Estado y alcance

La implementación de S03 ya estaba incorporada al HEAD indicado. Se revisó y se
volvió a ejecutar su validación después de la actualización local de Odoo/Owl;
no se reescribieron T01, S01, S02 ni los consumidores ya implementados.
En esta reanudación se agrega este informe. Se preservan los cambios locales
previos de navegación, ajustes e iconos. No se cambian `web_responsive`, el core,
el manifest, versiones, licencias o autoría durante esta reanudación.

## Implementación revisada

| Archivo | Métodos / función | Comportamiento S03 |
|---|---|---|
| `models/shipment_contract.py` | `normalize_shipment_costs` | Valida cantidades y estructura; distingue cero explícito de ausencia/null/error. Valida comprador cuando se identifica y selecciona sender por vendedor, no por posición. No convierte su importe en cargo de pagos. |
| `models/shipment.py` | `_meli_shipment_bundle`, `_meli_fetch_shipment` | Separa recursos operativos de económicos. Ante costos fallidos, conserva importes anteriores y deja pendiente el procesamiento económico; permite guardar tracking confirmado para una venta existente. No crea una venta nueva con costos desconocidos. |
| `models/shipment.py` | `_meli_pack_receiver_cost(strict=True)` | Si no puede determinar el cobro con la política existente, devuelve ausencia y difiere la parte económica; no aplica el fallback histórico como si fuera evidencia nueva. |
| `models/shipment.py` | `_meli_sync_delivery_partner`, `partner_delivery_id` | Usa el receptor normalizado, evita contactos vacíos, conserva datos ausentes y enriquece contactos automáticos existentes. Respeta compañías, bloqueos de venta y edición manual. No actualiza el contacto fiscal por esta vía. |
| `models/res_partner.py` | `_handle_first_contact_creation` | Únicamente al crear la entrega ML con contexto explícito, evita que Odoo copie automáticamente esa primera dirección al contacto principal vacío. Mantiene sincronización comercial y comportamiento normal para otros contactos. |
| `models/shipment.py` | `_update_sale_order_shipping_info`, `_meli_sync_picking_tracking`, `write` | Tracking independiente de transportista/costos, también con venta bloqueada. Solo pickings salientes de la misma compañía, excluyendo cancelados. Conserva las reglas económicas y de facturación existentes. |
| `models/orders.py` | `_meli_receiver_from_shipment`, `_meli_apply_shipment_refresh` | Sin dirección útil devuelve ausencia; el refresco validado de shipment habilita la propagación de tracking al picking. La lectura temprana sigue reutilizando S02/S01. |
| `models/shipment.py`, `views/shipment_view.xml` | Campos `order_cost`, `base_cost` | Identificados como históricos sin equivalencia confirmada en el contrato nuevo; no se rellenan con `gross_amount` ni `declared_value`. |

Se mantienen los endpoints, snapshots y headers centralizados de S02.
El contrato de referencia está documentado en el plan y se consultó en la etapa
inicial mediante el MCP oficial: [Envíos de Mercado Libre](https://developers.mercadolibre.com.ar/es_ar/envios).
`receiver.cost`, costos de senders y cargos en pagos son conceptos distintos.
La política de cobro de Moldeo no se rediseña en S03.

Los campos Float de un shipment recién creado pueden conservar su defecto ORM;
eso no constituye confirmación de costo cero. El resultado pendiente impide usar
ese defecto para construir una venta como si estuviera económicamente completa.

## Pruebas y comandos

Desde `new-addons/meli_oerp`:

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

ACODE_WITH_SALE_MARGIN=1 \
ACODE_TEST_TAGS='acode_settings,acode_s02,acode_s03,meli_K13_lock,meli_26367,meli_K03,meli_26350_envio_costo,meli_K02_envio,meli_K21e1,meli_K15_envio,meli_696_partner,meli_543_carrier,meli_K20,meli_26309,meli_billing_addr' \
../../.venv/bin/python -B tests/run_s02_orm.py > tests/acode_s03_resume_orm.log 2>&1
```

La suite S03 contiene 17 pruebas ORM en `test_s03_shipment_orm.py`, que usan los
consumidores reales de ventas, contactos y pickings, y 10 pruebas puras de costos
en `test_acode_shipment_costs.py`. Se reutilizan fixtures sintéticos de S01/S02.
Las regresiones abarcan import locks, packs divididos, direcciones manuales,
direcciones fiscales, flete facturado, costos, transportistas y multiempresa.

La ejecución ORM instala el módulo completo en una base nueva con filestore
temporal. Solo permite conexiones al PostgreSQL local; bloquea HTTP y sockets
externos, desactiva cron y servidor HTTP, y elimina la base al finalizar.
No consulta tokens reales ni abre bases existentes como `meli_odoo`.

Resultado de la revalidación ejecutada:

| Suite | Aprobadas | Fallidas | Errores | Omitidas |
|---|---:|---:|---:|---:|
| Unitarias puras, T01/S01/S02 y costos S03 | 171 | 0 | 0 | 0 |
| ORM S02/S03, regresiones y ajustes actuales | 109 | 0 | 0 | 0 |
| Total | 280 | 0 | 0 | 0 |

El runner terminó con código 0 y confirmó la eliminación de
`meli_s02_test_7b30c4371251`. Evidencia ORM: `tests/acode_s03_resume_orm.log`.
Las 109 pruebas incluyen las 5 pruebas de navegación agregadas después de la
ejecución anterior de 104. No se contabiliza como resultado actual el log anterior.

## Límites de la validación y pendientes

- S04 sigue pendiente: validación integral y actualización sobre una copia
  desechable representativa, revisión funcional y puerta de aceptación final.
- Las modalidades estándar, Flex y Full se prueban con fixtures sintéticos;
  esto no certifica todas las respuestas posibles de cuentas reales.
- El test de `_meli_apply_shipment_refresh` mantiene SQL y escrituras reales,
  pero sustituye la apertura del cursor para usar el rollback de TransactionCase.
  No certifica concurrencia entre los dos cursores de ese método.
- Se mantiene pendiente A01: los helpers de reporte de factura usan `origin`;
  no se promete que ese reporte esté validado ni se modifica facturación aquí.
- No se agregan equivalencias para descuentos o campos económicos retirados.
  Tampoco se optimiza en esta tarea la frecuencia de lectura de `/history`.
- Sin cambios de precios automatizados, sin commits y sin inicio de S04.
