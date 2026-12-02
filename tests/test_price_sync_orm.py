"""Actual price consumers + NoSDK snapshots; synthetic HTTP, disposable ORM only."""
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import urlsplit
import requests
from requests.adapters import HTTPAdapter
from odoo.tests import TransactionCase, tagged
from ..models.meli_util import MeliApiNoSDK
from ..models.price_sync_policy import PriceOperation

@tagged('post_install', '-at_install', 'acode_price')
class TestPriceSync(TransactionCase):
    def setUp(self):
        super().setUp()
        self.company=self.env.company
        self.company.write({'mercadolibre_seller_id':'900002','mercadolibre_pricelist':False})
        self.currency=self.env.ref('base.ARS'); self.currency.active=True
        self.product=self.env['product.product'].create({'name':'Synthetic price publication','list_price':100,'taxes_id':[(5,0,0)],'meli_id':'MLA1','meli_pub':True,'meli_currency':'ARS'})
        self.product.product_tmpl_id.write({'meli_currency':'ARS','meli_pub':True})
        self.operation=PriceOperation()
        self.product=self.product.with_context(acode_price_operation=self.operation)
        self.session=Mock(spec=requests.Session)
        self.adapter=HTTPAdapter(); self.session.get_adapter.return_value=self.adapter
        self.client=MeliApiNoSDK(SimpleNamespace(host='https://example.invalid/proxy',get_session=lambda:self.session))
        self.client.access_token='SYNTHETIC'; self.client.seller_id='900002'
        self.calls=[]; self.overrides={}; self.actual=100
        self.item={'id':'MLA1','seller_id':900002,'currency_id':'ARS','price':90,'variations':[], 'status':'active','sale_terms':[],'shipping':{'mode':'me2','logistic_type':'drop_off'},'pictures':[],'attributes':[]}
        for method in ('get','put','post'):
            getattr(self.session,method).side_effect=lambda url, _method=method, **kw:self.request(_method,url,**kw)
        self.enterContext(patch.object(requests.Session,'request',side_effect=AssertionError('External network forbidden')))

    def request(self, method, url, **kw):
        assert url.startswith('https://example.invalid/proxy/'), url
        path=urlsplit(url).path.removeprefix('/proxy')
        body=kw.get('json'); body=body if body is not None else json.loads(kw.get('data') or '{}')
        self.calls.append((method,path,deepcopy(body),kw))
        if method!='get':
            assert not path.startswith('/pricing-automation/'), 'Never write automation'
            if 'price' in body or 'variations' in body:
                assert kw.get('allow_redirects') is False
                assert self.adapter.max_retries.total==0
        override=self.overrides.get((method,path))
        if isinstance(override,Exception): raise override
        if override is not None: status,data=override
        elif method=='get' and path.startswith('/pricing-automation/'):
            status,data=404,{'error':'automation_not_found'}
        elif method=='get' and path.endswith('/prices'):
            item_id=path.split('/')[2]
            status,data=200,{'id':item_id,'prices':[{'type':'standard','amount':self.actual,'currency_id':'ARS','conditions':{'context_restrictions':[]}}]}
        elif method=='get' and path.startswith('/items/'):
            status,data=200,dict(self.item,id=path.split('/')[2])
        elif method in ('post','put'):
            status,data=200,dict(self.item, id='MLA1')
        else: raise AssertionError((method,path))
        response=requests.Response(); response.status_code=status; response.encoding='utf-8'
        response._content=json.dumps(data).encode(); response.headers['Retry-After']='7'; response.url=url
        return response

    def writes(self): return [(m,p,b) for m,p,b,k in self.calls if m!='get']
    def manual(self): return self.product.product_post_price(meli=self.client)
    def direct(self, body=None, method='put', path='/items/MLA1'):
        return self.product._meli_execute_item_write(self.client,method,path,body or {'price':100,'currency_id':'ARS'},config=self.company)
    def rule(self,state): self.overrides[('get','/pricing-automation/items/MLA1/automation')]=(200,{'item_id':'MLA1','status':state})

    def test_manual_absent_rule_verifies_and_records(self):
        result=self.manual(); self.assertEqual(result['state'],'synced'); self.assertEqual(len(self.writes()),1)
        self.assertEqual(json.loads(self.product.meli_price_error)['state'],'synced')
        self.assertEqual(json.loads(self.product.product_tmpl_id.meli_price_error),{'synced':1})
        self.assertTrue(self.product.meli_price_update)

    def test_active_rule_skips(self):
        self.rule('ACTIVE'); self.assertEqual(self.manual()['state'],'skipped_automation'); self.assertFalse(self.writes())

    def test_paused_rule_preserved(self):
        self.rule('PAUSED'); self.assertEqual(self.manual()['state'],'skipped_automation_paused'); self.assertFalse(self.writes())

    def test_mixed_payload_strips_price_currency_and_keeps_zero_stock(self):
        self.rule('ACTIVE'); original={'price':100,'currency_id':'ARS','available_quantity':0,'title':'Synthetic title'}
        result=self.direct(original); self.assertEqual(result.price_sync['state'],'skipped_automation')
        self.assertEqual(self.writes()[0][2],{'available_quantity':0,'title':'Synthetic title'}); self.assertIn('price',original)

    def test_variations_manual_and_snapshot_independence(self):
        self.item['variations']=[{'id':1},{'id':2}]
        self.assertEqual(self.manual()['state'],'synced')
        self.assertEqual(self.writes()[0][2],{'variations':[{'id':1,'price':'100.0'},{'id':2,'price':'100.0'}]})

    def test_unknown_automation_errors_defer(self):
        for code,body in [(401,{'error':'unauthorized'}),(403,{'error':'forbidden'}),(404,{'error':'item_not_found'}),(500,{}),(200,{})]:
            with self.subTest(code=code):
                self.operation.cache.clear(); self.calls.clear()
                self.overrides[('get','/pricing-automation/items/MLA1/automation')]=(code,body)
                self.assertEqual(self.manual()['state'],'deferred'); self.assertFalse(self.writes())

    def test_warning_200_never_synced(self):
        self.overrides[('put','/items/MLA1')]=(200,{'warnings':[{'code':'item.price.not_modifiable'}]})
        self.assertEqual(self.manual()['state'],'blocked_by_meli')
        self.assertFalse(any(p.endswith('/prices') for m,p,b,k in self.calls))

    def test_400_price_rejection(self):
        self.overrides[('put','/items/MLA1')]=(400,{'error':'validation_error','cause':[{'code':'item.price.not_modifiable'}]})
        self.assertEqual(self.manual()['state'],'blocked_by_meli')

    def test_other_400_and_200_error_are_failures(self):
        for code in (400,200):
            self.operation.written.clear()
            self.overrides[('put','/items/MLA1')]=(code,{'error':'validation_error'})
            self.assertEqual(self.manual()['state'],'failed')

    def test_timeout_reconciles_without_second_write(self):
        self.overrides[('put','/items/MLA1')]=requests.Timeout('synthetic')
        self.assertEqual(self.manual()['state'],'pending_verification')
        self.product=self.product.with_context(acode_price_operation=PriceOperation())
        self.assertEqual(self.manual()['state'],'synced'); self.assertEqual(len(self.writes()),1)

    def test_timeout_mismatch_stays_pending(self):
        self.actual=90; self.overrides[('put','/items/MLA1')]=requests.Timeout('synthetic')
        self.assertEqual(self.manual()['state'],'pending_verification')
        self.product=self.product.with_context(acode_price_operation=PriceOperation())
        self.assertEqual(self.manual()['state'],'pending_verification'); self.assertEqual(len(self.writes()),1)

    def test_200_wrong_effective_amount_not_synced(self):
        self.actual=90; self.assertEqual(self.manual()['state'],'mismatch')

    def test_rate_limit_stops_remaining_operation(self):
        self.overrides[('get','/pricing-automation/items/MLA1/automation')]=(429,{'error':'too_many_requests'})
        self.assertEqual(self.manual()['state'],'deferred'); count=len(self.calls)
        self.assertEqual(self.manual()['state'],'deferred'); self.assertEqual(len(self.calls),count)

    def test_wrong_seller_prevents_write(self):
        self.item['seller_id']=999
        self.assertEqual(self.manual()['state'],'deferred'); self.assertFalse(self.writes())

    def test_new_publication_requires_price_but_no_automation_read(self):
        result=self.direct(method='post',path='/items'); self.assertEqual(result.price_sync['state'],'synced')
        self.assertFalse(any(p.startswith('/pricing-automation/') for m,p,b,k in self.calls))
        self.assertEqual(self.writes()[0][2]['price'],100)

    def test_new_publication_timeout_never_replays_post(self):
        self.overrides[('post','/items')]=requests.Timeout('synthetic')
        self.assertEqual(self.direct(method='post',path='/items').price_sync['state'],'pending_verification')
        self.product=self.product.with_context(acode_price_operation=PriceOperation())
        self.assertEqual(self.direct(method='post',path='/items').price_sync['state'],'pending_verification')
        self.assertEqual(len(self.writes()),1)

    def test_new_variant_rule_defers_whole_payload(self):
        self.rule('ACTIVE'); result=self.direct({'price':100,'attribute_combinations':[{'id':'COLOR','value_name':'Red'}]},method='post',path='/items/MLA1/variations')
        self.assertIn('error',result.json()); self.assertFalse(self.writes())

    def test_price_free_write_needs_no_automation(self):
        self.direct({'title':'Synthetic title'})
        self.assertEqual(len(self.calls),1); self.assertEqual(self.calls[0][0],'put')

    def test_batch_same_item_deduplicated(self):
        second=self.env['product.product'].create({'name':'Synthetic duplicate binding','list_price':100,'meli_id':'MLA1','meli_currency':'ARS','taxes_id':[(5,0,0)]})
        second.product_tmpl_id.meli_currency='ARS'
        result=(self.product|second)._meli_price_batch(meli=self.client)
        self.assertEqual(result['price_counts'],{'synced':2}); self.assertEqual(len(self.writes()),1)

    def test_batch_conflicting_targets_never_writes(self):
        second=self.env['product.product'].create({'name':'Synthetic conflicting binding','list_price':200,'meli_id':'MLA1','meli_currency':'ARS','taxes_id':[(5,0,0)]})
        second.product_tmpl_id.meli_currency='ARS'
        result=(self.product|second)._meli_price_batch(meli=self.client)
        self.assertEqual(result['price_counts'],{'conflict':2}); self.assertFalse(self.calls)

    def test_template_manual_price_action(self):
        with patch.object(type(self.env['meli.util']),'get_new_instance',return_value=self.client):
            result=self.product.product_tmpl_id.product_template_post_price()
        self.assertEqual(result['price_counts'],{'synced':1})

    def test_both_price_wizards_use_policy(self):
        self.rule('ACTIVE')
        with patch.object(type(self.env['meli.util']),'get_new_instance',return_value=self.client), patch.object(self.client,'need_login',return_value=False):
            for model,method,record in [('mercadolibre.product.post','product_post',self.product),('mercadolibre.product.template.post','product_template_post',self.product.product_tmpl_id)]:
                wizard=self.env[model].with_context(active_ids=record.ids).create({'post_price':True})
                result=getattr(wizard,method)(); self.assertEqual(result['price_counts'],{'skipped_automation':1})
        self.assertFalse(self.writes())

    def test_company_batch_records_skips_and_rotates(self):
        self.rule('ACTIVE'); self.company.mercadolibre_cron_post_update_price=True
        result=self.company.meli_update_remote_price(meli=self.client)
        self.assertEqual(result['price_counts'],{'skipped_automation':1}); self.assertTrue(self.product.meli_price_update)
        self.assertFalse(self.writes())

    def _publisher(self, initial=False):
        # Only image transfer is stubbed: the long original body builder,
        # publication branches and guarded HTTP writes run unchanged.
        from ..models import product as product_module
        self.product.product_tmpl_id.write({'meli_title':'Synthetic price publication','meli_currency':'ARS','meli_pub':True})
        self.product.write({'meli_title':'Synthetic price publication','meli_imagen_id':'SYNTHETIC-IMAGE','meli_price':'100.0'})
        if initial: self.product.meli_id=False
        with patch.object(product_module,'get_first_image_to_publish',return_value=b'synthetic'), patch.object(type(self.product),'product_meli_upload_image',return_value={'status':'ok'}):
            return self.product._product_post(meli=self.client,config=self.company)

    def test_real_full_publisher_active_rule_preserves_other_attributes(self):
        self.rule('ACTIVE'); result=self._publisher()
        self.assertEqual(result['state'],'skipped_automation')
        bodies=[b for m,p,b in self.writes() if p=='/items/MLA1']
        self.assertTrue(bodies); self.assertTrue(all('price' not in b and 'currency_id' not in b for b in bodies))

    def test_real_full_publisher_new_item_verified(self):
        result=self._publisher(initial=True)
        self.assertEqual(result['state'],'synced'); self.assertEqual(self.product.meli_id,'MLA1')
        self.assertTrue(any(m=='post' and p=='/items' for m,p,b in self.writes()))

    def test_stock_missing_variant_cannot_bypass_automation(self):
        self.rule('ACTIVE'); template=self.product.product_tmpl_id
        template.write({'meli_pub_as_variant':True,'meli_pub_principal_variant':self.product.id})
        self.item['variations']=[{'id':123,'price':100,'picture_ids':[]}]
        with patch.object(type(self.product),'_is_product_combination',return_value=False), patch.object(type(self.product),'_combination',return_value={'attribute_combinations':[{'id':'COLOR','value_name':'Synthetic'}]}):
            result=self.product.product_post_stock(meli=self.client,config=self.company)
        self.assertIn('error',result); self.assertFalse(self.writes())

    def test_foreign_company_product_deferred(self):
        company=self.env['res.company'].create({'name':'Synthetic other company','mercadolibre_seller_id':'900003'})
        self.product.company_id=company
        result=self.direct(); self.assertEqual(result.price_sync['state'],'deferred'); self.assertFalse(self.writes())

    def test_post_write_verification_failure_preserves_pending(self):
        self.overrides[('get','/items/MLA1/prices')]=(503,{'error':'unavailable'})
        self.assertEqual(self.manual()['state'],'pending_verification')
        self.product=self.product.with_context(acode_price_operation=PriceOperation())
        self.assertEqual(self.manual()['state'],'pending_verification'); self.assertEqual(len(self.writes()),1)

    def test_same_operation_repeated_write_deduplicated(self):
        self.assertEqual(self.manual()['state'],'synced'); self.assertEqual(self.manual()['state'],'synced')
        self.assertEqual(len(self.writes()),1)

    def test_client_seller_mismatch_never_queries(self):
        self.client.seller_id='999'
        self.assertEqual(self.manual()['state'],'deferred'); self.assertFalse(self.calls)

    def test_failed_preflight_cannot_erase_uncertain_write(self):
        self.overrides[('put','/items/MLA1')]=requests.Timeout('synthetic')
        self.assertEqual(self.manual()['state'],'pending_verification')
        self.product=self.product.with_context(acode_price_operation=PriceOperation())
        self.overrides[('get','/items/MLA1')]=(401,{'error':'unauthorized'})
        self.assertEqual(self.manual()['state'],'pending_verification')
        self.assertTrue(json.loads(self.product.meli_price_error)['write_attempted'])
        self.assertEqual(len(self.writes()),1)

    def test_real_full_single_variation_cannot_bypass_policy(self):
        self.rule('ACTIVE'); self.item['variations']=[{'id':123,'price':90,'picture_ids':[]}]
        result=self._publisher(); self.assertEqual(result['state'],'skipped_automation')
        bodies=[b for m,p,b in self.writes() if p=='/items/MLA1']
        self.assertTrue(bodies)
        self.assertTrue(any(b.get('variations') for b in bodies))
        self.assertTrue(all('price' not in v for b in bodies for v in b.get('variations',[])))

    def test_real_full_principal_variations_policy(self):
        self.rule('ACTIVE'); self.item['variations']=[{'id':123,'price':90,'picture_ids':[],'attributes':[]}]
        self.product.product_tmpl_id.write({'meli_pub_as_variant':True,'meli_pub_principal_variant':self.product.id})
        with patch.object(type(self.product),'_is_product_combination',return_value=True):
            result=self._publisher()
        self.assertEqual(result['state'],'skipped_automation')
        bodies=[b for m,p,b in self.writes() if p=='/items/MLA1']
        self.assertTrue(any(b.get('variations') for b in bodies))
        self.assertTrue(all('price' not in v for b in bodies for v in b.get('variations',[])))

    def test_batch_unexpected_exception_keeps_reconciliation_marker(self):
        with patch.object(type(self.product),'product_post_price',side_effect=ValueError('synthetic after possible write')):
            result=self.product._meli_price_batch(meli=self.client)
        self.assertEqual(result['price_counts'],{'pending_verification':1})
        self.assertTrue(json.loads(self.product.meli_price_error)['write_attempted'])

    def test_catalog_rule_preserves_requested_binding(self):
        self.overrides[('get','/pricing-automation/items/MLA1/automation')]=(200,{'item_id':'MLA2','status':'ACTIVE'})
        result=self.manual()['price_sync']
        self.assertEqual(result['effective_item_id'],'MLA2'); self.assertEqual(self.product.meli_id,'MLA1'); self.assertFalse(self.writes())

    def test_get_automation_timeout_no_write(self):
        self.overrides[('get','/pricing-automation/items/MLA1/automation')]=requests.Timeout('synthetic')
        self.assertEqual(self.manual()['state'],'deferred'); self.assertFalse(self.writes())

    def test_new_variant_timeout_not_verified_from_parent_price(self):
        path='/items/MLA1/variations'; self.overrides[('post',path)]=requests.Timeout('synthetic')
        self.assertEqual(self.direct(method='post',path=path).price_sync['state'],'pending_verification')
        self.product=self.product.with_context(acode_price_operation=PriceOperation())
        self.assertEqual(self.direct(method='post',path=path).price_sync['state'],'pending_verification')
        self.assertEqual(len(self.writes()),1)
        self.assertFalse(any(p.endswith('/prices') for m,p,b,k in self.calls))

    def test_mismatch_is_reconciled_not_blindly_written_again(self):
        self.actual=90
        self.assertEqual(self.manual()['state'],'mismatch')
        self.product=self.product.with_context(acode_price_operation=PriceOperation())
        self.assertEqual(self.manual()['state'],'mismatch'); self.assertEqual(len(self.writes()),1)
        self.actual=100
        self.assertEqual(self.manual()['state'],'synced'); self.assertEqual(len(self.writes()),1)

    def test_malformed_warning_after_write_is_uncertain(self):
        self.overrides[('put','/items/MLA1')]=(200,{'warnings':'unrecognized structure'})
        self.assertEqual(self.manual()['state'],'pending_verification')
        self.assertTrue(json.loads(self.product.meli_price_error)['write_attempted'])

    def test_fixed_price_retains_cents(self):
        self.product.write({'meli_price_fixed':True,'meli_price':'495.69'})
        self.actual=495.69
        self.assertEqual(self.manual()['state'],'synced')
        self.assertEqual(self.writes()[0][2]['price'],'495.69')

    def test_tax_calculation_preserved(self):
        self.company.mercadolibre_tax_included='tax_excluded'
        tax=self.env['account.tax'].create({'name':'Synthetic VAT','amount':21,'amount_type':'percent','type_tax_use':'sale','company_id':self.company.id})
        self.product.taxes_id=tax; self.actual=121
        self.assertEqual(self.manual()['state'],'synced'); self.assertEqual(self.writes()[0][2]['price'],'121.0')

    def test_optional_sdk_factory_reuses_observable_transport(self):
        adapter=SimpleNamespace(seller_id=self.client.seller_id,access_token='SYNTHETIC',_nosdk_para_escritura=lambda:self.client)
        result=self.product.product_post_price(meli=adapter)
        self.assertEqual(result['state'],'synced'); self.assertEqual(len(self.writes()),1)

    def test_rate_limit_in_batch_defers_other_items_without_more_http(self):
        other=self.env['product.product'].create({'name':'Synthetic second item','meli_id':'MLA2','meli_currency':'ARS','list_price':100,'taxes_id':[(5,0,0)]})
        self.overrides[('get','/pricing-automation/items/MLA1/automation')]=(429,{'error':'too_many_requests'})
        result=(self.product|other)._meli_price_batch(meli=self.client)
        self.assertEqual(result['price_counts'],{'deferred':2}); self.assertEqual(len(self.calls),2); self.assertFalse(self.writes())
