"""Synthetic price contracts, no Odoo or external IO."""
import unittest
from _acode_test_support import load_pure_module, block_network
p = load_pure_module('acode_price_policy', 'price_sync_policy.py')

class TestPricePolicy(unittest.TestCase):
    def setUp(self):
        self.addCleanup(block_network().close)

    def test_automation_absence_requires_specific_error(self):
        for status, body, expected in [(404, {'error':'automation_not_found'},'allowed'),
                (404, {'error':'item_not_found'},'deferred'), (204, None,'deferred'),
                (200, {'item_id':'MLA2','status':'ACTIVE'},'skipped_automation'),
                (200, {'item_id':'MLA1','status':'PAUSED'},'skipped_automation_paused'),
                (200, {'status':'ACTIVE'},'deferred'), (200, {'item_id':'MLA1','status':'UNKNOWN'},'deferred')]:
            with self.subTest(status=status, body=body):
                self.assertEqual(p.automation_state(status,body,'MLA1')['state'],expected)

    def test_strip_is_independent_and_preserves_other_attributes(self):
        original={'price':100,'currency_id':'ARS','title':'Synthetic','variations':[{'id':1,'price':100},{'id':2,'price':100,'available_quantity':0}]}
        self.assertEqual(p.strip_price(original),{'title':'Synthetic','variations':[{'id':2,'available_quantity':0}]})
        self.assertEqual(original['price'],100)
        self.assertTrue(p.inseparable('put','/items/MLA1',{'variations':[{'price':100}]}))
        self.assertFalse(p.inseparable('put','/items/MLA1',original))

    def test_invalid_price_and_variations_fail_closed(self):
        for value in (None, True, 0, -1, 'NaN','Infinity','invalid'):
            with self.subTest(value=value), self.assertRaises(p.PriceContractError): p.amount(value)
        for value in (None, {}, [None]):
            with self.subTest(value=value), self.assertRaises(p.PriceContractError): p.has_price({'variations':value})
        with self.assertRaises(p.PriceContractError): p.target_amount({'price':100,'variations':[{'price':200}]})

    def test_standard_price_ignores_promotion_and_selects_channel(self):
        rows=[{'type':'promotion','amount':25}, {'type':'standard','amount':100,'currency_id':'ARS','conditions':{'context_restrictions':[]}}, {'type':'standard','amount':110,'currency_id':'ARS','conditions':{'context_restrictions':['channel_marketplace']}}]
        self.assertEqual(p.standard_price({'id':'MLA1','prices':rows},'MLA1','ARS'),110)
        self.assertTrue(p.same_amount('110.004',110,.01))
        self.assertFalse(p.same_amount('110.006',110,.01))

    def test_ambiguous_missing_currency_or_invalid_time_not_verified(self):
        row={'type':'standard','amount':100,'currency_id':'ARS','conditions':{'context_restrictions':[]}}
        for rows in ([], [dict(row,currency_id='USD')], [row,dict(row,amount=200)], [dict(row,conditions={'context_restrictions':[], 'end_time':'invalid'})]):
            with self.subTest(rows=rows), self.assertRaises(p.PriceContractError): p.standard_price({'id':'MLA1','prices':rows},'MLA1','ARS')

    def test_warnings_nested_and_currency(self):
        for body in ({'error':'item.price.not_modifiable'}, {'warnings':[{'code':'item.price.not_modifiable'}]}, {'cause':[{'references':['variations.price']}]}): self.assertTrue(p.price_warning(body))
        self.assertFalse(p.price_warning({'warnings':[{'code':'other'}]}))

    def test_ten_thousand_rows_cache_deduplicates_accounts_and_expires(self):
        clock=[0]; operation=p.PriceOperation(clock=lambda:clock[0]); reads=0
        for index in range(10000):
            key=('automation',index%2,'MLA'+str(index%2000))
            if operation.get(key) is None:
                reads+=1; operation.put(key,{'state':'allowed'})
        self.assertEqual(reads,2000)
        self.assertIsNone(operation.get(('automation',1,'MLA0')))
        result=operation.get(('automation',0,'MLA0')); result['state']='changed'
        self.assertEqual(operation.get(('automation',0,'MLA0'))['state'],'allowed')
        clock[0]=30
        self.assertIsNone(operation.get(('automation',0,'MLA0')))

if __name__=='__main__': unittest.main()
