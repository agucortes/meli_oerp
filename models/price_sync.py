"""ACode: guarded price writes using the existing transport and ORM fields."""
from copy import deepcopy
from dataclasses import dataclass
import json
import re

from odoo import fields, models
from . import price_sync_policy as policy
from .meli_util import MeliResponseSnapshot


@dataclass
class PriceWriteResponse:
    body: object
    price_sync: dict
    status_code: int | None = None

    def json(self):
        return deepcopy(self.body)


class ProductPriceSync(models.Model):
    _inherit = 'product.product'

    def _meli_price_operation(self):
        operation = self.env.context.get('acode_price_operation')
        return operation if isinstance(operation, policy.PriceOperation) else policy.PriceOperation()

    def _meli_price_notice(self, operation):
        counts = policy.summary(operation.results.values())
        labels = {'synced': 'confirmados', 'skipped_automation': 'omitidos por automatización',
                  'skipped_automation_paused': 'omitidos por regla pausada', 'deferred': 'diferidos',
                  'pending_verification': 'pendientes de verificar', 'mismatch': 'sin coincidencia',
                  'blocked_by_meli': 'rechazados o ignorados por Mercado Libre', 'failed': 'fallidos',
                  'conflict': 'objetivos incompatibles', 'partial_failure': 'fallos parciales'}
        text = '; '.join('%s: %s' % (labels.get(k, k), v) for k, v in counts.items())
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'title': 'Precios Mercado Libre', 'message': text or 'Sin precios para procesar.',
                           'type': 'success' if counts and set(counts) == {'synced'} else 'warning',
                           'sticky': set(counts) != {'synced'}}, 'price_counts': counts}

    def _meli_record_price_sync_result(self, result, operation):
        self.ensure_one()
        saved = self._meli_price_saved_result()
        if (saved.get('state') in ('pending_verification', 'mismatch') and saved.get('write_attempted')
                and not result.get('write_attempted') and result.get('state') != 'synced'):
            # Failed preflight on a later run must not erase an uncertain PUT.
            result = dict(saved)
        result = dict(result, message=policy.MESSAGES.get(result['state'], policy.MESSAGES['deferred']))
        result['checked_at'] = fields.Datetime.to_string(fields.Datetime.now())
        self.meli_price_update = fields.Datetime.now()
        self.meli_price_error = json.dumps(result, ensure_ascii=False, sort_keys=True)
        operation.results[self.id] = result
        template = self.product_tmpl_id
        states = []
        for variant in template.product_variant_ids.filtered(lambda v: v.meli_id or v == self):
            try:
                saved = json.loads(variant.meli_price_error or '{}')
                state = saved.get('state', 'deferred') if isinstance(saved, dict) else 'deferred'
            except (ValueError, TypeError):
                state = 'deferred'
            states.append({'state': state})
        template.meli_price_error = json.dumps(policy.summary(states), ensure_ascii=False, sort_keys=True)
        template.meli_price_update = self.meli_price_update
        return result

    def _meli_price_saved_result(self):
        try:
            result = json.loads(self.meli_price_error or '{}')
            return result if isinstance(result, dict) else {}
        except (ValueError, TypeError):
            return {}

    def _meli_price_snapshot(self, client, method, path, body=None):
        params = {'access_token': client.access_token}
        if method == 'get':
            client.get(path, params)
        else:
            getattr(client, method + '_mini')(path, body, params, no_retry=True)
        snapshot = client.snapshot()
        return snapshot or MeliResponseSnapshot(None, {}, 'missing_metadata', False, None)

    def _meli_get_price_automation(self, client, item_id, company, operation):
        key = ('automation', company.id, str(company.mercadolibre_seller_id), item_id)
        cached = operation.get(key)
        if cached is not None:
            return cached
        response = self._meli_price_snapshot(client, 'get', '/pricing-automation/items/%s/automation' % item_id)
        result = policy.automation_state(response.status_code, response.json(), item_id)
        if response.error_kind not in (None, 'http') or not response.json_valid:
            result['state'] = 'deferred'
        result['http_status'] = response.status_code
        if response.status_code == 429:
            operation.rate_limited[(company.id, str(company.mercadolibre_seller_id))] = response.response_headers.get('retry-after')
        operation.put(key, result)
        return result

    def _meli_verify_price_write(self, client, item_id, target, currency, rounding, operation, account):
        response = self._meli_price_snapshot(client, 'get', '/items/%s/prices' % item_id)
        if response.status_code == 429:
            operation.rate_limited[account] = response.response_headers.get('retry-after')
        if not response.ok:
            return {'state': 'pending_verification', 'verification_http_status': response.status_code}
        try:
            actual = policy.standard_price(response.json(), item_id, currency)
            state = 'synced' if policy.same_amount(target, actual, rounding) else 'mismatch'
            return {'state': state, 'verified_amount': str(actual)}
        except policy.PriceContractError:
            return {'state': 'pending_verification'}

    def _meli_execute_item_write(self, meli, method, path, body, config=None):
        """Only item writes carrying a price use the policy; other calls retain
        their old transport and incur no automation reads.
        """
        self.ensure_one()
        if not policy.has_price(body):
            return getattr(meli, method + '_mini')(path, body, {'access_token': meli.access_token})
        company = config or self.env.company
        operation = self._meli_price_operation()
        account = (company.id, str(company.mercadolibre_seller_id))
        match = re.fullmatch(r'/items/([^/]+)(?:/variations(?:/[^/]+)?)?', path)
        initial = method == 'post' and path == '/items'
        item_id = match.group(1) if match else None
        result = {'state': 'deferred', 'requested_item_id': item_id, 'effective_item_id': item_id,
                  'write_attempted': False}
        raw, status = {}, None

        def finish():
            recorded = self._meli_record_price_sync_result(result, operation)
            # Old publication consumers expect these keys on any error body.
            output = deepcopy(raw) if isinstance(raw, dict) else {}
            if (recorded['state'] in ('failed', 'partial_failure') or
                    (not recorded.get('write_attempted') and (initial or policy.inseparable(method, path, body))
                     and recorded['state'] not in ('synced',))):
                output.update(error='price_sync_' + recorded['state'],
                              message=recorded['message'], status=status or 0, cause=[])
            elif output.get('error'):
                output.setdefault('message', recorded['message'])
                output.setdefault('status', status or 0)
                output.setdefault('cause', [])
            return PriceWriteResponse(output, recorded, status)

        try:
            if (not initial and not item_id) or company._name != 'res.company' or len(company) != 1:
                return finish()
            if (company not in self.env.companies or (self.company_id and self.company_id != company)
                    or not company.mercadolibre_seller_id
                    or str(getattr(meli, 'seller_id', '')) != str(company.mercadolibre_seller_id)):
                return finish()
            client = meli
            if not getattr(client, 'supports_price_write_no_retry', False):
                # Optional SDK: reuse its existing NoSDK factory with the same
                # host/credentials. Never fall back to an unobservable SDK PUT.
                if not hasattr(client, '_nosdk_para_escritura'):
                    return finish()
                client = client._nosdk_para_escritura()
            if not getattr(client, 'supports_price_write_no_retry', False):
                return finish()
            if account in operation.rate_limited:
                result['retry_after'] = operation.rate_limited[account]
                return finish()
            target = policy.target_amount(body, self.meli_price)
            currency_name = body.get('currency_id') or self.meli_currency or self.product_tmpl_id.meli_currency or company.currency_id.name
            currency = self.env['res.currency'].with_context(active_test=False).search([('name', '=', currency_name)], limit=1)
            if not currency:
                return finish()
            result.update(requested_amount=str(target), currency=currency_name)
            # Persisted uncertain writes are reconciled on a later invocation.
            # A timeout must never trigger another blind PUT (or a duplicate POST).
            saved = self._meli_price_saved_result()
            if saved.get('state') in ('pending_verification', 'mismatch') and saved.get('write_attempted'):
                if saved.get('requires_variant_verification'):
                    # A matching parent price cannot prove that a variant was
                    # created. Leave its uncertain creation for reconciliation.
                    result.update(saved)
                    return finish()
                if saved.get('requested_item_id') != item_id or not item_id:
                    result.update(saved)
                    return finish()
                saved_currency = self.env['res.currency'].with_context(active_test=False).search(
                    [('name', '=', saved['currency'])], limit=1)
                if not saved_currency:
                    result.update(saved)
                    return finish()
                checked = self._meli_verify_price_write(client, item_id, saved['requested_amount'],
                    saved['currency'], saved_currency.rounding, operation, account)
                if checked['state'] != 'synced':
                    result.update(saved)
                    return finish()
                if saved['currency'] == currency_name and policy.same_amount(saved['requested_amount'], target, currency.rounding):
                    result.update(saved, **checked)
                    return finish()

            if item_id:
                key = ('item', *account, item_id)
                item = operation.get(key)
                if item is None:
                    response = self._meli_price_snapshot(client, 'get', '/items/' + item_id)
                    if response.status_code == 429:
                        operation.rate_limited[account] = response.response_headers.get('retry-after')
                    if not response.ok:
                        return finish()
                    item = response.json()
                    operation.put(key, item)
                if (not isinstance(item, dict) or item.get('id') != item_id
                        or str(item.get('seller_id')) != account[1]):
                    return finish()
                decision = self._meli_get_price_automation(client, item_id, company, operation)
                result.update(decision)
            else:
                result['state'] = 'allowed'
            send_body = deepcopy(body)
            if result['state'] != 'allowed':
                if policy.inseparable(method, path, body):
                    return finish()
                send_body = policy.strip_price(body)
                if not send_body:
                    return finish()

            key = (*account, item_id or 'create:%s' % self.id)
            fingerprint = (str(target), currency_name)
            previous = operation.written.get(key)
            if previous and result['state'] == 'allowed':
                if previous[0] != fingerprint:
                    result['state'] = 'conflict'
                    return finish()
                result.update(previous[1])
                send_body = policy.strip_price(send_body)
                if not send_body or policy.inseparable(method, path, body):
                    return finish()

            writing_price = policy.has_price(send_body)
            result['requires_variant_verification'] = policy.inseparable(method, path, send_body)
            response = self._meli_price_snapshot(client, method, path, send_body)
            raw, status = response.json(), response.status_code
            result['http_status'] = status
            result['write_attempted'] = writing_price
            result['other_attributes_applied'] = response.ok and bool(policy.strip_price(send_body))
            if status == 429:
                operation.rate_limited[account] = response.response_headers.get('retry-after')
            if policy.price_warning(raw):
                result['state'] = 'blocked_by_meli'
                operation.cache.pop(('automation', *account, item_id), None)
            elif not response.ok or (isinstance(raw, dict) and raw.get('error')):
                result['state'] = 'pending_verification' if writing_price and (
                    response.error_kind == 'transport' or status is None or status >= 500 or 300 <= status < 400
                    or (200 <= status < 300 and not response.json_valid)) else 'failed'
            elif writing_price:
                if initial:
                    item_id = raw.get('id') if isinstance(raw, dict) else None
                    result['requested_item_id'] = result['effective_item_id'] = item_id
                if not item_id:
                    result['state'] = 'pending_verification'
                else:
                    result.update(self._meli_verify_price_write(client, item_id, target, currency_name,
                                                               currency.rounding, operation, account))
            elif result['state'] == 'allowed':
                result['state'] = 'deferred'
            if writing_price:
                operation.written[key] = (fingerprint, dict(result))
            return finish()
        except policy.PriceContractError as exc:
            result['state'] = ('pending_verification' if result.get('write_attempted') else
                               'conflict' if str(exc) == 'conflicting_targets' else 'deferred')
            return finish()

    def _meli_price_batch(self, meli=None):
        operation = self._meli_price_operation()
        company = self.env.company
        products = self.with_context(acode_price_operation=operation)
        groups = {}
        for product in products:
            if product.meli_id:
                try:
                    with self.env.cr.savepoint():
                        if product.company_id and product.company_id != company:
                            raise policy.PriceContractError('company_mismatch')
                        product.set_meli_price(config=company)
                except Exception as exc:
                    if getattr(exc, 'pgcode', '') in ('40001', '40P01'):
                        raise
                    product._meli_record_price_sync_result({'state': 'failed', 'write_attempted': False,
                        'requested_item_id': product.meli_id}, operation)
                    continue
                groups.setdefault(product.meli_id, self.browse())
                groups[product.meli_id] |= product
        if groups and meli is None:
            meli = self.env['meli.util'].get_new_instance(company)
        for item_id, group in groups.items():
            targets = {(str(p.meli_price), p.meli_currency or p.product_tmpl_id.meli_currency or company.currency_id.name) for p in group}
            if len(targets) != 1:
                result = {'state': 'conflict', 'requested_item_id': item_id, 'write_attempted': False}
                for product in group:
                    product._meli_record_price_sync_result(result, operation)
                continue
            try:
                with self.env.cr.savepoint():
                    result = group[:1].with_context(acode_price_operation=operation).product_post_price(meli=meli).get('price_sync')
            except Exception as exc:
                if getattr(exc, 'pgcode', '') in ('40001', '40P01'):
                    raise
                # An unexpected exception may occur after the remote write.
                # Save a conservative reconciliation marker outside the rolled
                # back savepoint; never retry that write blindly next time.
                representative = group[:1]
                result = representative._meli_record_price_sync_result({
                    'state': 'pending_verification', 'write_attempted': True,
                    'requested_amount': str(representative.meli_price),
                    'currency': representative.meli_currency or representative.product_tmpl_id.meli_currency or company.currency_id.name,
                    'requested_item_id': item_id}, operation)
            if result:
                for product in group[1:]:
                    product._meli_record_price_sync_result(result, operation)
        return self._meli_price_notice(operation)
