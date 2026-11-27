# Navegación de Mercado Libre y selección de precios

Fecha: 2026-11-27. Base: rama `18.0`, commit `cf0bb76248d7637c57a8afce82ec5340d6569e96`.
El repositorio estaba limpio al comenzar este cambio. No se continúa S03 ni la automatización de precios.

## Uso

Mercado Libre pasa a ser una aplicación raíz con el icono existente del conector.

- **Pedidos**: `sale.order` filtrado por referencias a Mercado Libre.
- **Publicaciones**: publicaciones existentes y catálogo de productos vendibles para publicar.
- **Envíos**: entregas de Odoo del canal y seguimiento técnico de Mercado Libre.
- **Preguntas y reclamos**: acciones existentes; no se modifica el envío de respuestas.
- **Sincronización**: notificaciones, órdenes de origen, compradores y auditoría de API.
- **Configuración**: Ajustes, categorías, atributos, guías de talles, descripciones y transportistas.

En **Configuración → Ajustes**, los administradores seleccionan la lista de precios
de Odoo junto a las credenciales de la compañía activa. Los selectores ofrecen listas
compartidas o de esa compañía. No crean listas ni reglas desde ese formulario.
Se muestra también la alternativa USD que el publicador ya admitía.

Se reutilizan `res.company.mercadolibre_pricelist` y `mercadolibre_pricelist_usd`,
mediante campos relacionados editables en `res.config.settings`. No se migran valores.
El menú **Precios** queda inactivo; su acción y las reglas `product.pricelist.item`
permanecen disponibles para las integraciones existentes.

## Alcance y compatibilidad

No se modifica `product.set_meli_price`, el cálculo de impuestos, las excepciones
USD, las listas explícitas del asistente ni la importación de precios desde ML.
Ocultar el menú no desactiva las escrituras que el importador ya realizaba sobre
reglas de precios: convertir toda sincronización en unidireccional sería otro cambio.
No se cambian ACL, modelos de venta/entrega ni lógica de publicación o envíos.

`menu_meli` se define una sola vez en `posting_view.xml`, con `parent_id=False`
explícito para desengancharlo de Ventas también al actualizar una instalación.
`meli_navigation.xml`, cargado al final del manifest, reubica los menús existentes
conservando XML IDs y acciones. El manifest solo incorpora este archivo de datos;
no cambia versión, licencia, autoría ni precio.

## Validación reproducible

Desde el directorio del addon:

```bash
ACODE_TEST_TAGS='acode_settings' ../../.venv/bin/python -B tests/run_s02_orm.py
```

El runner instala el módulo completo en una BD desechable, bloquea HTTP y sockets
externos, deshabilita cron y servidor HTTP y elimina BD y filestore al terminar.
No utiliza `meli_odoo` ni otras bases existentes.

La suite comprueba credenciales, selección de compañía, persistencia de lista,
cálculo real del precio desde la lista seleccionada sin crear nuevas reglas,
dominios ORM de navegación, carga de Ajustes, icono y conservación de registros
al recargar los XML en modo actualización partiendo de la jerarquía anterior.
Esta última comprobación es una recarga de los XML afectados; no certifica una
actualización integral de una base de cliente ni sustituye la revisión visual.

Resultado final ejecutado: **7 pruebas aprobadas, 0 fallidas, 0 errores, 0 omitidas**.
Log local: `tests/acode_navigation_install_final.log`.
BD desechable eliminada: `meli_s02_test_625ab6bf16f7`.
La primera ejecución tuvo una aserción incorrecta al contar solo menús visibles;
se corrigió usando el inventario completo y comparando los IDs antes/después.

Para ver el cambio en una instancia existente es necesario actualizar `meli_oerp`
y recargar el cliente web. Esta entrega no actualiza bases existentes.
