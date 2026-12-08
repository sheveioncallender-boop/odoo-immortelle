import hashlib
import json
import math
import os
import re
from datetime import timedelta
from urllib.parse import urlparse

from odoo import SUPERUSER_ID, api, fields, models, _
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Command
from odoo.tools.float_utils import float_compare, float_round

from ..core import (ReviewRequired, canonical, commercial_fingerprint, money,
                    revision_action, utc, validate_order)


QUIET = dict(mail_create_nosubscribe=True, mail_create_nolog=True, tracking_disable=True,
             mail_notrack=True)


def fully_reserved(pickings):
    """Check quantities as well as status; a status alone is not a stock promise."""
    if not pickings:
        return False
    for picking in pickings:
        if picking.state == 'done':
            continue
        if picking.state != 'assigned':
            return False
        for move in picking.move_ids.filtered(lambda m: m.product_id.is_storable and m.state not in ('done', 'cancel')):
            if float_compare(move.quantity, move.product_uom_qty,
                             precision_rounding=move.product_uom.rounding) < 0:
                return False
    return True


class BridgeStore(models.Model):
    _name = 'immortelle.woo.store'
    _description = 'WooCommerce connection'
    _check_company_auto = True

    name = fields.Char(required=True, default='Immortelle website')
    key = fields.Char(required=True, default='immortelle', copy=False, index=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda s: s.env.company)
    active = fields.Boolean(default=True)
    enabled = fields.Boolean(default=False)
    commissioned = fields.Boolean(default=False, readonly=True, copy=False)
    cutover_at = fields.Datetime(help='UTC. New orders only. Never backdate after activation.')
    website_url = fields.Char(required=True, default='https://immortellett.com')
    secret_env = fields.Char(required=True, default='IMMORTELLE_WOO_SHARED_SECRET', groups='base.group_system')
    user_id = fields.Many2one('res.users', string='Execution user', required=True,
                             help='Existing internal user. Administrator is supported through secure module setup; no additional user is required.')
    warehouse_id = fields.Many2one('stock.warehouse', required=True, check_company=True)
    team_id = fields.Many2one('crm.team', check_company=True, string='Online sales team')
    pricelist_ids = fields.Many2many('product.pricelist', string='Approved currency pricelists', check_company=True)
    shipping_product_id = fields.Many2one('product.product', check_company=True)
    fee_product_id = fields.Many2one('product.product', check_company=True)
    tax_policy = fields.Selection([('review', 'Not yet verified'),
                                  ('odoo_inclusive', 'Odoo taxes included in checkout amounts'),
                                  ('explicit', 'Checkout and Odoo tax amounts must agree')], default='review', required=True)
    export_fiscal_position_id = fields.Many2one('account.fiscal.position', check_company=True)
    auto_payments = fields.Boolean(default=False)
    auto_invoices = fields.Boolean(default=False, help='Only after all physical deliveries finish; no customer email is sent.')
    hold_minutes = fields.Integer(default=60)
    buffer_units = fields.Integer(default=0)
    mapping_ids = fields.One2many('immortelle.woo.mapping', 'store_id')
    gateway_ids = fields.One2many('immortelle.woo.gateway', 'store_id')
    stock_sequence = fields.Integer(default=0, readonly=True)
    stock_dirty = fields.Boolean(default=True, readonly=True)
    last_stock_at = fields.Datetime(readonly=True)
    stock_error = fields.Text(readonly=True)
    acceptance_complete = fields.Boolean(default=False, help='Set only after the documented staging test matrix passes.')
    _key_unique = models.Constraint('UNIQUE(key)', 'Connection key must be unique.')

    @api.constrains('key', 'website_url', 'hold_minutes', 'buffer_units', 'user_id')
    def _check_configuration(self):
        for store in self:
            if not re.fullmatch(r'[a-z0-9_-]{1,40}', store.key or ''):
                raise ValidationError('Invalid connection key')
            parsed = urlparse(store.website_url)
            allowed_hosts = os.environ.get('IMMORTELLE_WOO_ALLOWED_HOSTS', 'immortellett.com,staging4.immortellett.com').split(',')
            if parsed.scheme != 'https' or parsed.hostname not in allowed_hosts or parsed.port not in (None, 443) or parsed.username or parsed.path not in ('', '/') or parsed.query or parsed.fragment:
                raise ValidationError('Website must be an HTTPS host explicitly allowed in the server environment')
            if store.hold_minutes < 1 or store.buffer_units < 0:
                raise ValidationError('Invalid stock buffer or hold duration')
            if store.user_id and (store.user_id.share or store.company_id not in store.user_id.company_ids):
                raise ValidationError('Integration user must be internal and have access to this company')

    def _secret(self):
        self.ensure_one()
        return os.environ.get(self.sudo().secret_env or '', '')

    def _lock(self):
        # Serialize this store's imports, availability snapshots and cutover changes.
        # Native stock reservations also lock their own quants across POS / other stores.
        self.env.cr.execute('SELECT id FROM immortelle_woo_store WHERE id=%s FOR UPDATE', [self.id])
        self.invalidate_recordset()

    def _check_execution_user(self):
        self.ensure_one()
        user = self.user_id
        if not user.active or user.share or user.id == SUPERUSER_ID or self.company_id not in user.company_ids:
            raise UserError('Choose an active internal execution user with access to this company. The system superuser is not permitted.')
        if user.has_group('base.group_system') and not self._module_credential():
            raise UserError('Administrator execution requires secure module setup pinned to the exact connection scope.')

    def _execution_store(self):
        self.ensure_one()
        self._check_execution_user()
        # Do not inherit a browser/cron superuser flag or its selected companies.
        # The external API still exposes only the fixed signed order operation.
        return self.with_user(self.user_id).sudo(False).with_context(
            allowed_company_ids=[self.company_id.id], **QUIET).with_company(self.company_id)

    def _readiness(self):
        self.ensure_one()
        self._check_validation_scope()
        if len(self._secret()) < 32:
            raise UserError('Set the shared secret in the server environment first.')
        if (not self.acceptance_complete and not self.validation_mode) or self.tax_policy == 'review' or not self.cutover_at:
            raise UserError('Staging acceptance, tax policy and cutover time are required.')
        if not self.mapping_ids.filtered('approved') or not self.pricelist_ids:
            raise UserError('Approve product mappings and currency pricelists first.')
        if self.warehouse_id.out_type_id.reservation_method != 'at_confirm':
            raise UserError('Delivery reservations must be At Confirmation.')
        if self.warehouse_id.delivery_steps != 'ship_only':
            raise UserError('This release requires the verified one-step delivery warehouse.')
        service = self._execution_store()
        for model, operation in [('res.partner', 'create'), ('sale.order', 'create'),
                                 ('sale.order.line', 'create'), ('stock.picking', 'write'),
                                 ('immortelle.woo.dispatch', 'create')]:
            service.env[model].check_access(operation)
        if self.auto_payments:
            service.env['account.payment'].check_access('create')
        if self.auto_invoices:
            service.env['account.move'].check_access('create')

    def action_enable(self):
        self._readiness()
        self.write({'enabled': True, 'stock_dirty': True})

    def action_pause(self):
        self.write({'enabled': False})

    @api.model_create_multi
    def create(self, vals_list):
        if any(vals.get('enabled') or vals.get('commissioned') for vals in vals_list):
            raise UserError('Create the connection inactive, then enable it after staging acceptance.')
        return super().create(vals_list)

    def write(self, vals):
        protected = {'cutover_at', 'key', 'company_id', 'warehouse_id', 'website_url', 'user_id', 'validation_mode', 'secret_env'}
        if protected.intersection(vals) and any(self.mapped('enabled')):
            raise UserError('Pause the connection before changing its scope.')
        if 'commissioned' in vals and not vals['commissioned'] and any(self.mapped('commissioned')):
            raise UserError('The activation history cannot be reset.')
        if {'cutover_at', 'key', 'company_id', 'validation_mode'}.intersection(vals) and any(self.mapped('commissioned')):
            raise UserError('The original activation boundary and store identity are permanent. Historical imports require a separate reconciliation workflow.')
        with self.env.cr.savepoint():
            result = super().write(dict(vals, commissioned=True) if vals.get('enabled') else vals)
            if vals.get('enabled'):
                for store in self:
                    store._readiness()
            elif {'auto_payments', 'auto_invoices', 'acceptance_complete', 'pricelist_ids'}.intersection(vals):
                for store in self.filtered(lambda record: record.enabled and record.validation_mode):
                    store._check_validation_scope()
        return result

    def _accept(self, payload):
        self.ensure_one()
        validate_order(payload)
        self._lock()
        if not self.enabled:
            raise ReviewRequired('Connection is paused')
        self._check_validation_scope(payload)
        if utc(payload['created_at']) < self.cutover_at:
            raise ReviewRequired('Historical order is outside the activation boundary')
        orders = self.env['immortelle.woo.order']
        record = orders.search([('store_id', '=', self.id), ('woo_id', '=', payload['order_id'])], limit=1)
        digest = hashlib.sha256(canonical(payload).encode()).hexdigest()
        if record:
            action = revision_action(record.revision, record.payload_hash, payload['revision'], digest)
            if action != 'apply':
                return record._receipt(action)
        else:
            record = orders.create({'store_id': self.id, 'woo_id': payload['order_id']})
        record.write({'revision': payload['revision'], 'payload_hash': digest,
                      'payload': canonical(payload), 'woo_number': str(payload.get('order_number', payload['order_id']))[:80],
                      'status': payload['status'], 'last_received_at': fields.Datetime.now(),
                      'capture_observed': record.capture_observed or payload['payment']['captured'],
                      'customer_note': payload.get('customer_note', ''),
                      'shipping_method': ' / '.join(line['label'] for line in payload['shipping_lines'])[:1000]})
        try:
            with self.env.cr.savepoint():
                record._apply(payload)
        except (ReviewRequired, UserError, ValidationError) as exc:
            record.write({'state': 'review', 'problem': str(exc)[:2000]})
        # Receipt says received vs reserved explicitly; Woo must not treat review as a sale.
        self.sudo().write({'stock_dirty': True})
        return record._receipt('applied')

    def _mapping(self, product_id, variation_id):
        result = self.mapping_ids.filtered(lambda m: m.approved and m.woo_product_id == product_id and m.woo_variation_id == variation_id)
        if len(result) != 1 or not result.product_id.active or not result.product_id.sale_ok:
            raise ReviewRequired('Unapproved, unavailable or ambiguous website product: %s/%s' % (product_id, variation_id))
        if result.product_id.company_id and result.product_id.company_id != self.company_id:
            raise ReviewRequired('Product belongs to a different company')
        if not result.product_id.is_storable:
            raise ReviewRequired('Only physical products and native inventory kits are enabled in this release')
        if not result._units_compatible():
            raise ReviewRequired('Website unit conversion exceeds Odoo quantity precision')
        if result.product_id.standard_price <= 0 and not result.product_id.is_kits:
            raise ReviewRequired('Product cost must be resolved before automatic website fulfilment')
        return result

    def _stock_payload(self):
        self.ensure_one()
        self._lock()
        self._check_validation_scope()
        entries = []
        for mapping in self.mapping_ids:
            product = mapping.product_id.with_company(self.company_id).with_context(location=self.warehouse_id.lot_stock_id.id)
            available = mapping.approved and mapping._units_compatible() and product.active and product.sale_ok and product.is_storable and (product.standard_price > 0 or product.is_kits)
            qty = max(0, math.floor(product.free_qty / mapping.units_per_woo) - self.buffer_units) if available else 0
            entries.append({'product_id': mapping.woo_product_id, 'variation_id': mapping.woo_variation_id,
                            'odoo_product_id': product.id, 'approved': bool(available), 'quantity': qty})
        # This is a stock-only API. Names, prices, descriptions and SKUs are intentionally absent.
        # PostgreSQL sequence values survive rollback, including an uncertain HTTP response.
        # Use the installed sequence directly: next_by_code applies a company
        # filter and can return False for a different company, yielding revision 0.
        revision = int(self.env.ref('immortelle_woo_bridge.stock_sequence').sudo()._next())
        if revision <= 0:
            raise ReviewRequired('Stock revision sequence is not configured correctly')
        self.sudo().write({'stock_sequence': revision})
        return {'schema': 2, 'sequence': revision, 'products': entries, 'generated_at': fields.Datetime.now().isoformat() + 'Z'}

    def _enqueue_stock(self):
        payload = self._stock_payload()
        self.env['immortelle.woo.dispatch'].create({'store_id':self.id,'sequence':payload['sequence'],'body':canonical(payload)})
        self.sudo().write({'stock_dirty':False})

    @api.model
    def _cron_sync(self):
        if not self.env.context.get('cron_id'):
            raise ReviewRequired('Reconciliation must run from the scheduled worker')
        for store in self.sudo().search([('enabled', '=', True)]):
            try:
                store = store._execution_store()
                store._lock()
                if not store.enabled:
                    continue
                store._check_validation_scope()
            except (UserError, ValidationError, ReviewRequired) as exc:
                store.sudo().write({'stock_error': str(exc)[:1000], 'stock_dirty': True})
                continue
            for record in store.env['immortelle.woo.order'].search([('store_id', '=', store.id), ('state', '=', 'ready')], limit=100):
                try:
                    with self.env.cr.savepoint():
                        record._expire_pending()
                        record._accounting()
                except (UserError, ValidationError, ReviewRequired) as exc:
                    record.write({'state': 'review', 'problem': str(exc)[:2000]})
            try:
                with self.env.cr.savepoint():
                    # Periodic full reconciliation also catches POS, MRP and manual inventory edits.
                    store._enqueue_stock()
            except (ValueError, UserError, ValidationError, ReviewRequired) as exc:
                store.sudo().write({'stock_error': str(exc)[:1000], 'stock_dirty': True})
            # Release inventory/accounting/store locks before any outbound network call.
            if not self.env['ir.cron']._commit_progress(1):
                return
        self.env['immortelle.woo.dispatch']._cron_dispatch()


class BridgeMapping(models.Model):
    _name = 'immortelle.woo.mapping'
    _description = 'Approved website variant mapping'
    _check_company_auto = True
    _rec_name = 'website_label'

    store_id = fields.Many2one('immortelle.woo.store', required=True, ondelete='cascade')
    company_id = fields.Many2one(related='store_id.company_id', store=True)
    woo_product_id = fields.Integer(required=True)
    woo_variation_id = fields.Integer(default=0, required=True)
    website_label = fields.Char(help='Informational only. Never written onto the Odoo product.')
    product_id = fields.Many2one('product.product', required=True, check_company=True, ondelete='restrict')
    units_per_woo = fields.Float(default=1, required=True, help='Odoo sale units for one website unit. Size in the name is not a multiplier.')
    approved = fields.Boolean(default=False)
    evidence = fields.Text(help='Size / scent / colour verification and recipe review.')
    _external_unique = models.Constraint('UNIQUE(store_id, woo_product_id, woo_variation_id)', 'Website variant already mapped.')

    def _units_compatible(self):
        self.ensure_one()
        if not math.isfinite(self.units_per_woo) or self.units_per_woo <= 0:
            return False
        rounded = float_round(self.units_per_woo, precision_rounding=self.product_id.uom_id.rounding)
        return math.isclose(self.units_per_woo, rounded, rel_tol=0, abs_tol=1e-9)

    @api.constrains('woo_product_id', 'woo_variation_id', 'units_per_woo', 'approved', 'product_id', 'evidence')
    def _validate(self):
        for record in self:
            if record.woo_product_id <= 0 or record.woo_variation_id < 0 or not math.isfinite(record.units_per_woo) or record.units_per_woo <= 0:
                raise ValidationError('Invalid variant IDs or unit conversion')
            if not record._units_compatible():
                raise ValidationError('Website unit conversion must respect Odoo quantity precision.')
            if record.approved and (not record.evidence or not record.product_id.active or not record.product_id.sale_ok):
                raise ValidationError('Only active, saleable and evidenced mappings may be approved.')

    def write(self, vals):
        if {'product_id', 'woo_product_id', 'woo_variation_id', 'units_per_woo', 'bundle_weight'}.intersection(vals) and any(self.mapped('store_id.enabled')):
            raise UserError('Pause the connection before remapping a product.')
        return super().write(vals)


class BridgeGateway(models.Model):
    _name = 'immortelle.woo.gateway'
    _description = 'Website payment clearing configuration'
    _check_company_auto = True
    store_id = fields.Many2one('immortelle.woo.store', required=True, ondelete='cascade')
    company_id = fields.Many2one(related='store_id.company_id', store=True)
    code = fields.Char(required=True)
    currency_id = fields.Many2one('res.currency', required=True)
    journal_id = fields.Many2one('account.journal', required=True, check_company=True)
    method_line_id = fields.Many2one('account.payment.method.line', required=True, check_company=True)
    approved = fields.Boolean(default=False)
    _gateway_unique = models.Constraint('UNIQUE(store_id, code, currency_id)', 'Gateway / currency already configured.')

    @api.constrains('journal_id', 'method_line_id', 'currency_id', 'approved')
    def _validate(self):
        for row in self:
            if row.method_line_id.journal_id != row.journal_id or row.method_line_id.payment_type != 'inbound':
                raise ValidationError('Select an inbound payment method belonging to the journal.')
            if row.journal_id.currency_id and row.journal_id.currency_id != row.currency_id:
                raise ValidationError('Journal currency conflicts with the order currency.')
            if row.approved and not row.method_line_id.payment_account_id:
                raise ValidationError('An outstanding receipts / clearing account is required.')


class BridgeOrder(models.Model):
    _name = 'immortelle.woo.order'
    _description = 'Website order synchronization record'
    _order = 'id desc'
    _check_company_auto = True
    _rec_name = 'woo_number'

    store_id = fields.Many2one('immortelle.woo.store', required=True, ondelete='restrict')
    company_id = fields.Many2one(related='store_id.company_id', store=True)
    woo_id = fields.Integer(required=True, index=True)
    woo_number = fields.Char()
    revision = fields.Integer(default=0)
    payload_hash = fields.Char()
    contract_hash = fields.Char()
    payload = fields.Text(groups='base.group_system,immortelle_woo_bridge.group_bridge_service')
    state = fields.Selection([('new', 'Received'), ('ready', 'Synchronized'), ('review', 'Needs review'), ('cancelled', 'Cancelled')], default='new', required=True)
    status = fields.Char()
    customer_note = fields.Text(readonly=True)
    shipping_method = fields.Char(readonly=True)
    problem = fields.Text()
    sale_id = fields.Many2one('sale.order', check_company=True, ondelete='restrict')
    payment_id = fields.Many2one('account.payment', check_company=True, ondelete='restrict')
    transaction_ref = fields.Char(index=True)
    capture_observed = fields.Boolean(default=False, readonly=True, copy=False)
    hold_until = fields.Datetime()
    last_received_at = fields.Datetime()
    target_warehouse_id = fields.Many2one('stock.warehouse', check_company=True)
    _order_unique = models.Constraint('UNIQUE(store_id, woo_id)', 'Order already imported.')
    _transaction_unique = models.Constraint('UNIQUE(store_id, transaction_ref)', 'Capture is already linked to another website order.')

    def _receipt(self, result):
        deliveries = self.sale_id.picking_ids.filtered(lambda p: p.picking_type_id.code == 'outgoing' and p.state != 'cancel')
        reserved = bool(self.sale_id and self.sale_id.state == 'sale' and self.state == 'ready' and
                        fully_reserved(deliveries))
        return {'result': result, 'order_id': self.woo_id, 'revision': self.revision,
                'state': self.state, 'reserved': reserved, 'sale_reference': self.sale_id.name or None,
                'message': self.problem or ''}

    def action_retry(self):
        for record in self:
            record.store_id._lock()
            # A human retry keeps the same external ID; never creates a second order.
            record._apply(json.loads(record.payload))

    def _partner(self, address, kind, parent=False):
        country = self.env['res.country'].search([('code', '=', address.get('country'))], limit=1)
        if not country:
            raise ReviewRequired('A valid customer country is required')
        state = self.env['res.country.state'].search([('country_id', '=', country.id), ('code', '=', address.get('state', ''))], limit=1)
        name = ' '.join([address.get('first_name', ''), address.get('last_name', '')]).strip()
        # Order-scoped address snapshots never overwrite existing customer address masters.
        return self.env['res.partner'].with_context(**QUIET).create({
            'name': name or address.get('company') or 'Website customer', 'type': kind,
            'parent_id': parent.id if parent else False, 'company_id': self.company_id.id,
            'street': address.get('address_1'), 'street2': address.get('address_2'),
            'city': address.get('city'), 'zip': address.get('postcode'), 'country_id': country.id,
            'state_id': state.id, 'email': address.get('email'), 'phone': address.get('phone'),
        })

    def _customer(self, payload):
        bindings = self.env['immortelle.woo.customer']
        woo_id = payload['customer_id']
        if woo_id:
            binding = bindings.search([('store_id', '=', self.store_id.id), ('woo_id', '=', woo_id)], limit=1)
            if binding:
                if not binding.partner_id.active:
                    raise ReviewRequired('The linked Odoo customer is archived')
                return binding.partner_id
        email = payload['billing'].get('email', '').strip().lower()
        if not email:
            raise ReviewRequired('Customer email is required for matching')
        escaped_email = email.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
        partners = self.env['res.partner'].search([('email', '=ilike', escaped_email), ('parent_id', '=', False),
                                                   ('company_id', 'in', [False, self.company_id.id]), ('type', '=', 'contact')], limit=2)
        if len(partners) > 1:
            raise ReviewRequired('Customer email matches more than one Odoo customer')
        partner = partners or self._partner(payload['billing'], 'contact')
        if woo_id:
            bindings.create({'store_id': self.store_id.id, 'woo_id': woo_id, 'partner_id': partner.id})
        return partner

    def _taxes(self, product, payload, fiscal_position):
        taxes = product.taxes_id.filtered(lambda t: t.company_id == self.company_id)
        if fiscal_position:
            taxes = fiscal_position.map_tax(taxes)
        if self.store_id.tax_policy == 'review':
            raise ReviewRequired('Website tax treatment has not been verified')
        if taxes.filtered(lambda t: not t.price_include):
            raise ReviewRequired('This release requires price-included Odoo sale taxes')
        return taxes

    def _create_sale(self, payload):
        store = self.store_id
        if payload.get('special_tender'):
            raise ReviewRequired('Gift card or store-credit tender requires liability accounting review')
        currency = self.env['res.currency'].search([('name', '=', payload['currency']), ('active', '=', True)], limit=1)
        pricelists = store.pricelist_ids.filtered(lambda p: p.currency_id == currency)
        if len(pricelists) != 1:
            raise ReviewRequired('Exactly one approved pricelist is required for the order currency')
        destination = payload['shipping'].get('country') or payload['billing'].get('country')
        fp = self.env['account.fiscal.position']
        if destination != 'TT':
            fp = store.export_fiscal_position_id
            if not fp:
                raise ReviewRequired('International destination requires an approved fiscal position')
        partner = self._customer(payload)
        billing = self._partner(payload['billing'], 'invoice', partner)
        ship = payload['shipping'] if payload['shipping'].get('country') else payload['billing']
        shipping = self._partner(ship, 'delivery', partner)
        values = self._sale_item_commands(payload, fp)
        for kind, service in [('shipping_lines', store.shipping_product_id), ('fee_lines', store.fee_product_id)]:
            for line in payload.get(kind, []):
                gross = float(money(line['total']) + money(line['tax']))
                if not gross:
                    continue
                if not service or service.type != 'service' or not service.sale_ok:
                    raise ReviewRequired('Shipping / fee service product needs an approved Odoo mapping')
                values.append(Command.create({'product_id': service.id, 'product_uom_id': service.uom_id.id,
                                              'product_uom_qty': 1, 'price_unit': gross, 'discount': 0,
                                              'tax_ids': [Command.set(self._taxes(service, payload, fp).ids)]}))
        sale = self.env['sale.order'].with_context(**QUIET).create({
            'company_id': self.company_id.id, 'partner_id': partner.id,
            'partner_invoice_id': billing.id, 'partner_shipping_id': shipping.id,
            'warehouse_id': store.warehouse_id.id, 'pricelist_id': pricelists.id,
            'fiscal_position_id': fp.id, 'team_id': store.team_id.id,
            'client_order_ref': 'WOO-%s' % self.woo_number, 'origin': 'WooCommerce #%s' % self.woo_number,
            'imb_order_id': self.id, 'order_line': values,
        })
        if currency.compare_amounts(sale.amount_total, float(money(payload['total']))) != 0:
            raise ReviewRequired('Odoo and website order totals differ; no balancing adjustment was invented')
        if store.tax_policy == 'explicit' and currency.compare_amounts(sale.amount_tax, float(money(payload['tax_total']))) != 0:
            raise ReviewRequired('Odoo and website tax amounts differ')
        sale.action_confirm()
        # Respect the original sale date without affecting current stock movement dates.
        sale.write({'date_order': utc(payload['created_at'])})
        pickings = sale.picking_ids.filtered(lambda p: p.state not in ('done', 'cancel'))
        pickings.action_assign()
        stock_lines = sale.order_line.filtered(lambda l: l.product_id.is_storable)
        if stock_lines and not fully_reserved(pickings):
            raise ReviewRequired('Insufficient reservable stock at the chosen warehouse')
        self.write({'sale_id': sale.id, 'contract_hash': commercial_fingerprint(payload)})

    def _apply(self, payload):
        self.ensure_one()
        if payload['status'] in ('cancelled', 'failed'):
            if self.capture_observed or self.payment_id or (self.sale_id and (self.sale_id.invoice_ids or any(p.state == 'done' for p in self.sale_id.picking_ids))):
                raise ReviewRequired('Paid or delivered cancellation needs the return / credit workflow')
            if self.sale_id:
                self.sale_id.with_context(disable_cancel_warning=True).action_cancel()
            self.write({'state': 'cancelled', 'problem': False})
            return
        if self.sale_id and self.sale_id.state == 'cancel':
            raise ReviewRequired('Order was cancelled or expired; review stock before accepting late payment')
        if self.sale_id and self.contract_hash != commercial_fingerprint(payload):
            raise ReviewRequired('Confirmed order amounts, products or addresses changed; review before amending fulfilment')
        if not self.sale_id:
            self._create_sale(payload)
        if payload.get('refunds') or payload['status'] == 'refunded':
            raise ReviewRequired('Refund received: reconcile native Odoo credit note and any physical return separately')
        self.write({'state': 'ready', 'problem': False,
                    'hold_until': utc(payload['created_at']) + timedelta(minutes=self.store_id.hold_minutes) if payload['status'] == 'pending' and not payload.get('payment', {}).get('captured') else False})
        self._accounting()

    def _accounting(self):
        self.ensure_one()
        if not self.sale_id or self.sale_id.state != 'sale' or self.state != 'ready':
            return
        payload = json.loads(self.payload)
        payment = payload.get('payment', {})
        if self.payment_id and payment.get('captured') and self.transaction_ref != payment['gateway'] + ':' + payment['transaction_id']:
            raise ReviewRequired('Captured transaction changed after the original receipt; reconcile before proceeding')
        if payment.get('captured') is True and not self.payment_id and self.store_id.auto_payments:
            if payment.get('gateway') in ('cod', 'bacs', 'cheque'):
                raise ReviewRequired('Offline payment needs bank / cash receipt verification in Odoo')
            if not payment.get('transaction_id') or not payment.get('paid_at'):
                raise ReviewRequired('Capture lacks transaction reference or paid date')
            reference = payment['gateway'] + ':' + payment['transaction_id']
            if self.search_count([('store_id', '=', self.store_id.id),
                                  ('transaction_ref', '=', reference), ('id', '!=', self.id)], limit=1):
                raise ReviewRequired('This captured payment is already linked to another website order')
            gateway = self.store_id.gateway_ids.filtered(lambda g: g.approved and g.code == payment['gateway'] and g.currency_id == self.sale_id.currency_id)
            if len(gateway) != 1:
                raise ReviewRequired('Payment gateway clearing journal is not approved for this currency')
            receipt = self.env['account.payment'].with_context(**QUIET).create({
                'payment_type': 'inbound', 'partner_type': 'customer', 'partner_id': self.sale_id.partner_id.id,
                'company_id': self.company_id.id, 'journal_id': gateway.journal_id.id,
                'payment_method_line_id': gateway.method_line_id.id,
                'amount': float(money(payload['total'])), 'currency_id': self.sale_id.currency_id.id,
                'date': utc(payment['paid_at']).date(), 'memo': 'WOO-%s / %s' % (self.woo_number, payment['transaction_id']),
            })
            receipt.action_post()
            self.write({'payment_id': receipt.id, 'transaction_ref': reference})
        deliveries = self.sale_id.picking_ids.filtered(lambda p: p.picking_type_id.code == 'outgoing' and p.state != 'cancel')
        fully_delivered = bool(deliveries) and all(p.state == 'done' for p in deliveries)
        invoices = self.sale_id.invoice_ids.filtered(lambda i: i.move_type == 'out_invoice' and i.state != 'cancel')
        if fully_delivered and self.store_id.auto_invoices and not invoices:
            physical_lines = self.sale_id.order_line.filtered(lambda line: line.product_id.is_storable)
            if any(float_compare(line.qty_delivered, line.product_uom_qty,
                                 precision_rounding=line.product_uom_id.rounding) < 0
                   for line in physical_lines):
                raise ReviewRequired('Delivery was closed short; review unshipped quantities before invoicing')
            invoices = self.sale_id.with_context(**QUIET)._create_invoices()
            if len(invoices) != 1 or self.sale_id.currency_id.compare_amounts(invoices.amount_total, self.sale_id.amount_total) != 0:
                raise ReviewRequired('Invoice total differs from the confirmed order')
            invoices.action_post()
        if self.payment_id and invoices and all(i.state == 'posted' for i in invoices):
            lines = (invoices.line_ids + self.payment_id.move_id.line_ids).filtered(lambda l: l.account_id.account_type == 'asset_receivable' and not l.reconciled)
            for account in lines.account_id:
                matching = lines.filtered(lambda l: l.account_id == account)
                if len(matching) > 1:
                    matching.reconcile()

    def _expire_pending(self):
        if self.hold_until and self.hold_until < fields.Datetime.now() and self.status == 'pending' and not self.capture_observed and not self.payment_id:
            if any(p.state == 'done' for p in self.sale_id.picking_ids):
                raise ReviewRequired('Unpaid pending order has a validated delivery')
            self.sale_id.with_context(disable_cancel_warning=True).action_cancel()
            self.write({'state': 'cancelled', 'problem': 'Unpaid reservation expired; late capture requires review'})

    def action_change_warehouse(self):
        for record in self:
            record.store_id._lock()
            sale = record.sale_id
            target = record.target_warehouse_id
            if not sale or not target or target.company_id != record.company_id or target.delivery_steps != 'ship_only':
                raise UserError('Choose a valid one-step warehouse in the same company.')
            if sale.invoice_ids or sale.picking_ids.filtered(lambda p: p.state == 'done'):
                raise UserError('Use native transfer / return workflows after delivery or invoicing.')
            moves = sale.picking_ids.move_ids
            if moves.filtered(lambda m: m.picked or m.created_production_id or
                              ('created_purchase_line_ids' in m._fields and m.created_purchase_line_ids)):
                raise UserError('Work or procurement has started. Review its linked documents first.')
            sale.with_context(disable_cancel_warning=True).action_cancel()
            sale.action_draft()
            sale.write({'warehouse_id': target.id})
            sale.action_confirm()
            pending = sale.picking_ids.filtered(lambda p: p.state not in ('done', 'cancel'))
            pending.action_assign()
            if not fully_reserved(pending):
                raise UserError('Target cannot reserve the full order. Original reservation is preserved by rollback.')
            record.store_id.sudo().write({'stock_dirty': True})


class SaleOrder(models.Model):
    _inherit = 'sale.order'
    imb_order_id = fields.Many2one('immortelle.woo.order', string='WooCommerce sync', copy=False, readonly=True, ondelete='restrict')

    def write(self, vals):
        if 'warehouse_id' in vals and self.filtered(lambda s: s.imb_order_id and s.state == 'sale'):
            raise UserError('Use Change Fulfilment Warehouse on the website sync record to move reservations safely.')
        return super().write(vals)


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'
    imb_woo_line_id = fields.Integer(copy=False, readonly=True)
    imb_website_label = fields.Char(string='Website display name', copy=False, readonly=True)


class BridgeCustomer(models.Model):
    _name = 'immortelle.woo.customer'
    _description = 'Permanent website customer link'
    _check_company_auto = True
    _rec_name = 'partner_id'

    store_id = fields.Many2one('immortelle.woo.store', required=True, ondelete='restrict')
    company_id = fields.Many2one(related='store_id.company_id', store=True)
    woo_id = fields.Integer(required=True)
    partner_id = fields.Many2one('res.partner', required=True, check_company=True, ondelete='restrict')
    _customer_unique = models.Constraint('UNIQUE(store_id, woo_id)', 'Website customer already linked.')

    @api.constrains('woo_id', 'partner_id')
    def _validate(self):
        for record in self:
            if record.woo_id <= 0 or record.partner_id.parent_id:
                raise ValidationError('Link a registered website customer to an Odoo customer master.')
