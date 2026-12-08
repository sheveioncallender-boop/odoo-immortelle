import copy
import unittest
from decimal import Decimal
from test_core import core, order


def example():
    payload = order()
    base = payload['lines'][0]
    parent = dict(base, id=101, product_id=16583, variation_id=0, type='bundle',
                  label='Layering Duo', quantity='2', subtotal='440', total='400', bundle_children=[102,103])
    mist = dict(base, id=102, product_id=16347, variation_id=16348, quantity='2', subtotal='0', total='0',
                bundle_parent=101, bundled_item_id=46)
    oil = dict(base, id=103, product_id=2610, variation_id=2620, quantity='2', subtotal='0', total='0',
               bundle_parent=101, bundled_item_id=47)
    payload.update(lines=[parent,mist,oil], total='400', discount_total='40')
    policy = {16583: {'slots': {46:{'identities':[(16347,16348)],'min':1,'max':1},
                              47:{'identities':[(2610,2620)],'min':1,'max':1}},
                      'weights': {(16347,16348):'90',(2610,2620):'60'}}}
    return payload, policy


class BundleTests(unittest.TestCase):
    def test_exact_parent_total_allocated_to_children_once(self):
        payload, policies = example()
        core.validate_order(payload)
        plan = core.plan_order_items(payload['lines'], policies)
        self.assertEqual(len(plan), 1)
        self.assertEqual([(line['id'], gross) for line,gross in plan[0]['items']],
                         [(102,Decimal('240')), (103,Decimal('160'))])
        self.assertNotIn(101, [line['id'] for line,gross in plan[0]['items']])

    def test_missing_or_orphan_child_rejected(self):
        for mutate in [lambda p:p['lines'].pop(),
                       lambda p:p['lines'][0].update(bundle_children=[102]),
                       lambda p:p['lines'][2].update(bundle_parent=999)]:
            payload, policy=example(); mutate(payload)
            with self.assertRaises(core.ReviewRequired):core.plan_order_items(payload['lines'],policy)

    def test_unapproved_variation_and_missing_required_slot(self):
        payload, policy=example(); payload['lines'][1]['variation_id']=999
        with self.assertRaises(core.ReviewRequired):core.plan_order_items(payload['lines'],policy)
        payload, policy=example(); payload['lines'].pop(); payload['lines'][0]['bundle_children']=[102]
        with self.assertRaises(core.ReviewRequired):core.plan_order_items(payload['lines'],policy)

    def test_quantity_per_bundle_must_match_slot(self):
        for quantity in ['1','3','4']:
            payload, policy=example(); payload['lines'][1]['quantity']=quantity
            with self.assertRaises(core.ReviewRequired):core.plan_order_items(payload['lines'],policy)

    def test_individually_priced_or_nested_items_require_review(self):
        for change in [{'priced_individually':True},{'total':'1'},{'type':'bundle'},{'bundle_children':[103]}]:
            payload, policy=example();payload['lines'][1].update(change)
            with self.assertRaises(core.ReviewRequired):core.plan_order_items(payload['lines'],policy)

    def test_plain_order_and_bundle_can_coexist(self):
        payload, policy=example();payload['lines'].append(order()['lines'][0])
        plan=core.plan_order_items(payload['lines'],policy)
        self.assertEqual(sum(g for group in plan for _,g in group['items']),Decimal('635'))

    def test_child_order_does_not_break_relationships(self):
        payload, policy=example();payload['lines'].reverse()
        self.assertEqual(len(core.plan_order_items(payload['lines'],policy)[0]['items']),2)

    def test_duplicate_slot_or_child_is_rejected(self):
        payload, policy=example();payload['lines'][2]['bundled_item_id']=46
        with self.assertRaises(core.ReviewRequired):core.plan_order_items(payload['lines'],policy)
        payload, policy=example();payload['lines'][0]['bundle_children']=[102,102,103]
        with self.assertRaises(core.ReviewRequired):core.plan_order_items(payload['lines'],policy)

    def test_optional_omitted_slot_allowed(self):
        payload, policy=example();policy[16583]['slots'][47]['min']=0
        payload['lines'].pop();payload['lines'][0]['bundle_children']=[102]
        self.assertEqual(core.plan_order_items(payload['lines'],policy)[0]['items'][0][1],Decimal('400'))

    def test_unapproved_bundle_and_invalid_reference_prices_rejected(self):
        payload, policy=example()
        with self.assertRaises(core.ReviewRequired):core.plan_order_items(payload['lines'],{})
        for weight in ['0','-1','NaN','Infinity']:
            policy[16583]['weights'][(16347,16348)]=weight
            with self.assertRaises(core.ReviewRequired):core.plan_order_items(payload['lines'],policy)

    def test_half_cent_total_not_silently_rounded(self):
        with self.assertRaises(core.ReviewRequired):core.allocate_minor('1.005',[1,1])


if __name__ == '__main__': unittest.main()
