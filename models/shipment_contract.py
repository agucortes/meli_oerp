"""Pure normalization of the new Mercado Libre shipment contract.

Source: https://developers.mercadolibre.com.ar/es_ar/envios (2026-11-26).
No HTTP, Odoo imports, persistence or legacy remote-format fallback. Returned
``values`` are partial: missing/null optional data must not clear stored values.
Warnings describe incomplete/unknown data; callers decide whether to proceed.
No raw payload is included in exception messages (addresses may contain PII).
"""

from copy import deepcopy
from datetime import datetime, timezone
import json
import math


class ShipmentContractError(ValueError):
    """Malformed data, distinct from legitimate missing or hidden data."""

    def __init__(self, path, code):
        self.path = path
        self.code = code
        super().__init__(f'{path}: {code}')


def _object(value, path, optional=True):
    if value is None and optional:
        return {}
    if not isinstance(value, dict):
        raise ShipmentContractError(path, 'expected_object')
    if value.get('error') or value.get('code') == 'unauthorized':
        raise ShipmentContractError(path, 'api_error')
    return value


def _text(value, path, required=False):
    if value is None and not required:
        return None
    if not isinstance(value, str):
        raise ShipmentContractError(path, 'expected_string')
    if required and not value.strip():
        raise ShipmentContractError(path, 'required')
    return value


def _identifier(value, path, required=False):
    if value is None and not required:
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ShipmentContractError(path, 'expected_identifier')
    text = str(value)
    if not text.strip() or text != text.strip():
        raise ShipmentContractError(path, 'invalid_identifier')
    if text.lstrip('-').isdigit() and int(text) <= 0:
        raise ShipmentContractError(path, 'invalid_identifier')
    return text


def _number(value, path, integer=False):
    if value is None:
        return None
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or (isinstance(value, float) and not math.isfinite(value))
            or (integer and not isinstance(value, int))):
        raise ShipmentContractError(path, 'expected_integer' if integer else 'expected_number')
    return value


def normalize_datetime(value, path='date'):
    """ISO timestamp with an explicit timezone -> naive UTC datetime for Odoo.

    Null is absent. Naive timestamps are rejected rather than interpreted using
    the machine's local timezone. Microseconds are retained.
    """
    if value is None:
        return None
    value = _text(value, path, required=True)
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError('timezone required')
        return parsed.astimezone(timezone.utc).replace(tzinfo=None)
    except (ValueError, OverflowError):
        raise ShipmentContractError(path, 'invalid_timestamp') from None


def _put(target, key, value):
    if value is not None:
        target[key] = value


def _address(value, path):
    """Partial, independent address object, preserving numeric zero."""
    if value is None:
        return None
    raw = _object(value, path, optional=False)
    result = {}
    _put(result, 'id', _identifier(raw.get('address_id'), f'{path}.address_id'))
    for key in ('address_line', 'street_name', 'street_number', 'zip_code', 'comment'):
        _put(result, key, _text(raw.get(key), f'{path}.{key}'))
    for key in ('latitude', 'longitude'):
        _put(result, key, _number(raw.get(key), f'{path}.{key}'))
    for key in ('city', 'state', 'country', 'neighborhood', 'municipality'):
        location = _object(raw.get(key), f'{path}.{key}')
        normalized = {}
        _put(normalized, 'id', _identifier(location.get('id'), f'{path}.{key}.id'))
        _put(normalized, 'name', _text(location.get('name'), f'{path}.{key}.name'))
        if normalized:
            result[key] = normalized
    return result


def normalize_destination(destination):
    """Return the internal receiver dict, or None for an unavailable address.

    receiver_name/receiver_phone belong to destination, not shipping_address.
    This dict is an internal adapter, not support for the old remote contract.
    An empty/partial address remains distinguishable from an unavailable one.
    """
    raw = _object(destination, 'destination')
    name = _text(raw.get('receiver_name'), 'destination.receiver_name')
    phone = _text(raw.get('receiver_phone'), 'destination.receiver_phone')
    _identifier(raw.get('receiver_id'), 'destination.receiver_id')
    _text(raw.get('comments'), 'destination.comments')
    receiver = _address(raw.get('shipping_address'), 'destination.shipping_address')
    if receiver is not None:
        _put(receiver, 'receiver_name', name)
        # Masked/empty phone numbers must not overwrite a known contact.
        if phone and 'XXXX' not in phone:
            receiver['receiver_phone'] = phone
    return receiver


def normalize_logistic(logistic):
    """Keep unknown types/directions; never invent standard/Full/Flex."""
    raw = _object(logistic, 'logistic')
    result = {key: _text(raw.get(key), f'logistic.{key}')
              for key in ('mode', 'type', 'direction')}
    warnings = []
    for key in ('mode', 'type', 'direction'):
        if not result[key]:
            warnings.append(f'logistic.{key}_missing')
    if result['type'] and result['type'] not in (
            'drop_off', 'cross_docking', 'xd_drop_off', 'self_service', 'fulfillment'):
        warnings.append('logistic.type_unknown')
    if result['direction'] and result['direction'] != 'forward':
        warnings.append('logistic.direction_requires_review')
    result['warnings'] = warnings
    return result


def _address_values(address, prefix):
    if address is None:
        return {}
    values = {}
    for source, target in (
            ('id', 'address_id'), ('address_line', 'address_line'),
            ('comment', 'address_comment'), ('street_name', 'street_name'),
            ('street_number', 'street_number'), ('latitude', 'latitude'),
            ('longitude', 'longitude')):
        _put(values, f'{prefix}_{target}', address.get(source))
    for key in ('city', 'state', 'country'):
        location = address.get(key, {})
        _put(values, f'{prefix}_{key}', location.get('name'))
        if prefix == 'receiver':
            _put(values, f'{prefix}_{key}_code', location.get('id'))
    if prefix == 'receiver':
        _put(values, 'receiver_zip_code', address.get('zip_code'))
        for key in ('neighborhood', 'municipality'):
            _put(values, f'receiver_{key}', address.get(key, {}).get('name'))
    return values


def _lead_time_values(raw):
    raw = _object(raw, 'lead_time')
    values = {}
    for source, target in (('cost', 'shipping_cost'), ('list_cost', 'shipping_list_cost')):
        _put(values, target, _number(raw.get(source), f'lead_time.{source}'))
    _put(values, 'service_id', _identifier(raw.get('service_id'), 'lead_time.service_id'))
    _put(values, 'cost_type', _text(raw.get('cost_type'), 'lead_time.cost_type'))
    method = _object(raw.get('shipping_method'), 'lead_time.shipping_method')
    _put(values, 'shipping_method_id', _identifier(method.get('id'), 'lead_time.shipping_method.id'))
    for key in ('type', 'name', 'deliver_to'):
        _put(values, f'shipping_method_{key}', _text(method.get(key), f'lead_time.shipping_method.{key}'))
    _put(values, 'shipping_mode', values.get('shipping_method_name'))

    estimated = _object(raw.get('estimated_delivery_time'), 'lead_time.estimated_delivery_time')
    for key in ('type', 'unit'):
        _put(values, f'estimated_delivery_{key}', _text(estimated.get(key), f'lead_time.estimated_delivery_time.{key}'))
    for key in ('shipping', 'handling'):
        _put(values, f'estimated_delivery_{key}', _number(estimated.get(key), f'lead_time.estimated_delivery_time.{key}', integer=True))
    for source, target in (('date', 'estimated_delivery_date'), ('pay_before', 'estimated_pay_before')):
        _put(values, target, normalize_datetime(estimated.get(source), f'lead_time.estimated_delivery_time.{source}'))
    offset = _object(estimated.get('offset'), 'lead_time.estimated_delivery_time.offset')
    _put(values, 'estimated_delivery_offset_date', normalize_datetime(offset.get('date'), 'lead_time.estimated_delivery_time.offset.date'))
    for source, target in (
            ('estimated_delivery_extended', 'estimated_delivery_extended'),
            ('estimated_delivery_limit', 'estimated_delivery_limit'),
            ('estimated_delivery_final', 'estimated_delivery_final'),
            ('buffering', 'estimated_buffering_date'),
            ('estimated_schedule_limit', 'estimated_schedule_limit')):
        node = _object(raw.get(source), f'lead_time.{source}')
        _put(values, target, normalize_datetime(node.get('date'), f'lead_time.{source}.date'))
    pickup = _object(raw.get('pickup_promise'), 'lead_time.pickup_promise')
    for key in ('from', 'to'):
        _put(values, f'pickup_promise_{key}', normalize_datetime(pickup.get(key), f'lead_time.pickup_promise.{key}'))
    delays = raw.get('delay')
    if delays is not None:
        if not isinstance(delays, list):
            raise ShipmentContractError('lead_time.delay', 'expected_list')
        values['delay'] = ','.join(_text(v, 'lead_time.delay[]', required=True) for v in delays)
    # estimated_handling_limit comes from /sla, not buffering or legacy fields.
    return values


def normalize_shipment(payload, expected_id=None):
    """Return {values, receiver, logistic, warnings} for the NEW format only.

    id/status are required. Null address/logistic nodes are legitimate but
    incomplete. No costs, history, orders or delivery relations are invented.
    HTTP status validation belongs to the caller; API error objects are rejected.
    """
    raw = _object(payload, 'shipment', optional=False)
    if any(key in raw for key in ('receiver_address', 'sender_address', 'shipping_option', 'logistic_type')):
        raise ShipmentContractError('shipment', 'legacy_format_not_supported')
    shipping_id = _identifier(raw.get('id'), 'shipment.id', required=True)
    if expected_id is not None and shipping_id != _identifier(expected_id, 'expected_id', required=True):
        raise ShipmentContractError('shipment.id', 'id_mismatch')
    values = {'shipping_id': shipping_id, 'status': _text(raw.get('status'), 'shipment.status', required=True)}
    if 'substatus' in raw:
        values['substatus'] = _text(raw['substatus'], 'shipment.substatus') or False
    for key in ('date_created', 'last_updated'):
        _put(values, key, normalize_datetime(raw.get(key), f'shipment.{key}'))
    for key in ('tracking_number', 'tracking_method'):
        text = _text(raw.get(key), f'shipment.{key}')
        if text:
            values[key] = text
    source = _object(raw.get('source'), 'source')
    _put(values, 'site_id', _text(source.get('site_id'), 'source.site_id'))
    logistic = normalize_logistic(raw.get('logistic'))
    _put(values, 'mode', logistic['mode'])
    _put(values, 'logistic_type', logistic['type'])
    warnings = list(logistic['warnings'])

    destination = _object(raw.get('destination'), 'destination')
    receiver = normalize_destination(raw.get('destination'))
    values.update(_address_values(receiver, 'receiver'))
    _put(values, 'receiver_id', _identifier(destination.get('receiver_id'), 'destination.receiver_id'))
    _put(values, 'receiver_address_name', _text(destination.get('receiver_name'), 'destination.receiver_name'))
    _put(values, 'comments', _text(destination.get('comments'), 'destination.comments'))
    if receiver is not None:
        _put(values, 'receiver_address_phone', receiver.get('receiver_phone'))
    if receiver is None:
        warnings.append('destination.address_unavailable')
    elif not (receiver.get('address_line') and receiver.get('city', {}).get('name')
              and receiver.get('country', {}).get('id')):
        warnings.append('destination.address_incomplete')

    origin = _object(raw.get('origin'), 'origin')
    _put(values, 'sender_id', _identifier(origin.get('sender_id'), 'origin.sender_id'))
    values.update(_address_values(_address(origin.get('shipping_address'), 'origin.shipping_address'), 'sender'))
    values.update(_lead_time_values(raw.get('lead_time')))
    return {'values': values, 'receiver': receiver, 'logistic': logistic, 'warnings': warnings}


def normalize_shipment_orders(rows, seller_id):
    """Validate /shipments/{id}/orders for one seller without joining /items.

    Preserve per-line quantities. Exact duplicates are idempotent; conflicting
    duplicates or packs for the same order are errors, not silently summed.
    Empty list is a valid empty response, not permission to unlink stored orders.
    None is invalid: an HTTP 204 must be handled explicitly by the future caller.
    pack_id may be missing/null: the published type is not a required guarantee.
    Only conflicting known pack IDs are errors; never invent a missing pack.
    """
    if not isinstance(rows, list):
        raise ShipmentContractError('orders', 'expected_list')
    seller_id = _identifier(seller_id, 'seller_id', required=True)
    references = {}
    packs_by_order = {}
    for index, row in enumerate(rows):
        path = f'orders[{index}]'
        row = _object(row, path, optional=False)
        normalized = {}
        for key in ('order_id', 'item_id', 'seller_id'):
            normalized[key] = _identifier(row.get(key), f'{path}.{key}', required=True)
        for key in ('pack_id', 'variation_id', 'user_product_id'):
            normalized[key] = _identifier(row.get(key), f'{path}.{key}')
        if normalized['seller_id'] != seller_id:
            raise ShipmentContractError(f'{path}.seller_id', 'seller_mismatch')
        quantity = _number(row.get('requested_quantity'), f'{path}.requested_quantity', integer=True)
        if quantity is None or quantity <= 0:
            raise ShipmentContractError(f'{path}.requested_quantity', 'positive_quantity_required')
        normalized['requested_quantity'] = quantity
        order_id = normalized['order_id']
        known_pack = packs_by_order.get(order_id)
        pack = normalized['pack_id']
        if known_pack is not None and pack is not None and known_pack != pack:
            raise ShipmentContractError(f'{path}.pack_id', 'conflicting_order_pack')
        packs_by_order[order_id] = known_pack or pack
        key = (order_id, normalized['item_id'], normalized['variation_id'])
        if key in references:
            previous = references[key]
            if any(previous[k] != normalized[k] for k in normalized if k != 'pack_id'):
                raise ShipmentContractError(path, 'conflicting_order_reference')
            # The same reference may occur once without its optional pack ID.
            # Retain an explicit known value; do not sum duplicate quantities.
            normalized['pack_id'] = previous['pack_id'] or pack
        references[key] = normalized
    return {'references': list(references.values()),
            'order_ids': list(packs_by_order),
            'pack_ids': list(dict.fromkeys(v for v in packs_by_order.values() if v is not None))}


def normalize_history(events):
    """Return sorted events and first transition dates, never current status.

    Unknown statuses/substatuses are retained. The current documentation does
    not equate a returned substatus timestamp to the legacy date_returned field,
    nor establish a first-visit event. Neither date is inferred from this list.
    """
    if not isinstance(events, list):
        raise ShipmentContractError('history', 'expected_list')
    normalized = []
    for index, raw in enumerate(events):
        path = f'history[{index}]'
        raw = _object(raw, path, optional=False)
        event = {'status': _text(raw.get('status'), f'{path}.status', required=True),
                 'substatus': _text(raw.get('substatus'), f'{path}.substatus'),
                 'date': normalize_datetime(raw.get('date'), f'{path}.date')}
        if event['date'] is None:
            raise ShipmentContractError(f'{path}.date', 'required')
        normalized.append(event)
    normalized.sort(key=lambda e: (e['date'], e['status'], e['substatus'] or ''))
    values = {}
    statuses = {'handling', 'ready_to_ship', 'shipped', 'delivered',
                'not_delivered', 'cancelled'}
    for event in normalized:
        if event['status'] in statuses:
            values.setdefault(f'date_{event["status"]}', event['date'])
        if event['status'] == 'ready_to_ship' and event['substatus'] == 'printed':
            values.setdefault('date_first_printed', event['date'])
    # A fetched empty history is representable, but cannot erase stored dates.
    serializable = [dict(e, date=e['date'].isoformat() + 'Z') for e in normalized]
    values['status_history_json'] = json.dumps(serializable, ensure_ascii=False)
    return {'events': deepcopy(normalized), 'values': values}


def associate_shipment_items(relations, rows, seller_id):
    """Join normalized /orders to /items by identity and checked total quantity.

    /items has no order identity. Keep its rows as evidence, never allocate them
    by array position. Per-order quantities come exclusively from /orders.
    """
    if not isinstance(rows, list):
        raise ShipmentContractError('items', 'expected_list')
    seller_id = _identifier(seller_id, 'seller_id', required=True)
    grouped = {}
    for index, raw in enumerate(rows):
        path = f'items[{index}]'
        raw = _object(raw, path, optional=False)
        item = _identifier(raw.get('item_id'), path + '.item_id', required=True)
        variation = _identifier(raw.get('variation_id'), path + '.variation_id')
        sender = _identifier(raw.get('sender_id'), path + '.sender_id')
        if sender is not None and sender != seller_id:
            raise ShipmentContractError(path, 'seller_mismatch')
        quantity = _number(raw.get('quantity'), path + '.quantity', integer=True)
        if quantity is None or quantity <= 0:
            raise ShipmentContractError(path, 'positive_quantity_required')
        _text(raw.get('description'), path + '.description')
        grouped.setdefault((item, variation), []).append(deepcopy(raw))
    required = {}
    for ref in relations['references']:
        key = (ref['item_id'], ref['variation_id'])
        required[key] = required.get(key, 0) + ref['requested_quantity']
    if set(required) != set(grouped):
        raise ShipmentContractError('items', 'unmatched_references')
    for key, quantity in required.items():
        if sum(row['quantity'] for row in grouped[key]) != quantity:
            raise ShipmentContractError('items', 'quantity_mismatch')
    result = []
    for ref in relations['references']:
        evidence = grouped[(ref['item_id'], ref['variation_id'])]
        names = {row['description'] for row in evidence if row.get('description')}
        result.append(dict(deepcopy(ref), shipment_items=deepcopy(evidence),
                           description=next(iter(names)) if len(names) == 1 else ref['item_id']))
    return result


def shipment_actionable(normalized):
    """Unknown/incomplete logistics may be stored, never trigger business actions."""
    logistic = normalized['logistic']
    return (not logistic['warnings'] and logistic['direction'] == 'forward'
            and logistic['mode'] in ('me1', 'me2', 'custom')
            and normalized['values']['status'] in {
                'to_be_agreed', 'pending', 'handling', 'ready_to_ship', 'shipped',
                'delivered', 'not_delivered', 'cancelled'})


def normalize_shipment_costs(payload, seller_id, receiver_id=None):
    """Validate cost evidence without equating buyer, seller and legacy totals.

    Sender selection is by user_id, never array position. Optional sender data
    does not fabricate a seller cost. The existing collection policy owns the
    interpretation of buyer costs; this layer only validates its inputs.
    """
    raw = _object(payload, 'costs', optional=False)
    seller = _identifier(seller_id, 'seller_id', required=True)
    receiver = _object(raw.get('receiver'), 'costs.receiver', optional=False)
    buyer = _identifier(receiver.get('user_id'), 'costs.receiver.user_id')
    if receiver_id is not None and buyer is not None and buyer != str(receiver_id):
        raise ShipmentContractError('costs.receiver.user_id', 'receiver_mismatch')
    cost = _number(receiver.get('cost'), 'costs.receiver.cost')
    if cost is None or cost < 0:
        raise ShipmentContractError('costs.receiver.cost', 'unavailable')
    details = receiver.get('cost_details')
    if details is not None:
        if not isinstance(details, list):
            raise ShipmentContractError('costs.receiver.cost_details', 'expected_list')
        for detail in details:
            detail = _object(detail, 'costs.receiver.cost_details[]', optional=False)
            amount = _number(detail.get('amount'), 'costs.receiver.cost_details.amount')
            if amount is None or amount < 0:
                raise ShipmentContractError('costs.receiver.cost_details.amount', 'unavailable')
            _identifier(detail.get('sender_id'), 'costs.receiver.cost_details.sender_id', required=True)
    senders = raw.get('senders')
    matching = []
    if senders is not None:
        if not isinstance(senders, list):
            raise ShipmentContractError('costs.senders', 'expected_list')
        for row in senders:
            row = _object(row, 'costs.senders[]', optional=False)
            owner = _identifier(row.get('user_id'), 'costs.senders.user_id', required=True)
            amount = _number(row.get('cost'), 'costs.senders.cost')
            if amount is not None and amount < 0:
                raise ShipmentContractError('costs.senders.cost', 'invalid_cost')
            if owner == seller:
                matching.append(row)
    if len(matching) > 1:
        raise ShipmentContractError('costs.senders', 'ambiguous_seller')
    return {'raw': deepcopy(raw), 'receiver_cost': cost,
            'sender': deepcopy(matching[0]) if matching else None}
