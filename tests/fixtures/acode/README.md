# Fixtures sintéticos — T01 y S01

Fuente: [Envíos, documentación oficial](https://developers.mercadolibre.com.ar/es_ar/envios), consultada mediante `mercadolibre-devsite` el 2026-11-26. Base de diseño: `docs/acode_meli_18/01_ENVÍOS.md` y `05_TESTS_Y_VALIDACION.md` del repositorio contenedor.

Los tres JSON seleccionan campos del contrato y sustituyen todos los identificadores, destinatarios, direcciones y tracking por datos de prueba. No son capturas de cuentas ni demuestran disponibilidad de una modalidad en producción. No deben enviarse a la API.

| Fixture | Recurso modelado | Verificación |
|---|---|---|
| `shipment.json` | GET `/shipments/{id}`, formato nuevo | Destinatario en `destination`, origen separado, `logistic`, `source`, `lead_time`, UTC y cero numérico |
| `shipment_orders.json` | GET `/shipments/{id}/orders` | Dos órdenes de un pack, cantidades por línea, variación nullable; sin depender de `/items.order_id` |
| `shipment_history.json` | GET `/shipments/{id}/history` | Lista deliberadamente desordenada, primera transición y primera impresión |

Los tests generan copias independientes para Flex (`self_service`), Full (`fulfillment`), direcciones ocultas/parciales, errores de estructura, carritos inconsistentes e historia repetida. Las respuestas HTTP se construyen como `requests.Response` con cuerpos sintéticos; no existe servidor de pruebas ni tráfico HTTP.

Revisión de contrato: la tabla de respuesta describe `pack_id` como String, pero no tiene una declaración de obligatoriedad para ese campo. La columna Required se refiere al parámetro de entrada `shipment_id`. La afirmación anterior de que pack_id era obligatorio fue una inferencia incorrecta y queda retirada. El normalizador acepta ausencia/null sin inventar el pack; valida IDs presentes y rechaza contradicciones entre packs conocidos. [Órdenes](https://developers.mercadolibre.com.ar/es_ar/gestiona-ventas) también muestra pack_id null en un ejemplo de orden; eso no prueba por sí solo el esquema de `/shipments/{id}/orders`.

`/history` documenta fechas de eventos y el catálogo incluye `returned`, pero no establece una equivalencia inequívoca con el campo histórico `date_returned`. La documentación de [Órdenes](https://developers.mercadolibre.com.ar/es_ar/gestiona-ventas) distingue envíos `forward`, `return` y `return_to_buyer`, y muestra un envío `return` entregado con `date_delivered` y `date_returned: null`. La de [ME1](https://developers.mercadolibre.com.ar/es_ar/mercadoenvios-modo-1) muestra el campo en otro objeto `status_history`; no garantiza que se derive de un subestado de la lista `/history`.

Por ello se conserva el evento `not_delivered/returned` con su timestamp, pero **no se escribe `date_returned` a partir de él**, ni de `returned_to_warehouse`, `returned_to_hub`, `returned_to_agency`, estados en tránsito o un `delivered` sin contexto. Tampoco se deriva `date_first_visit`. Una adaptación futura de fechas explícitas necesitará fuente y semántica verificadas, sin fallback al formato antiguo.
