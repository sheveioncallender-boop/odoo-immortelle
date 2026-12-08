import copy
import importlib.util
import pathlib
import unittest
from decimal import Decimal

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('bridge_core', ROOT / 'immortelle_woo_bridge/core.py')
core = importlib.util.module_from_spec(spec)
spec.loader.exec_module(core)


def order():
    return {'schema': 2, 'order_id': 77, 'order_number': '8336', 'revision': 1,
            'created_at': '2026-11-23T12:00:00Z', 'status': 'pending', 'currency': 'TTD',
            'total': '235.00', 'tax_total': '0.00', 'discount_total': '0.00',
            'billing': {'country': 'TT', 'email': 'test@example.invalid'}, 'shipping': {'country': 'TT'},
            'customer_id': 0, 'special_tender': False,
            'payment': {'gateway': 'stripe', 'transaction_id': '', 'paid_at': None, 'captured': False}, 'refunds': [],
            'shipping_lines': [], 'fee_lines': [], 'lines': [
                {'id': 6, 'product_id': 2559, 'variation_id': 8184, 'quantity': '1',
                 'subtotal': '235', 'subtotal_tax': '0', 'total': '235', 'tax': '0',
                 'label': 'Customer-facing candle name', 'type': 'variation', 'bundle_parent': 0, 'bundle_children': [],
                 'bundled_item_id': 0, 'priced_individually': False}]}


class ProtocolTests(unittest.TestCase):
    def test_signature_accepts_exact_body(self):
        secret, body, path = 'x' * 48, b'{"stock":2}', '/stock'
        sig = core.signature(secret, 'POST', path, 1000, body)
        self.assertTrue(core.verify_signature(secret, 'POST', path, '1000', body, sig, 1005))

    def test_signature_rejects_tampering_route_method_and_age(self):
        secret, body = 'x' * 48, b'{"stock":2}'
        sig = core.signature(secret, 'POST', '/stock', 1000, body)
        for method, path, data, now in [('GET', '/stock', body, 1000), ('POST', '/order', body, 1000),
                                        ('POST', '/stock', b'{"stock":9}', 1000), ('POST', '/stock', body, 1301)]:
            self.assertFalse(core.verify_signature(secret, method, path, 1000, data, sig, now))

    def test_oversized_and_missing_secret_rejected(self):
        self.assertFalse(core.verify_signature('', 'POST', '/', 1, b'', '', 1))
        self.assertFalse(core.verify_signature('x'*48, 'POST', '/', 1, b'x'*(core.MAX_BODY+1), '', 1))

    def test_decimal_rejects_unsafe_values(self):
        for value in [float('nan'), 'NaN', 'Infinity', '1e7', None, True, '12.34x']:
            with self.assertRaises(core.ReviewRequired): core.money(value)

    def test_order_total_reconciliation(self):
        payload = order()
        core.validate_order(payload)
        payload['total'] = '235.02'
        with self.assertRaises(core.ReviewRequired): core.validate_order(payload)

    def test_shipping_discount_and_tax_reconcile(self):
        payload = order()
        payload['lines'][0].update(total='200', tax='25')
        payload.update(tax_total='26.25', total='236.25', discount_total='35')
        payload['shipping_lines'] = [{'id': 7, 'method': 'flat_rate', 'instance_id': 1,
                                      'label': 'Delivery', 'total': '10', 'tax': '1.25'}]
        core.validate_order(payload)

    def test_duplicate_line_rejected(self):
        payload = order(); payload['lines'] *= 2; payload['total'] = '470'
        with self.assertRaises(core.ReviewRequired): core.validate_order(payload)

    def test_catalog_write_fields_rejected(self):
        for field in ['product_updates', 'standard_price', 'name', 'bom_ids', 'default_code']:
            payload = order(); payload[field] = 'Overwrite'
            with self.assertRaises(core.ReviewRequired): core.validate_order(payload)

    def test_fractional_or_negative_website_quantity_rejected(self):
        for qty in ['0', '-1', '0.5', '10001']:
            payload = order(); payload['lines'][0]['quantity'] = qty
            with self.assertRaises(core.ReviewRequired): core.validate_order(payload)

    def test_price_display_name_does_not_control_identity(self):
        original = order(); renamed = copy.deepcopy(original)
        renamed['lines'][0]['label'] = 'A completely different marketing headline'
        self.assertEqual(core.commercial_fingerprint(original), core.commercial_fingerprint(renamed))
        renamed['lines'][0]['variation_id'] = 8185
        self.assertNotEqual(core.commercial_fingerprint(original), core.commercial_fingerprint(renamed))

    def test_out_of_order_and_duplicate_event(self):
        self.assertEqual(core.revision_action(5, 'a', 4, 'b'), 'stale')
        self.assertEqual(core.revision_action(5, 'a', 5, 'a'), 'duplicate')
        self.assertEqual(core.revision_action(5, 'a', 6, 'b'), 'apply')
        with self.assertRaises(core.ReviewRequired): core.revision_action(5, 'a', 5, 'b')

    def test_payment_capture_not_a_commercial_edit(self):
        original = order(); paid = copy.deepcopy(original)
        paid.update(status='processing', revision=2, payment={'captured': True})
        self.assertEqual(core.commercial_fingerprint(original), core.commercial_fingerprint(paid))

    def test_credit_tender_never_disguised_as_fee(self):
        payload = order(); payload['fee_lines'] = [{'total': '-50', 'tax': '0'}]; payload['total'] = '185'
        with self.assertRaises(core.ReviewRequired): core.validate_order(payload)

    def test_tax_mismatch_rejected(self):
        payload = order(); payload['tax_total'] = '10'
        with self.assertRaises(core.ReviewRequired): core.validate_order(payload)

    def test_timestamp_requires_timezone(self):
        with self.assertRaises(core.ReviewRequired): core.utc('2026-11-23 12:00:00')
        self.assertEqual(core.utc('2026-11-23T08:00:00-04:00'), core.utc('2026-11-23T12:00:00Z'))

    def test_bundle_allocation_preserves_every_cent(self):
        result = core.allocate_minor('100.00', [1, 1, 1])
        self.assertEqual(result, [Decimal('33.34'), Decimal('33.33'), Decimal('33.33')])
        self.assertEqual(sum(result), Decimal('100'))

    def test_missing_keys_and_malformed_nested_data_require_review(self):
        for key in order():
            payload = order(); del payload[key]
            with self.subTest(missing=key), self.assertRaises(core.ReviewRequired):
                core.validate_order(payload)
        for key in ['payment', 'lines', 'shipping_lines', 'fee_lines', 'refunds', 'billing', 'shipping']:
            for bad in [None, 'invalid', 4]:
                payload = order(); payload[key] = bad
                with self.subTest(key=key, bad=bad), self.assertRaises(core.ReviewRequired):
                    core.validate_order(payload)

    def test_capture_evidence_and_nested_catalog_writes_rejected(self):
        for change in [{'captured': 'yes'}, {'captured': True}, {'standard_price': '0'}]:
            payload = order(); payload['payment'].update(change)
            with self.assertRaises(core.ReviewRequired): core.validate_order(payload)
        payload = order()
        payload['payment'].update(captured=True, transaction_id='ch_staging', paid_at='2026-11-23T12:01:00Z')
        core.validate_order(payload)

    def test_database_integer_limits_and_bool_ids(self):
        for bad in [True, 2**31, -1]:
            for key in ['order_id', 'revision', 'customer_id']:
                payload = order(); payload[key] = bad
                with self.subTest(key=key, bad=bad), self.assertRaises(core.ReviewRequired):
                    core.validate_order(payload)

    def test_invalid_signature_text_returns_false(self):
        for supplied in [None, '\u00e9' * 64, 'a' * 63, 1]:
            self.assertFalse(core.verify_signature('x'*48, 'POST', '/', 1, b'', supplied, 1))

    def test_duplicate_refunds_and_shipping_line_ids_rejected(self):
        payload = order()
        payload['refunds'] = [{'id': 100, 'amount': '10', 'created_at': '2026-11-23T12:00:00Z'}] * 2
        with self.assertRaises(core.ReviewRequired): core.validate_order(payload)
        payload = order()
        payload['shipping_lines'] = [{'id': 6, 'method': 'local_pickup', 'instance_id': 2,
                                      'label': 'Pickup', 'total': '0', 'tax': '0'}]
        with self.assertRaises(core.ReviewRequired): core.validate_order(payload)


if __name__ == '__main__': unittest.main()
