"""ACode price policy: pure functions; no ORM, credentials or HTTP."""
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import time


class PriceContractError(ValueError):
    pass


MESSAGES = {
    'synced': 'Precio base confirmado en Mercado Libre.',
    'skipped_automation': 'Precio no enviado: Mercado Libre controla el precio mediante automatización. La regla se conserva.',
    'skipped_automation_paused': 'Precio no enviado: existe una regla de automatización pausada. La regla se conserva.',
    'deferred': 'No se pudo verificar el permiso o el contrato; precio pendiente, sin enviar.',
    'pending_verification': 'Resultado de escritura pendiente de verificación; no se reenvía automáticamente.',
    'mismatch': 'El precio base de Mercado Libre no coincide con el solicitado.',
    'blocked_by_meli': 'Mercado Libre rechazó o ignoró el precio; la automatización se conserva.',
    'failed': 'La operación fue rechazada por Mercado Libre.',
    'conflict': 'Hay precios objetivo incompatibles para la misma publicación. Revisá sus vinculaciones.',
    'partial_failure': 'Se confirmó el precio, pero falló la actualización de otros atributos.',
}


def automation_state(status, body, requested_id):
    result = {'state': 'deferred', 'requested_item_id': requested_id, 'effective_item_id': requested_id}
    if status == 404 and isinstance(body, dict) and body.get('error') == 'automation_not_found':
        result['state'] = 'allowed'
    elif status == 200 and isinstance(body, dict) and not body.get('error'):
        # A traditional item may return the automation of its linked catalogue
        # item. Preserve both IDs; either assigned rule prevents a price write.
        if isinstance(body.get('item_id'), str) and body['item_id']:
            result['effective_item_id'] = body['item_id']
            result['state'] = {'ACTIVE': 'skipped_automation', 'PAUSED': 'skipped_automation_paused'}.get(body.get('status'), 'deferred')
    return result


def has_price(body):
    if not isinstance(body, dict):
        raise PriceContractError('invalid_body')
    variants = body.get('variations', [])
    if not isinstance(variants, list) or any(not isinstance(v, dict) for v in variants):
        raise PriceContractError('invalid_variations')
    return any(k in body for k in ('price', 'currency_id')) or any(has_price(v) for v in variants)


def strip_price(body):
    result = deepcopy(body)
    result.pop('price', None)
    result.pop('currency_id', None)
    if 'variations' in result:
        if not isinstance(result['variations'], list):
            raise PriceContractError('invalid_variations')
        variants = []
        for variant in result['variations']:
            if not isinstance(variant, dict):
                raise PriceContractError('invalid_variation')
            row = strip_price(variant)
            if set(row) - {'id'}:
                variants.append(row)
        if variants:
            result['variations'] = variants
        else:
            result.pop('variations')
    return result


def inseparable(method, path, body):
    return (method == 'post' and path.endswith('/variations')) or any(
        isinstance(v, dict) and not v.get('id') and has_price(v) for v in (body.get('variations') or []))


def amount(value):
    if isinstance(value, bool) or value is None:
        raise PriceContractError('invalid_amount')
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise PriceContractError('invalid_amount') from None
    if not number.is_finite() or number <= 0:
        raise PriceContractError('invalid_amount')
    return number


def target_amount(body, fallback=None):
    values = [body['price']] if 'price' in body else []
    variants = body.get('variations', [])
    if not isinstance(variants, list):
        raise PriceContractError('invalid_variations')
    for variant in variants:
        if not isinstance(variant, dict):
            raise PriceContractError('invalid_variation')
        if 'price' in variant:
            values.append(variant['price'])
    targets = {amount(v) for v in values} or {amount(fallback)}
    if len(targets) != 1:
        raise PriceContractError('conflicting_targets')
    return targets.pop()


def price_warning(body):
    if not isinstance(body, dict):
        return False
    for key in ('warnings', 'cause'):
        entries = body.get(key)
        if entries is not None and (not isinstance(entries, list) or
                                   any(not isinstance(entry, dict) for entry in entries)):
            raise PriceContractError('invalid_warnings')
    if body.get('error') == 'item.price.not_modifiable' or body.get('code') == 'item.price.not_modifiable':
        return True
    refs = body.get('references') or []
    if isinstance(refs, list) and any(isinstance(r, str) and ('price' in r or 'currency' in r) for r in refs):
        return True
    return any(price_warning(c) for key in ('warnings', 'cause')
               for c in (body.get(key) if isinstance(body.get(key), list) else []))


def standard_price(body, item_id, currency, now=None):
    if not isinstance(body, dict) or body.get('id') != item_id or not isinstance(body.get('prices'), list):
        raise PriceContractError('invalid_prices')
    now = now or datetime.now(timezone.utc)
    general, marketplace = [], []
    for row in body['prices']:
        if not isinstance(row, dict):
            raise PriceContractError('invalid_price')
        if row.get('type') != 'standard':
            continue
        conditions = row.get('conditions')
        if not isinstance(conditions, dict):
            raise PriceContractError('invalid_conditions')
        restrictions = conditions.get('context_restrictions')
        if not isinstance(restrictions, list):
            raise PriceContractError('invalid_context')
        current = True
        for key, is_start in (('start_time', True), ('end_time', False)):
            if conditions.get(key) is not None:
                try:
                    date = datetime.fromisoformat(conditions[key].replace('Z', '+00:00'))
                    if date.tzinfo is None:
                        raise ValueError()
                    current &= date <= now if is_start else now < date
                except (ValueError, TypeError, AttributeError):
                    raise PriceContractError('invalid_date') from None
        if not current:
            continue
        # Unknown conditions are not inferred to apply to this channel.
        if not restrictions or restrictions == ['channel_marketplace']:
            if row.get('currency_id') != currency:
                raise PriceContractError('currency_mismatch')
            (marketplace if restrictions else general).append(amount(row.get('amount')))
    candidates = set(marketplace or general)
    if len(candidates) != 1:
        raise PriceContractError('ambiguous_standard')
    return candidates.pop()


def same_amount(left, right, rounding):
    quantum = Decimal(str(rounding))
    if not quantum.is_finite() or quantum <= 0:
        raise PriceContractError('invalid_rounding')
    return (amount(left) / quantum).quantize(Decimal('1'), rounding=ROUND_HALF_UP) == (
        amount(right) / quantum).quantize(Decimal('1'), rounding=ROUND_HALF_UP)


class PriceOperation:
    """One operation only; never global or shared between workers/accounts."""
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.cache = {}
        self.written = {}
        self.results = {}
        self.rate_limited = {}

    def get(self, key):
        cached = self.cache.get(key)
        if cached and self.clock() - cached[0] < 30:
            return deepcopy(cached[1])
        return None

    def put(self, key, value):
        self.cache[key] = (self.clock(), deepcopy(value))


def summary(results):
    counts = {}
    for result in results:
        state = result.get('state', 'deferred')
        counts[state] = counts.get(state, 0) + 1
    return counts
