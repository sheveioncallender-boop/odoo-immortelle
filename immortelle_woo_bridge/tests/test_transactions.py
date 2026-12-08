"""Native ORM tests. Synthetic data only, in a disposable test database.

These tests never contact WordPress or a payment gateway. Stock, sales, invoice,
payment and reconciliation methods are real Odoo methods; only HTTP and the
cron commit boundary are mocked. They are not a live-store acceptance test.
"""
import copy
import json
import os
from datetime import timedelta
from unittest.mock import Mock, patch

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import new_test_user, tagged
from odoo.addons.account.tests.common import AccountTestInvoicingCommon

from ..core import ReviewRequired
from ..models.bridge import QUIET


@tagged('post_install', '-at_install')
class TestBridgeTransactions(AccountTestInvoicingCommon):
    country_code = 'US'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, **QUIET))
        cls.company = cls.env.company
        cls.warehouse = cls.env['stock.warehouse'].search([
            ('company_id', '=', cls.company.id)], limit=1)
        cls.warehouse.write({'delivery_steps': 'ship_only'})
        cls.warehouse.out_type_id.reservation_method = 'at_confirm'
        cls.second_warehouse = cls.env['stock.warehouse'].create({
            'name': 'Synthetic second warehouse', 'code': 'TWO',
            'company_id': cls.company.id, 'delivery_steps': 'ship_only'})
        cls.second_warehouse.out_type_id.reservation_method = 'at_confirm'
        cls.service_user = new_test_user(
            cls.env, login='synthetic_bridge_service',
            groups='base.group_user,base.group_partner_manager,immortelle_woo_bridge.group_bridge_service,'
                   'sales_team.group_sale_salesman_all_leads,stock.group_stock_user,'
                   'mrp.group_mrp_user,account.group_account_user',
            company_id=cls.company.id,
            company_ids=[Command.set(cls.company.ids)],
        )
        cls.item = cls._create_product(
            name='Synthetic Odoo master product', default_code='SYNTHETIC-001',
            is_storable=True, type='consu', invoice_policy='delivery',
            list_price=112.5, standard_price=40, taxes_id=[Command.clear()],
            company_id=cls.company.id,
        )
        cls.item2 = cls._create_product(
            name='Synthetic component', default_code='SYNTHETIC-002',
            is_storable=True, type='consu', invoice_policy='delivery',
            list_price=30, standard_price=10, taxes_id=[Command.clear()],
            company_id=cls.company.id,
        )
        cls.env['stock.quant']._update_available_quantity(cls.item, cls.warehouse.lot_stock_id, 10)
        cls.env['stock.quant']._update_available_quantity(cls.item2, cls.warehouse.lot_stock_id, 30)
        cls.pricelist = cls.env['product.pricelist'].create({
            'name': 'Synthetic website currency', 'currency_id': cls.company.currency_id.id,
            'company_id': cls.company.id})
        cls.bank = cls.company_data['default_journal_bank']
        cls.method = cls.bank.inbound_payment_method_line_ids[:1]
        if not cls.method.payment_account_id:
            cls.method.payment_account_id = cls.env['account.account'].create({
                'name': 'Synthetic outstanding receipts', 'code': '199991',
                'account_type': 'asset_current', 'reconcile': True,
                'company_ids': [Command.set(cls.company.ids)]})

    def setUp(self):
        super().setUp()
        self.env_patch = patch.dict(os.environ, {
            'IMMORTELLE_WOO_ALLOWED_HOSTS': 'store.example.invalid',
            'IMMORTELLE_WOO_SHARED_SECRET': 'synthetic-test-only-' + 'x' * 48,
        })
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.http_patch = patch('requests.sessions.Session.request',
                                side_effect=AssertionError('External HTTP forbidden in native tests'))
        self.http_patch.start()
        self.addCleanup(self.http_patch.stop)
        self.store = self.env['immortelle.woo.store'].create({
            'name': 'Synthetic connection', 'key': 'synthetic',
            'website_url': 'https://store.example.invalid',
            'company_id': self.company.id, 'user_id': self.service_user.id,
            'warehouse_id': self.warehouse.id, 'pricelist_ids': [Command.set(self.pricelist.ids)],
            'tax_policy': 'explicit', 'cutover_at': fields.Datetime.now() - timedelta(days=1),
            'acceptance_complete': True,
        })
        self.mapping = self.env['immortelle.woo.mapping'].create({
            'store_id': self.store.id, 'woo_product_id': 101, 'woo_variation_id': 102,
            'product_id': self.item.id, 'website_label': 'Synthetic marketing name',
            'units_per_woo': 1, 'evidence': 'Synthetic fixture; not a real product mapping',
            'approved': True,
        })
        self.store.action_enable()
        self.service = self.store.with_user(self.service_user).with_company(self.company).with_context(
            allowed_company_ids=[self.company.id], **QUIET)

    def payload(self, **changes):
        stamp = fields.Datetime.now().isoformat() + 'Z'
        data = {
            'schema': 2, 'order_id': 10001, 'order_number': 'SYNTHETIC-10001', 'revision': 1,
            'created_at': stamp, 'status': 'pending', 'currency': self.company.currency_id.name,
            'total': '112.50', 'tax_total': '0', 'discount_total': '0',
            'billing': {'country': 'TT', 'email': 'synthetic@example.invalid', 'first_name': 'Synthetic'},
            'shipping': {'country': 'TT', 'first_name': 'Synthetic'}, 'customer_id': 51,
            'special_tender': False, 'customer_note': 'Synthetic transaction test',
            'payment': {'gateway': 'stripe', 'transaction_id': '', 'paid_at': None, 'captured': False},
            'refunds': [], 'shipping_lines': [], 'fee_lines': [],
            'lines': [{'id': 1, 'product_id': 101, 'variation_id': 102, 'quantity': '1',
                       'subtotal': '112.50', 'subtotal_tax': '0', 'total': '112.50', 'tax': '0',
                       'label': 'Website marketing label', 'type': 'variation', 'bundle_parent': 0,
                       'bundle_children': [], 'bundled_item_id': 0, 'priced_individually': False}],
        }
        data.update(changes)
        return data

    def accept(self, payload=None, expected='ready'):
        payload = payload or self.payload()
        receipt = self.service._accept(payload)
        record = self.env['immortelle.woo.order'].search([
            ('store_id', '=', self.store.id), ('woo_id', '=', payload['order_id'])])
        details = receipt.get('message') or str([
            (move.state, move.product_uom_qty, move.quantity, move.product_uom.name)
            for move in record.sale_id.picking_ids.move_ids])
        self.assertEqual(receipt['state'], expected, details)
        self.assertEqual(len(record), 1)
        return record, receipt

    def free(self, product=None, warehouse=None):
        return (product or self.item).with_context(location=(warehouse or self.warehouse).lot_stock_id.id).free_qty

    def capture(self, data):
        data = copy.deepcopy(data)
        data.update(status='processing', revision=data['revision'] + 1)
        data['payment'].update(captured=True, transaction_id='synthetic_capture_1', paid_at=data['created_at'])
        return data

    def gateway(self):
        self.env['immortelle.woo.gateway'].create({
            'store_id': self.store.id, 'code': 'stripe', 'currency_id': self.company.currency_id.id,
            'journal_id': self.bank.id, 'method_line_id': self.method.id, 'approved': True})
        self.store.write({'auto_payments': True, 'auto_invoices': True})

    def deliver(self, record):
        picking = record.sale_id.picking_ids.filtered(lambda p: p.state != 'cancel')
        for move in picking.move_ids:
            move.write({'quantity': move.product_uom_qty, 'picked': True})
        picking.button_validate()
        self.assertTrue(all(p.state == 'done' for p in picking))

    def test_service_reserves_without_changing_product_master(self):
        before = (self.item.name, self.item.default_code, self.item.standard_price)
        record, receipt = self.accept()
        self.assertTrue(receipt['reserved'])
        self.assertEqual(record.sale_id.state, 'sale')
        self.assertEqual(self.free(), 9)
        self.assertEqual((self.item.name, self.item.default_code, self.item.standard_price), before)
        self.assertEqual(record.sale_id.order_line.imb_website_label, 'Website marketing label')
        self.assertFalse(record.payment_id)
        self.assertFalse(record.sale_id.invoice_ids)

    def test_duplicate_and_stale_events_do_not_duplicate_sale_or_stock(self):
        data = self.payload(revision=3)
        record, _ = self.accept(data)
        sale = record.sale_id
        self.assertEqual(self.service._accept(data)['result'], 'duplicate')
        data['revision'] = 2
        self.assertEqual(self.service._accept(data)['result'], 'stale')
        self.assertEqual(record.sale_id, sale)
        self.assertEqual(self.free(), 9)

    def test_reused_revision_with_different_body_rejected(self):
        data = self.payload()
        self.accept(data)
        data['customer_note'] = 'different body'
        with self.assertRaises(ReviewRequired):
            self.service._accept(data)

    def test_insufficient_stock_rolls_back_sale_and_reservation(self):
        data = self.payload(total='1237.50')
        data['lines'][0].update(quantity='11', subtotal='1237.50', total='1237.50')
        record, receipt = self.accept(data, expected='review')
        self.assertFalse(record.sale_id)
        self.assertFalse(receipt['reserved'])
        self.assertEqual(self.free(), 10)

    def test_last_unit_cannot_be_reserved_by_second_order(self):
        self.env['stock.quant']._update_available_quantity(self.item, self.warehouse.lot_stock_id, -9)
        self.accept()
        record, _ = self.accept(self.payload(order_id=10002), expected='review')
        self.assertFalse(record.sale_id)
        self.assertEqual(self.free(), 0)

    def test_unapproved_mapping_has_no_sale(self):
        self.mapping.approved = False
        record, _ = self.accept(expected='review')
        self.assertFalse(record.sale_id)

    def test_zero_cost_has_no_sale(self):
        self.item.standard_price = 0
        record, _ = self.accept(expected='review')
        self.assertFalse(record.sale_id)

    def test_unit_multiplier_uses_odoo_unit(self):
        self.store.action_pause()
        self.mapping.units_per_woo = 2
        self.store.action_enable()
        record, _ = self.accept()
        self.assertEqual(record.sale_id.order_line.product_uom_qty, 2)
        self.assertEqual(record.sale_id.amount_total, 112.5)
        self.assertEqual(self.free(), 8)

    def test_cancel_unpaid_releases_reservation(self):
        data = self.payload()
        record, _ = self.accept(data)
        data.update(status='cancelled', revision=2)
        self.accept(data, expected='cancelled')
        self.assertEqual(record.sale_id.state, 'cancel')
        self.assertEqual(self.free(), 10)

    def test_expiry_and_late_capture_require_review(self):
        data = self.payload()
        record, _ = self.accept(data)
        record.hold_until = fields.Datetime.now() - timedelta(minutes=1)
        record.with_user(self.service_user)._expire_pending()
        self.assertEqual(record.state, 'cancelled')
        self.assertEqual(self.free(), 10)
        self.accept(self.capture(data), expected='review')
        self.assertFalse(record.payment_id)

    def test_captured_pending_never_expires(self):
        data = self.capture(self.payload())
        data['status'] = 'pending'
        record, _ = self.accept(data)
        record.hold_until = fields.Datetime.now() - timedelta(minutes=1)
        record.with_user(self.service_user)._expire_pending()
        self.assertEqual(record.sale_id.state, 'sale')
        self.assertEqual(self.free(), 9)

    def test_confirmed_commercial_edit_preserves_original_sale(self):
        data = self.payload()
        record, _ = self.accept(data)
        data.update(revision=2, total='100')
        data['lines'][0].update(subtotal='100', total='100')
        self.accept(data, expected='review')
        self.assertEqual(record.sale_id.amount_total, 112.5)
        self.assertEqual(self.free(), 9)

    def test_display_name_change_does_not_edit_odoo_product(self):
        data = self.payload()
        record, _ = self.accept(data)
        data['revision'] = 2
        data['lines'][0]['label'] = 'New marketing headline'
        self.accept(data)
        self.assertEqual(self.item.name, 'Synthetic Odoo master product')
        self.assertEqual(self.free(), 9)

    def test_historical_order_and_paused_connection_rejected(self):
        with self.assertRaises(ReviewRequired):
            self.service._accept(self.payload(created_at='2020-01-01T00:00:00Z'))
        self.store.action_pause()
        with self.assertRaises(ReviewRequired):
            self.service._accept(self.payload())

    def test_acceptance_cannot_be_bypassed_by_write(self):
        self.store.action_pause()
        self.store.acceptance_complete = False
        with self.assertRaises(UserError):
            self.store.write({'enabled': True})
        self.assertFalse(self.store.enabled)

    def test_cutover_permanent_and_service_cannot_reconfigure(self):
        self.store.action_pause()
        with self.assertRaises(UserError):
            self.store.cutover_at = fields.Datetime.now()
        with self.assertRaises(AccessError):
            self.service.write({'auto_payments': True})

    def test_gift_card_tender_is_held_without_creating_revenue(self):
        record, _ = self.accept(self.payload(special_tender=True), expected='review')
        self.assertFalse(record.sale_id)
        self.assertFalse(record.payment_id)

    def test_capture_invoice_reconciliation_and_retries(self):
        self.gateway()
        data = self.capture(self.payload())
        record, _ = self.accept(data)
        self.assertTrue(record.payment_id.move_id)
        self.assertEqual(record.payment_id.move_id.state, 'posted')
        self.assertEqual(sum(record.payment_id.move_id.line_ids.mapped('balance')), 0)
        self.assertFalse(record.sale_id.invoice_ids)
        payment = record.payment_id
        self.deliver(record)
        record.with_user(self.service_user)._accounting()
        invoice = record.sale_id.invoice_ids
        self.assertEqual(len(invoice), 1)
        self.assertEqual(invoice.state, 'posted')
        self.assertEqual(invoice.amount_residual, 0)
        self.assertAlmostEqual(sum(invoice.line_ids.mapped('balance')), 0)
        self.service._accept(data)
        record.with_user(self.service_user)._accounting()
        self.assertEqual(record.payment_id, payment)
        self.assertEqual(record.sale_id.invoice_ids, invoice)

    def test_captured_cancellation_preserves_accounting_and_stock(self):
        self.gateway()
        data = self.capture(self.payload())
        record, _ = self.accept(data)
        payment = record.payment_id
        data.update(status='cancelled', revision=3)
        self.accept(data, expected='review')
        self.assertEqual(record.payment_id, payment)
        self.assertEqual(record.sale_id.state, 'sale')
        self.assertEqual(self.free(), 9)

    def test_refund_does_not_restock_or_invent_credit_note(self):
        self.gateway()
        data = self.capture(self.payload())
        record, _ = self.accept(data)
        self.deliver(record)
        record.with_user(self.service_user)._accounting()
        original = record.sale_id.invoice_ids
        data.update(status='refunded', revision=3,
                    refunds=[{'id': 20001, 'amount': '112.50', 'created_at': data['created_at']}])
        self.accept(data, expected='review')
        self.assertEqual(record.sale_id.invoice_ids, original)
        self.assertEqual(self.free(), 9)

    def test_price_included_tax_posting_matches_gross(self):
        self.gateway()
        tax = self.env['account.tax'].create({
            'name': 'Synthetic VAT 12.5%', 'amount': 12.5, 'amount_type': 'percent',
            'type_tax_use': 'sale', 'company_id': self.company.id,
            'price_include_override': 'tax_included'})
        self.item.taxes_id = [Command.set(tax.ids)]
        data = self.capture(self.payload(tax_total='12.50'))
        data['lines'][0].update(subtotal='100', total='100', tax='12.50', subtotal_tax='12.50')
        record, _ = self.accept(data)
        self.assertEqual(record.sale_id.amount_tax, 12.5)
        self.assertEqual(record.sale_id.amount_untaxed, 100)
        self.deliver(record)
        record.with_user(self.service_user)._accounting()
        self.assertEqual(record.sale_id.invoice_ids.amount_tax, 12.5)
        self.assertEqual(record.sale_id.invoice_ids.amount_residual, 0)

    def test_tax_mismatch_rolls_back(self):
        tax = self.env['account.tax'].create({
            'name': 'Synthetic VAT', 'amount': 12.5, 'amount_type': 'percent',
            'type_tax_use': 'sale', 'company_id': self.company.id,
            'price_include_override': 'tax_included'})
        self.item.taxes_id = [Command.set(tax.ids)]
        record, _ = self.accept(expected='review')
        self.assertFalse(record.sale_id)
        self.assertEqual(self.free(), 10)

    def test_registered_customer_reuses_master_without_overwriting_it(self):
        data = self.payload()
        first, _ = self.accept(data)
        master = first.sale_id.partner_id
        old_name = master.name
        data.update(order_id=10002)
        data['billing']['first_name'] = 'Different delivery contact'
        second, _ = self.accept(data)
        self.assertEqual(second.sale_id.partner_id, master)
        self.assertEqual(master.name, old_name)
        self.assertNotEqual(first.sale_id.partner_invoice_id, second.sale_id.partner_invoice_id)

    def test_warehouse_change_moves_only_untouched_reservations(self):
        record, _ = self.accept()
        self.env['stock.quant']._update_available_quantity(self.item, self.second_warehouse.lot_stock_id, 2)
        record.target_warehouse_id = self.second_warehouse
        record.action_change_warehouse()
        self.assertEqual(record.sale_id.warehouse_id, self.second_warehouse)
        self.assertEqual(self.free(), 10)
        self.assertEqual(self.free(warehouse=self.second_warehouse), 1)

    def test_warehouse_failure_preserves_original_reservation(self):
        record, _ = self.accept()
        record.target_warehouse_id = self.second_warehouse
        with self.assertRaises(UserError), self.env.cr.savepoint():
            record.action_change_warehouse()
        self.assertEqual(record.sale_id.warehouse_id, self.warehouse)
        self.assertEqual(self.free(), 9)

    def test_native_kit_reserves_components_once(self):
        kit = self._create_product(name='Synthetic native kit', is_storable=True,
                                   type='consu', invoice_policy='delivery', standard_price=0,
                                   taxes_id=[Command.clear()], company_id=self.company.id)
        bom = self.env['mrp.bom'].create({
            'product_tmpl_id': kit.product_tmpl_id.id, 'product_id': kit.id,
            'type': 'phantom', 'product_qty': 1, 'company_id': self.company.id,
            'bom_line_ids': [Command.create({'product_id': self.item2.id, 'product_qty': 3})]})
        self.store.action_pause()
        self.mapping.product_id = kit
        self.store.action_enable()
        record, receipt = self.accept()
        self.assertTrue(receipt['reserved'])
        self.assertEqual(record.sale_id.picking_ids.move_ids.product_id, self.item2)
        self.assertEqual(self.free(self.item2), 27)
        self.assertEqual(self.free(self.item), 10)
        self.assertEqual(self.env['mrp.bom'].search([('product_tmpl_id', '=', kit.product_tmpl_id.id)]), bom)

    def test_stock_snapshot_contains_only_identity_and_availability(self):
        self.accept()
        first = self.service._stock_payload()
        second = self.service._stock_payload()
        self.assertGreater(second['sequence'], first['sequence'])
        self.assertEqual(first['products'][0]['quantity'], 9)
        self.assertEqual(set(first['products'][0]),
                         {'product_id', 'variation_id', 'odoo_product_id', 'approved', 'quantity'})

    def test_cron_methods_reject_non_worker_call(self):
        with self.assertRaises(ReviewRequired):
            self.service._cron_sync()
        with self.assertRaises(ReviewRequired):
            self.env['immortelle.woo.dispatch']._cron_dispatch()

    def test_dispatch_requires_matching_ack_and_retries(self):
        self.service._enqueue_stock()
        job = self.store.dispatch_ids
        response = Mock()
        response.json.return_value = {'sequence': job.sequence + 1}
        cron = self.env.ref('immortelle_woo_bridge.cron_website_dispatch')
        with patch('odoo.addons.immortelle_woo_bridge.models.dispatch.requests.post', return_value=response), \
                patch.object(type(self.env['ir.cron']), '_commit_progress', return_value=60):
            self.env['immortelle.woo.dispatch'].with_context(cron_id=cron.id)._cron_dispatch()
        self.assertEqual(job.state, 'pending')
        self.assertEqual(job.attempts, 1)
        self.assertFalse(self.store.last_stock_at)
        job.with_user(self.service_user).next_attempt = fields.Datetime.now() - timedelta(seconds=1)
        response.json.return_value = {'sequence': job.sequence}
        with patch('odoo.addons.immortelle_woo_bridge.models.dispatch.requests.post', return_value=response) as http, \
                patch.object(type(self.env['ir.cron']), '_commit_progress', return_value=60):
            self.env['immortelle.woo.dispatch'].with_context(cron_id=cron.id)._cron_dispatch()
        self.assertEqual(job.state, 'done')
        self.assertEqual(job.attempts, 2)
        self.assertEqual(self.store.last_ack_sequence, job.sequence)
        self.assertEqual(http.call_args.args[0], 'https://store.example.invalid/wp-json/immortelle-bridge/v1/stock')
        self.assertFalse(http.call_args.kwargs['allow_redirects'])

    def test_dispatch_supersedes_old_snapshot(self):
        self.service._enqueue_stock()
        old = self.store.dispatch_ids
        self.service._enqueue_stock()
        new = self.store.dispatch_ids - old
        response = Mock()
        response.json.return_value = {'sequence': new.sequence}
        cron = self.env.ref('immortelle_woo_bridge.cron_website_dispatch')
        with patch('odoo.addons.immortelle_woo_bridge.models.dispatch.requests.post', return_value=response) as http, \
                patch.object(type(self.env['ir.cron']), '_commit_progress', return_value=60):
            self.env['immortelle.woo.dispatch'].with_context(cron_id=cron.id)._cron_dispatch()
        self.assertEqual(old.state, 'superseded')
        self.assertEqual(new.state, 'done')
        self.assertEqual(http.call_count, 1)

    def test_mapping_unit_must_respect_odoo_rounding(self):
        self.store.action_pause()
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.mapping.units_per_woo = self.item.uom_id.rounding / 2

    def test_approved_mapping_cannot_lose_its_evidence(self):
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.mapping.evidence = False

    def test_delivery_in_progress_blocks_warehouse_change(self):
        record, _ = self.accept()
        record.sale_id.picking_ids.move_ids.picked = True
        record.target_warehouse_id = self.second_warehouse
        with self.assertRaises(UserError):
            record.action_change_warehouse()
        self.assertEqual(self.free(), 9)

    def test_mapped_shipping_and_discount_reconcile(self):
        service = self._create_product(name='Synthetic shipping', type='service',
                                       invoice_policy='order', taxes_id=[Command.clear()])
        self.store.shipping_product_id = service
        data = self.payload(total='110.00', discount_total='12.50', shipping_lines=[{
            'id': 2, 'method': 'flat_rate', 'instance_id': 1,
            'label': 'Synthetic delivery', 'total': '10.00', 'tax': '0'}])
        data['lines'][0]['total'] = '100.00'
        record, _ = self.accept(data)
        self.assertEqual(record.sale_id.amount_total, 110)
        self.assertEqual(record.sale_id.order_line.filtered(lambda line: line.product_id == service).price_unit, 10)
        self.assertEqual(self.item.list_price, 112.5)

    def test_export_needs_explicit_fiscal_position(self):
        data = self.payload()
        data['shipping']['country'] = 'US'
        record, _ = self.accept(data, expected='review')
        self.assertFalse(record.sale_id)
        fp = self.env['account.fiscal.position'].create({
            'name': 'Synthetic export policy', 'company_id': self.company.id})
        self.store.export_fiscal_position_id = fp
        data['revision'] = 2
        record, _ = self.accept(data)
        self.assertEqual(record.sale_id.fiscal_position_id, fp)

    def test_cash_on_delivery_does_not_become_gateway_cash(self):
        self.gateway()
        data = self.payload(status='on-hold')
        data['payment']['gateway'] = 'cod'
        record, _ = self.accept(data)
        self.assertFalse(record.payment_id)
        self.assertFalse(record.hold_until)

    def test_changed_capture_keeps_original_receipt(self):
        self.gateway()
        data = self.capture(self.payload())
        record, _ = self.accept(data)
        original = record.payment_id
        data['revision'] = 3
        data['payment']['transaction_id'] = 'different_capture'
        self.accept(data, expected='review')
        self.assertEqual(record.payment_id, original)

    def test_accounting_failure_does_not_erase_valid_reservation(self):
        self.store.auto_payments = True
        data = self.payload()
        record, _ = self.accept(data)
        sale = record.sale_id
        self.accept(self.capture(data), expected='review')
        self.assertEqual(record.sale_id, sale)
        self.assertEqual(self.free(), 9)
        self.assertFalse(record.payment_id)

    def test_reconciliation_cron_uses_service_rights_and_queues_stock(self):
        record, _ = self.accept()
        record.hold_until = fields.Datetime.now() - timedelta(minutes=1)
        cron = self.env.ref('immortelle_woo_bridge.cron_website_sync')
        with patch.object(type(self.env['ir.cron']), '_commit_progress', return_value=60), \
                patch.object(type(self.env['immortelle.woo.dispatch']), '_cron_dispatch'):
            self.env['immortelle.woo.store'].with_context(cron_id=cron.id)._cron_sync()
        self.assertEqual(record.state, 'cancelled')
        self.assertEqual(len(self.store.dispatch_ids), 1)
        self.assertEqual(json.loads(self.store.dispatch_ids.body)['products'][0]['quantity'], 10)

    def test_capture_reference_cannot_pay_two_orders(self):
        self.gateway()
        first, _ = self.accept(self.capture(self.payload()))
        second, _ = self.accept(self.capture(self.payload(order_id=10002)), expected='review')
        self.assertTrue(first.payment_id)
        self.assertFalse(second.payment_id)
        self.assertEqual(self.env['account.payment'].search_count([
            ('memo', 'ilike', 'synthetic_capture_1')]), 1)

    def test_service_cannot_approve_or_remap_catalog(self):
        with self.assertRaises(AccessError):
            self.mapping.with_user(self.service_user).write({'approved': False})

    def test_ambiguous_email_requires_review_without_new_customer(self):
        self.env['res.partner'].create([
            {'name': 'Synthetic duplicate one', 'email': 'synthetic@example.invalid', 'type': 'contact'},
            {'name': 'Synthetic duplicate two', 'email': 'synthetic@example.invalid', 'type': 'contact'},
        ])
        before = self.env['res.partner'].search_count([('email', '=', 'synthetic@example.invalid')])
        record, _ = self.accept(expected='review')
        self.assertFalse(record.sale_id)
        self.assertEqual(self.env['res.partner'].search_count([('email', '=', 'synthetic@example.invalid')]), before)

    def test_cancelled_short_delivery_never_invoices_unshipped_units(self):
        self.gateway()
        self.item.invoice_policy = 'order'
        data = self.capture(self.payload(total='225.00'))
        data['lines'][0].update(quantity='2', subtotal='225.00', total='225.00')
        record, _ = self.accept(data)
        picking = record.sale_id.picking_ids
        picking.move_ids.write({'quantity': 1, 'picked': True})
        picking.with_context(skip_backorder=True, picking_ids_not_to_backorder=picking.ids).button_validate()
        self.assertEqual(picking.state, 'done')
        self.assertEqual(record.sale_id.order_line.qty_delivered, 1)
        with self.assertRaises(ReviewRequired), self.env.cr.savepoint():
            record.with_user(self.service_user)._accounting()
        self.assertFalse(record.sale_id.invoice_ids)

    def test_finished_goods_sale_preserves_detailed_odoo_recipe(self):
        bom = self.env['mrp.bom'].create({
            'product_tmpl_id': self.item.product_tmpl_id.id, 'product_id': self.item.id,
            'type': 'normal', 'product_qty': 1, 'company_id': self.company.id,
            'bom_line_ids': [Command.create({'product_id': self.item2.id, 'product_qty': 3})]})
        recipe = [(line.product_id.id, line.product_qty) for line in bom.bom_line_ids]
        record, _ = self.accept()
        self.assertEqual(record.sale_id.picking_ids.move_ids.product_id, self.item)
        self.assertEqual(self.free(self.item), 9)
        self.assertEqual(self.free(self.item2), 30)
        self.assertEqual([(line.product_id.id, line.product_qty) for line in bom.bom_line_ids], recipe)
        self.assertEqual(self.env['mrp.bom'].search([('product_tmpl_id', '=', self.item.product_tmpl_id.id)]), bom)
        self.assertFalse(self.env['mrp.production'].search([('product_id', '=', self.item.id)]))

    def test_odoo_production_updates_finished_stock_and_keeps_components_in_odoo(self):
        bom = self.env['mrp.bom'].create({
            'product_tmpl_id': self.item.product_tmpl_id.id, 'product_id': self.item.id,
            'type': 'normal', 'product_qty': 1, 'company_id': self.company.id,
            'bom_line_ids': [Command.create({'product_id': self.item2.id, 'product_qty': 3})]})
        production = self.env['mrp.production'].create({
            'product_id': self.item.id, 'product_qty': 2, 'product_uom_id': self.item.uom_id.id,
            'bom_id': bom.id, 'company_id': self.company.id,
            'picking_type_id': self.warehouse.manu_type_id.id,
            'location_src_id': self.warehouse.lot_stock_id.id,
            'location_dest_id': self.warehouse.lot_stock_id.id,
        })
        production.action_confirm()
        production._set_quantities()
        production.button_mark_done()
        self.assertEqual(production.state, 'done')
        self.assertEqual(self.free(self.item), 12)
        self.assertEqual(self.free(self.item2), 24)
        self.assertEqual(production.move_raw_ids.product_id, self.item2)
        self.assertEqual(production.move_raw_ids.location_id, self.warehouse.lot_stock_id)
        payload = self.service._stock_payload()
        self.assertEqual(payload['products'][0]['quantity'], 12)
        self.assertNotIn('bom', json.dumps(payload))
        self.assertEqual(len(payload['products']), 1)

    def test_ttd_capture_and_invoice_use_odoo_exchange_rate(self):
        # Deliberately synthetic rate, never a proposed production exchange rate.
        ttd = self.env.ref('base.TTD')
        ttd.active = True
        self.env['res.currency.rate'].create({
            'currency_id': ttd.id, 'company_id': self.company.id,
            'name': fields.Date.today(), 'rate': 6.8})
        pricelist = self.env['product.pricelist'].create({
            'name': 'Synthetic TTD', 'currency_id': ttd.id, 'company_id': self.company.id})
        self.store.pricelist_ids = [Command.link(pricelist.id)]
        self.env['immortelle.woo.gateway'].create({
            'store_id': self.store.id, 'code': 'stripe', 'currency_id': ttd.id,
            'journal_id': self.bank.id, 'method_line_id': self.method.id, 'approved': True})
        self.store.write({'auto_payments': True, 'auto_invoices': True})
        data = self.capture(self.payload(currency='TTD', total='680.00'))
        data['lines'][0].update(subtotal='680.00', total='680.00')
        record, _ = self.accept(data)
        self.assertEqual(record.payment_id.amount, 680)
        self.assertEqual(record.payment_id.currency_id, ttd)
        self.assertAlmostEqual(sum(record.payment_id.move_id.line_ids.mapped('debit')), 100)
        self.deliver(record)
        record.with_user(self.service_user)._accounting()
        invoice = record.sale_id.invoice_ids
        self.assertEqual(invoice.amount_total, 680)
        self.assertEqual(invoice.amount_residual, 0)
        self.assertEqual(invoice.currency_id, ttd)

    def validation_store(self):
        os.environ['IMMORTELLE_WOO_VALIDATION_SECRET'] = 'synthetic-validation-only-' + 'v' * 48
        store = self.env['immortelle.woo.store'].create({
            'name': 'Synthetic staging validation', 'key': 'validation_native',
            'website_url': 'https://store.example.invalid',
            'secret_env': 'IMMORTELLE_WOO_VALIDATION_SECRET',
            'validation_mode': True, 'acceptance_complete': False,
            'company_id': self.company.id, 'user_id': self.service_user.id,
            'warehouse_id': self.warehouse.id, 'pricelist_ids': [Command.set(self.pricelist.ids)],
            'tax_policy': 'explicit', 'cutover_at': fields.Datetime.now() - timedelta(hours=1),
        })
        self.mapping.copy({'store_id': store.id})
        os.environ['IMMORTELLE_WOO_VALIDATION_SCOPE'] = json.dumps({
            'key': store.key, 'company_id': store.company_id.id,
            'website_url': store.website_url, 'secret_env': store.secret_env})
        return store

    def test_validation_reserves_only_synthetic_company_without_acceptance(self):
        store = self.validation_store()
        global_contact = self.env['res.partner'].create({
            'name': 'Synthetic globally shared contact', 'email': 'synthetic@example.invalid',
            'company_id': False})
        store.action_enable()
        service = store.with_user(self.service_user).with_company(self.company).with_context(
            allowed_company_ids=[self.company.id], **QUIET)
        receipt = service._accept(self.payload(customer_id=0))
        self.assertTrue(receipt['reserved'], receipt.get('message'))
        record = self.env['immortelle.woo.order'].search([('store_id', '=', store.id)])
        self.assertEqual(record.sale_id.company_id, self.company)
        self.assertEqual(record.sale_id.partner_id.company_id, self.company)
        self.assertNotEqual(record.sale_id.partner_id, global_contact)
        self.assertFalse(store.acceptance_complete)
        self.assertFalse(record.payment_id)
        self.assertFalse(record.sale_id.invoice_ids)
        self.assertEqual(self.free(), 9)

    def test_validation_requires_exact_server_pinned_scope(self):
        store = self.validation_store()
        os.environ.pop('IMMORTELLE_WOO_VALIDATION_SCOPE')
        with self.assertRaises(UserError):
            store.action_enable()
        self.assertFalse(store.enabled)
        os.environ['IMMORTELLE_WOO_VALIDATION_SCOPE'] = json.dumps({
            'key': store.key, 'company_id': self.company.id,
            'website_url': 'https://wrong.example.invalid', 'secret_env': store.secret_env})
        with self.assertRaises(UserError):
            store.action_enable()
        self.assertFalse(store.commissioned)

    def test_validation_rejects_customer_and_payment_data_before_import(self):
        store = self.validation_store()
        store.action_enable()
        variants = [self.payload(), self.capture(self.payload(customer_id=0)),
                    self.payload(customer_id=0, billing={'country': 'TT', 'email': 'real@example.com'})]
        for payload in variants:
            with self.subTest(payload=payload['payment']['captured']), self.assertRaises(ReviewRequired):
                store._accept(payload)
        self.assertFalse(self.env['immortelle.woo.order'].search([('store_id', '=', store.id)]))
        self.assertEqual(self.free(), 10)

    def test_validation_rejects_shared_products_and_components(self):
        store = self.validation_store()
        self.item.company_id = False
        with self.assertRaises(UserError):
            store.action_enable()
        self.item.company_id = self.company
        self.item2.company_id = False
        self.env['mrp.bom'].create({
            'product_tmpl_id': self.item.product_tmpl_id.id, 'product_id': self.item.id,
            'type': 'phantom', 'product_qty': 1, 'company_id': self.company.id,
            'bom_line_ids': [Command.create({'product_id': self.item2.id, 'product_qty': 1})]})
        with self.assertRaises(UserError):
            store.action_enable()
        self.assertFalse(store.enabled)

    def test_validation_blocks_accounting_and_false_acceptance(self):
        store = self.validation_store()
        store.action_enable()
        for field in ('auto_payments', 'auto_invoices', 'acceptance_complete'):
            with self.subTest(field=field), self.assertRaises(UserError), self.env.cr.savepoint():
                store.write({field: True})
            self.assertFalse(store[field])

    def test_validation_cannot_be_promoted_to_production(self):
        store = self.validation_store()
        store.action_enable()
        store.action_pause()
        with self.assertRaises(UserError):
            store.write({'validation_mode': False})
        with self.assertRaises(UserError):
            store.write({'key': 'production'})
        self.assertTrue(store.validation_mode)

    def test_validation_rechecks_company_access_before_orders_and_stock(self):
        store = self.validation_store()
        store.action_enable()
        main_company = self.env.ref('base.main_company')
        self.assertNotEqual(main_company, self.company)
        self.service_user.company_ids = [Command.link(main_company.id)]
        with self.assertRaises(UserError):
            store._accept(self.payload(customer_id=0))
        with self.assertRaises(UserError):
            store._stock_payload()
        self.assertEqual(self.free(), 10)

    def test_validation_cannot_share_production_secret(self):
        store = self.validation_store()
        os.environ['IMMORTELLE_WOO_VALIDATION_SECRET'] = os.environ['IMMORTELLE_WOO_SHARED_SECRET']
        with self.assertRaises(UserError):
            store.action_enable()
        self.assertFalse(store.enabled)

    def test_validation_key_cannot_enable_production_without_acceptance(self):
        store = self.validation_store()
        store.write({'validation_mode': False, 'acceptance_complete': True})
        with self.assertRaises(UserError):
            store.action_enable()
        self.assertFalse(store.enabled)

    def test_validation_never_uses_main_company(self):
        main_company = self.env.ref('base.main_company')
        warehouse = self.env['stock.warehouse'].sudo().search([('company_id', '=', main_company.id)], limit=1)
        self.service_user.company_ids = [Command.link(main_company.id)]
        store = self.env['immortelle.woo.store'].sudo().create({
            'name': 'Forbidden main-company validation', 'key': 'validation_main',
            'website_url': 'https://store.example.invalid', 'validation_mode': True,
            'company_id': main_company.id, 'warehouse_id': warehouse.id, 'user_id': self.service_user.id,
            'secret_env': 'IMMORTELLE_WOO_VALIDATION_SECRET'})
        os.environ['IMMORTELLE_WOO_VALIDATION_SCOPE'] = json.dumps({
            'key': store.key, 'company_id': main_company.id,
            'website_url': store.website_url, 'secret_env': store.secret_env})
        with self.assertRaisesRegex(UserError, 'main business company'):
            store.action_enable()
        self.assertFalse(store.enabled)


    def test_revoked_validation_scope_stops_queued_http(self):
        store = self.validation_store()
        store.action_enable()
        service = store.with_user(self.service_user).with_company(self.company).with_context(
            allowed_company_ids=[self.company.id], **QUIET)
        service._enqueue_stock()
        job = store.dispatch_ids
        os.environ.pop('IMMORTELLE_WOO_VALIDATION_SCOPE')
        cron = self.env.ref('immortelle_woo_bridge.cron_website_dispatch')
        with patch('odoo.addons.immortelle_woo_bridge.models.dispatch.requests.post') as http, \
                patch.object(type(self.env['ir.cron']), '_commit_progress', return_value=60):
            self.env['immortelle.woo.dispatch'].with_context(cron_id=cron.id)._cron_dispatch()
        http.assert_not_called()
        self.assertEqual(job.state, 'pending')
        self.assertEqual(job.attempts, 1)
        self.assertEqual(job.last_error, 'UserError')

    def module_validation(self):
        store = self.validation_store().sudo()
        os.environ.pop('IMMORTELLE_WOO_VALIDATION_SCOPE', None)
        os.environ.pop('IMMORTELLE_WOO_VALIDATION_SECRET', None)
        self.env['ir.config_parameter'].sudo().set_param('web.base.url', 'https://odoo.example.invalid')
        return store

    def test_module_setup_reserves_without_host_secret_or_scope(self):
        store = self.module_validation()
        secret = 'synthetic-module-only-' + 's' * 48
        store._configure_in_module(secret)
        self.assertFalse(store.enabled)
        self.assertFalse(store.acceptance_complete)
        self.assertEqual(store._secret(), secret)
        store.action_enable()
        receipt = store.with_user(self.service_user).with_company(self.company).with_context(
            allowed_company_ids=[self.company.id], **QUIET)._accept(self.payload(customer_id=0))
        self.assertTrue(receipt['reserved'], receipt.get('message'))
        self.assertEqual(self.free(), 9)
        record = self.env['immortelle.woo.order'].search([('store_id', '=', store.id)])
        self.assertFalse(record.payment_id)
        self.assertFalse(record.sale_id.invoice_ids)

    def test_module_setup_service_cannot_read_or_configure_credentials(self):
        store = self.module_validation()
        store._configure_in_module('synthetic-private-' + 's' * 48)
        service = store.with_user(self.service_user)
        with self.assertRaises(AccessError):
            service.action_connection_setup()
        with self.assertRaises(AccessError):
            service._configure_in_module('unauthorized-' + 'x' * 48)
        with self.assertRaises(AccessError):
            self.env['immortelle.woo.credential'].with_user(self.service_user).search([])
        with self.assertRaises(AccessError):
            self.env['immortelle.woo.setup'].with_user(self.service_user).create({
                'store_id': store.id, 'shared_secret': 'unauthorized-' + 'x' * 48})

    def test_module_setup_wizard_returns_no_secret_and_clears_input(self):
        store = self.module_validation()
        secret = 'synthetic-wizard-only-' + 'w' * 48
        action = store.action_connection_setup()
        self.assertNotIn('shared_secret', str(action))
        wizard = self.env['immortelle.woo.setup'].sudo().create({'store_id': store.id, 'shared_secret': secret})
        self.assertEqual(wizard.action_apply()['type'], 'ir.actions.act_window_close')
        self.assertFalse(wizard.exists())
        self.assertEqual(store._secret(), secret)
        self.assertFalse(store.enabled)

    def test_module_setup_requires_pause_for_rotation(self):
        store = self.module_validation()
        secret = 'synthetic-rotation-' + 'r' * 48
        store._configure_in_module(secret)
        store.action_enable()
        with self.assertRaises(UserError):
            store._configure_in_module('replacement-' + 'n' * 48)
        self.assertEqual(store._secret(), secret)
        store.action_pause()
        store._configure_in_module('replacement-' + 'n' * 48)
        self.assertNotEqual(store._secret(), secret)
        self.assertFalse(store.enabled)

    def test_module_setup_rejects_short_and_reused_secrets(self):
        store = self.module_validation()
        for secret in ('short', ' ' * 40, 'x' * 513, os.environ['IMMORTELLE_WOO_SHARED_SECRET']):
            with self.subTest(length=len(secret)), self.assertRaises(UserError):
                store._configure_in_module(secret)
        self.assertFalse(store._module_credential())

    def test_module_setup_rejects_insecure_odoo_origin(self):
        store = self.module_validation()
        params = self.env['ir.config_parameter'].sudo()
        for origin in ('http://odoo.example.invalid', 'https://user:password@odoo.example.invalid', 'https://odoo.example.invalid/path'):
            params.set_param('web.base.url', origin)
            with self.subTest(origin=origin), self.assertRaises(UserError):
                store._configure_in_module('synthetic-origin-' + 's' * 48)
        self.assertFalse(store._module_credential())

    def test_module_setup_uses_project_staging_allowlist_without_env(self):
        store = self.module_validation()
        os.environ.pop('IMMORTELLE_WOO_ALLOWED_HOSTS', None)
        store.website_url = 'https://staging4.immortellett.com'
        store._configure_in_module('synthetic-allowlist-' + 's' * 48)
        store.action_enable()
        self.assertTrue(store.enabled)
        store.action_pause()
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            store.website_url = 'https://arbitrary.example.invalid'

    def test_module_setup_pins_database_uuid(self):
        store = self.module_validation()
        store._configure_in_module('synthetic-clone-' + 's' * 48)
        self.env['ir.config_parameter'].sudo().set_param('database.uuid', 'a-different-database')
        self.assertFalse(store._secret())
        with self.assertRaises(UserError):
            store.action_enable()

    def test_module_setup_pins_database_origin_and_inbound_host(self):
        store = self.module_validation()
        store._configure_in_module('synthetic-host-' + 's' * 48)
        self.assertTrue(store._request_origin_allowed('https://odoo.example.invalid/'))
        self.assertFalse(store._request_origin_allowed('https://cloned.example.invalid/'))
        self.env['ir.config_parameter'].sudo().set_param('web.base.url', 'https://cloned.example.invalid')
        self.assertFalse(store._secret())
        with self.assertRaises(UserError):
            store.action_enable()

    def test_module_setup_scope_change_requires_explicit_review(self):
        store = self.module_validation()
        store._configure_in_module('synthetic-warehouse-' + 's' * 48)
        store.warehouse_id = self.second_warehouse
        self.assertFalse(store._secret())
        with self.assertRaises(UserError):
            store.action_enable()

    def test_module_setup_failed_isolation_does_not_save_credentials(self):
        store = self.module_validation()
        self.item.company_id = False
        with self.assertRaises(UserError):
            store._configure_in_module('synthetic-invalid-scope-' + 's' * 48)
        self.assertFalse(store._module_credential())
        self.assertFalse(store.enabled)

    def test_module_secret_revocation_stops_queued_http(self):
        store = self.module_validation()
        store._configure_in_module('synthetic-revocation-' + 's' * 48)
        store.action_enable()
        service = store.with_user(self.service_user).with_company(self.company).with_context(
            allowed_company_ids=[self.company.id], **QUIET)
        service._enqueue_stock()
        job = store.dispatch_ids
        store._module_credential().sudo().write({'shared_secret': False})
        cron = self.env.ref('immortelle_woo_bridge.cron_website_dispatch')
        with patch('odoo.addons.immortelle_woo_bridge.models.dispatch.requests.post') as http, \
                patch.object(type(self.env['ir.cron']), '_commit_progress', return_value=60):
            self.env['immortelle.woo.dispatch'].with_context(cron_id=cron.id)._cron_dispatch()
        http.assert_not_called()
        self.assertEqual(job.state, 'pending')
        self.assertEqual(job.last_error, 'UserError')

    def administrator_validation(self):
        store = self.module_validation()
        store._configure_in_module('synthetic-admin-transition-' + 'a' * 48)
        administrator = self.env.ref('base.user_admin').sudo()
        administrator.write({'company_ids': [Command.link(self.company.id)]})
        return store.with_user(administrator).sudo(False)

    def test_administrator_reassignment_preserves_history_without_new_user(self):
        store = self.administrator_validation()
        store.action_enable()
        payload = self.payload(customer_id=0)
        old_executor = store._execution_store()
        old_executor._accept(payload)
        old_executor._accept(dict(payload, revision=2, status='cancelled'))
        old_executor._enqueue_stock()
        store.action_pause()
        orders = self.env['immortelle.woo.order'].search([('store_id', '=', store.id)])
        identity = (store.key, store.company_id.id, store.warehouse_id.id, store.website_url,
                    store.cutover_at, store.stock_sequence, store.commissioned)
        secret = store._secret()
        users_before = self.env['res.users'].sudo().with_context(active_test=False).search([]).ids
        self.service_user.active = False
        action = store.action_use_current_administrator()
        self.assertNotIn(secret, str(action))
        self.assertEqual(store.user_id, self.env.ref('base.user_admin'))
        self.assertEqual(store.previous_executor_id, self.service_user)
        self.assertEqual(store.executor_changed_by, store.user_id)
        self.assertTrue(store.executor_changed_at)
        self.assertEqual(store._secret(), secret)
        self.assertEqual((store.key, store.company_id.id, store.warehouse_id.id, store.website_url,
                          store.cutover_at, store.stock_sequence, store.commissioned), identity)
        self.assertEqual(self.env['res.users'].sudo().with_context(active_test=False).search([]).ids, users_before)
        self.assertFalse(self.service_user.active)
        self.assertFalse(store.enabled)
        self.assertEqual(orders.sale_id.state, 'cancel')
        store.action_enable()
        executor = store._execution_store()
        new_payload = self.payload(customer_id=0, order_id=10002)
        self.assertTrue(executor._accept(new_payload)['reserved'])
        self.assertEqual(executor._accept(new_payload)['result'], 'duplicate')
        self.assertEqual(self.free(), 9)
        executor._enqueue_stock()
        self.assertEqual(len(store.dispatch_ids), 2)
        executor._accept(dict(new_payload, revision=2, status='cancelled'))
        self.assertEqual(self.free(), 10)
        records = self.env['immortelle.woo.order'].search([('store_id', '=', store.id)])
        self.assertEqual(len(records), 2)
        self.assertFalse(records.payment_id)
        self.assertFalse(records.sale_id.invoice_ids)

    def test_administrator_execution_drops_sudo_and_other_companies(self):
        store = self.administrator_validation()
        store.action_use_current_administrator()
        main = self.env.ref('base.main_company')
        self.assertIn(main, store.user_id.company_ids)
        executor = store.sudo().with_context(allowed_company_ids=[main.id, self.company.id])._execution_store()
        self.assertFalse(executor.env.su)
        self.assertEqual(executor.env.uid, store.user_id.id)
        self.assertEqual(executor.env.company, self.company)
        self.assertEqual(executor.env.companies, self.company)
        business_warehouse = self.env['stock.warehouse'].sudo().search([('company_id', '=', main.id)], limit=1)
        self.assertTrue(business_warehouse)
        self.assertFalse(executor.env['stock.warehouse'].search([('id', '=', business_warehouse.id)]))
        with self.assertRaises(AccessError):
            business_warehouse.with_env(executor.env).write({'name': 'Forbidden change'})

    def test_administrator_reassignment_requires_pause_and_administrator(self):
        store = self.administrator_validation()
        with self.assertRaises(AccessError):
            store.with_user(self.service_user).action_use_current_administrator()
        store.action_enable()
        with self.assertRaisesRegex(UserError, 'Pause'):
            store.action_use_current_administrator()
        self.assertEqual(store.user_id, self.service_user)

    def test_administrator_reassignment_cannot_repair_scope_or_clone(self):
        store = self.administrator_validation()
        credential = store._module_credential()
        original = copy.deepcopy(credential.scope)
        store.warehouse_id = self.second_warehouse
        with self.assertRaisesRegex(UserError, 'no longer matches'):
            store.action_use_current_administrator()
        self.assertEqual(credential.scope, original)
        store.warehouse_id = self.warehouse
        params = self.env['ir.config_parameter'].sudo()
        params.set_param('database.uuid', 'synthetic-clone-reassignment-must-fail')
        with self.assertRaisesRegex(UserError, 'no longer matches'):
            store.action_use_current_administrator()
        self.assertEqual(store.user_id, self.service_user)
        self.assertFalse(store.executor_changed_at)

    def test_administrator_reassignment_rolls_back_invalid_validation(self):
        store = self.administrator_validation()
        original = copy.deepcopy(store._module_credential().scope)
        self.item.company_id = False
        with self.assertRaisesRegex(UserError, 'company-specific'):
            store.action_use_current_administrator()
        self.assertEqual(store.user_id, self.service_user)
        self.assertEqual(store._module_credential().scope, original)
        self.assertFalse(store.executor_changed_at)
        self.assertFalse(store.enabled)

    def test_administrator_requires_explicit_module_scope_and_rejects_superuser(self):
        store = self.validation_store().sudo()
        administrator = self.env.ref('base.user_admin').sudo()
        administrator.company_ids = [Command.link(self.company.id)]
        store.user_id = administrator
        with self.assertRaisesRegex(UserError, 'secure module setup'):
            store.action_enable()
        with self.assertRaises(UserError):
            store.with_user(administrator).action_use_current_administrator()
        root = self.env.ref('base.user_root').sudo()
        root.company_ids = [Command.link(self.company.id)]
        store.user_id = root
        with self.assertRaisesRegex(UserError, 'system superuser'):
            store._execution_store()

    def test_administrator_validation_still_blocks_real_customers_and_accounting(self):
        store = self.administrator_validation()
        store.action_use_current_administrator()
        store.action_enable()
        executor = store._execution_store()
        for payload in (self.payload(), self.capture(self.payload(customer_id=0)),
                        self.payload(customer_id=0, billing={'country': 'TT', 'email': 'real@example.com'})):
            with self.subTest(captured=payload['payment']['captured']), self.assertRaises(ReviewRequired):
                executor._accept(payload)
        self.assertFalse(self.env['immortelle.woo.order'].search([('store_id', '=', store.id)]))
        for field in ('auto_invoices', 'auto_payments', 'acceptance_complete'):
            with self.subTest(field=field), self.assertRaises(UserError):
                store.write({field: True})
            self.assertFalse(store[field])
        self.assertEqual(self.free(), 10)

    def test_administrator_validation_rechecks_products_and_bom_components(self):
        store = self.administrator_validation()
        store.action_use_current_administrator()
        store.action_enable()
        executor = store._execution_store()
        self.item.company_id = False
        with self.assertRaisesRegex(UserError, 'company-specific'):
            executor._accept(self.payload(customer_id=0))
        with self.assertRaises(UserError):
            executor._stock_payload()
        self.item.company_id = self.company
        self.item2.company_id = False
        self.env['mrp.bom'].create({
            'product_tmpl_id': self.item.product_tmpl_id.id, 'product_id': self.item.id,
            'type': 'phantom', 'product_qty': 1, 'company_id': self.company.id,
            'bom_line_ids': [Command.create({'product_id': self.item2.id, 'product_qty': 1})]})
        with self.assertRaisesRegex(UserError, 'company-specific'):
            executor._accept(self.payload(customer_id=0))
        # A phantom BOM changes computed availability to component capacity.
        # Inspect physical quants to prove the rejected import moved/reserved nothing.
        quants = self.env['stock.quant'].search([
            ('location_id', '=', self.warehouse.lot_stock_id.id),
            ('product_id', 'in', (self.item | self.item2).ids)])
        self.assertEqual(sum(quants.filtered(lambda q: q.product_id == self.item).mapped('quantity')), 10)
        self.assertEqual(sum(quants.filtered(lambda q: q.product_id == self.item2).mapped('quantity')), 30)
        self.assertEqual(sum(quants.mapped('reserved_quantity')), 0)
        self.assertFalse(self.env['immortelle.woo.order'].search([('store_id', '=', store.id)]))

    def test_inactive_execution_user_blocks_import_expiry_and_queued_http(self):
        record, _ = self.accept()
        record.hold_until = fields.Datetime.now() - timedelta(hours=1)
        self.service._enqueue_stock()
        job = self.store.dispatch_ids
        self.service_user.active = False
        with self.assertRaises(UserError):
            self.service._accept(self.payload(order_id=10002))
        with self.assertRaises(UserError):
            self.service._stock_payload()
        cron = self.env.ref('immortelle_woo_bridge.cron_website_sync')
        with patch('odoo.addons.immortelle_woo_bridge.models.dispatch.requests.post') as http, \
                patch.object(type(self.env['ir.cron']), '_commit_progress', return_value=60):
            self.env['immortelle.woo.store'].with_context(cron_id=cron.id)._cron_sync()
        http.assert_not_called()
        self.assertEqual(record.sale_id.state, 'sale')
        self.assertEqual(job.state, 'pending')
        self.assertEqual(job.last_error, 'UserError')
        self.assertEqual(self.free(), 9)

    def test_administrator_production_configuration_uses_existing_account(self):
        store = self.store.sudo()
        store.action_pause()
        self.env['ir.config_parameter'].sudo().set_param('web.base.url', 'https://odoo.example.invalid')
        store._configure_in_module('synthetic-production-admin-' + 'p' * 48)
        administrator = self.env.ref('base.user_admin').sudo()
        administrator.company_ids = [Command.link(self.company.id)]
        store = store.with_user(administrator).sudo(False)
        store.action_use_current_administrator()
        store.action_enable()
        executor = store._execution_store()
        before = (self.item.name, self.item.default_code, self.item.standard_price)
        self.assertTrue(executor._accept(self.payload())['reserved'])
        executor._enqueue_stock()
        self.assertEqual(json.loads(store.dispatch_ids.body)['products'][0]['quantity'], 9)
        self.assertEqual((self.item.name, self.item.default_code, self.item.standard_price), before)
