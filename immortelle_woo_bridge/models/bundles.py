import math
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Command
from ..core import ReviewRequired, money, plan_order_items


class Bundle(models.Model):
    _name = 'immortelle.woo.bundle'
    _description = 'Approved website bundle composition'
    _check_company_auto = True

    name = fields.Char(required=True)
    store_id = fields.Many2one('immortelle.woo.store', required=True, ondelete='restrict')
    company_id = fields.Many2one(related='store_id.company_id', store=True)
    woo_product_id = fields.Integer(required=True)
    slot_ids = fields.One2many('immortelle.woo.bundle.slot', 'bundle_id')
    packaging_ids = fields.One2many('immortelle.woo.bundle.packaging', 'bundle_id')
    packaging_reviewed = fields.Boolean(help='Explicitly confirm packaging, including when no additional packaging is used.')
    evidence = fields.Text(required=True)
    approved = fields.Boolean(default=False)
    _identity_unique = models.Constraint('UNIQUE(store_id, woo_product_id)', 'Bundle already configured.')

    @api.constrains('approved', 'packaging_reviewed', 'slot_ids', 'woo_product_id')
    def _validate(self):
        for record in self:
            if record.woo_product_id <= 0:
                raise ValidationError('A positive Woo bundle product ID is required.')
            if record.approved and (not record.packaging_reviewed or not record.slot_ids or not record.evidence):
                raise ValidationError('Verify the component slots, packaging and evidence before approval.')

    def write(self, vals):
        if any(self.mapped('store_id.enabled')):
            raise UserError('Pause before changing bundle policy.')
        return super().write(vals)

    def _policy(self):
        self.ensure_one()
        if not self.approved or not self.packaging_reviewed:
            raise ReviewRequired('Bundle composition / packaging requires approval')
        slots, weights = {}, {}
        for slot in self.slot_ids:
            identities = []
            for mapping in slot.mapping_ids:
                # An approved bundle cannot circumvent a disabled product mapping.
                self.store_id._mapping(mapping.woo_product_id, mapping.woo_variation_id)
                if mapping.bundle_weight <= 0:
                    raise ReviewRequired('Approve positive bundle allocation weights from Odoo prices')
                identity = (mapping.woo_product_id, mapping.woo_variation_id)
                identities.append(identity)
                weights[identity] = str(mapping.bundle_weight)
            slots[slot.woo_item_id] = {'identities': identities, 'min': slot.minimum, 'max': slot.maximum}
        return {'slots': slots, 'weights': weights}


class BundleSlot(models.Model):
    _name = 'immortelle.woo.bundle.slot'
    _description = 'Website bundle component slot'
    _check_company_auto = True

    bundle_id = fields.Many2one('immortelle.woo.bundle', required=True, ondelete='cascade')
    company_id = fields.Many2one(related='bundle_id.company_id', store=True)
    woo_item_id = fields.Integer(required=True)
    mapping_ids = fields.Many2many('immortelle.woo.mapping', check_company=True, required=True)
    minimum = fields.Integer(default=1)
    maximum = fields.Integer(default=1)
    _slot_unique = models.Constraint('UNIQUE(bundle_id, woo_item_id)', 'Bundle slot already configured.')

    @api.constrains('woo_item_id', 'minimum', 'maximum', 'mapping_ids', 'bundle_id')
    def _validate(self):
        for row in self:
            if row.woo_item_id <= 0 or row.minimum < 0 or row.maximum < max(1, row.minimum) or not row.mapping_ids:
                raise ValidationError('Each slot needs a valid ID, quantity range and allowed mappings.')
            if row.mapping_ids.filtered(lambda m: m.store_id != row.bundle_id.store_id):
                raise ValidationError('Bundle mappings must belong to the same connection.')

    @api.model_create_multi
    def create(self, vals_list):
        bundles = self.env['immortelle.woo.bundle'].browse([v['bundle_id'] for v in vals_list])
        if any(bundles.mapped('store_id.enabled')):
            raise UserError('Pause before changing bundle slots.')
        return super().create(vals_list)

    def write(self, vals):
        if any(self.mapped('bundle_id.store_id.enabled')):
            raise UserError('Pause before changing bundle slots.')
        return super().write(vals)

    def unlink(self):
        if any(self.mapped('bundle_id.store_id.enabled')):
            raise UserError('Pause before deleting bundle slots.')
        return super().unlink()


class BundlePackaging(models.Model):
    _name = 'immortelle.woo.bundle.packaging'
    _description = 'Additional website bundle packaging'
    _check_company_auto = True

    bundle_id = fields.Many2one('immortelle.woo.bundle', required=True, ondelete='cascade')
    company_id = fields.Many2one(related='bundle_id.company_id', store=True)
    product_id = fields.Many2one('product.product', required=True, check_company=True, ondelete='restrict')
    quantity = fields.Float(required=True, default=1)

    @api.constrains('product_id', 'quantity')
    def _validate(self):
        for row in self:
            if not math.isfinite(row.quantity) or row.quantity <= 0 or not row.product_id.is_storable or not row.product_id.active:
                raise ValidationError('Packaging must be an existing active stock item with a positive quantity.')

    @api.model_create_multi
    def create(self, vals_list):
        if any(self.env['immortelle.woo.bundle'].browse([v['bundle_id'] for v in vals_list]).mapped('store_id.enabled')):
            raise UserError('Pause before changing packaging.')
        return super().create(vals_list)

    def write(self, vals):
        if any(self.mapped('bundle_id.store_id.enabled')):
            raise UserError('Pause before changing packaging.')
        return super().write(vals)

    def unlink(self):
        if any(self.mapped('bundle_id.store_id.enabled')):
            raise UserError('Pause before deleting packaging.')
        return super().unlink()


class BundleMapping(models.Model):
    _inherit = 'immortelle.woo.mapping'
    bundle_weight = fields.Float(default=0, help='Approved Odoo reference selling price for one Woo unit, in a common currency. Used only to allocate a parent-priced bundle total. Does not change either product price.')

    @api.constrains('bundle_weight')
    def _weight_valid(self):
        for row in self:
            if not math.isfinite(row.bundle_weight) or row.bundle_weight < 0:
                raise ValidationError('Invalid bundle reference price.')


class BundleStore(models.Model):
    _inherit = 'immortelle.woo.store'
    bundle_ids = fields.One2many('immortelle.woo.bundle', 'store_id')

    def _stock_payload(self):
        payload = super()._stock_payload()
        quantities = {(p['product_id'], p['variation_id']): p['quantity'] for p in payload['products'] if p['approved']}
        entries = []
        for bundle in self.bundle_ids:
            approved, capacity = False, 0
            try:
                policy = bundle._policy()
                bounds = [sum(quantities.get(key, 0) for key in slot['identities']) // slot['max']
                          for slot in policy['slots'].values() if slot['min'] > 0]
                packaging = {}
                for pack in bundle.packaging_ids:
                    packaging[pack.product_id] = packaging.get(pack.product_id, 0) + pack.quantity
                for product, quantity in packaging.items():
                    if not product.active or not product.is_storable or product.standard_price <= 0:
                        raise ReviewRequired('Packaging inventory / cost needs review')
                    free = product.with_company(self.company_id).with_context(location=self.warehouse_id.lot_stock_id.id).free_qty
                    bounds.append(max(0, math.floor(free / quantity) - self.buffer_units))
                if not bounds:
                    raise ReviewRequired('At least one required physical component is needed')
                approved, capacity = True, min(bounds)
            except ReviewRequired:
                pass
            entries.append({'product_id': bundle.woo_product_id, 'approved': approved, 'quantity': capacity})
        # Capacity is an upper bound for selectable variants. Native Woo component
        # checks and the synchronous Odoo reservation remain the checkout authority.
        payload['bundles'] = entries
        return payload


class BundleOrder(models.Model):
    _inherit = 'immortelle.woo.order'

    def _sale_item_commands(self, payload, fiscal_position):
        bundles = self.store_id.bundle_ids.filtered(lambda b: b.approved and b.woo_product_id in [l['product_id'] for l in payload['lines'] if l['type'] == 'bundle'])
        policies = {bundle.woo_product_id: bundle._policy() for bundle in bundles}
        plan = plan_order_items(payload['lines'], policies)
        values = []
        sequence = 0
        for group in plan:
            parent = group['parent']
            if parent:
                bundle = bundles.filtered(lambda b: b.woo_product_id == parent['product_id'])
                sequence += 10
                values.append(Command.create({'display_type': 'line_section', 'name': bundle.name,
                    'sequence': sequence, 'imb_woo_line_id': parent['id'], 'imb_website_label': parent['label']}))
            for line, gross in group['items']:
                mapping = self.store_id._mapping(line['product_id'], line['variation_id'])
                product = mapping.product_id
                quantity = float(money(line['quantity'])) * mapping.units_per_woo
                sequence += 10
                values.append(Command.create({'product_id': product.id, 'product_uom_id': product.uom_id.id,
                    'product_uom_qty': quantity, 'price_unit': float(gross) / quantity, 'discount': 0,
                    'sequence': sequence, 'tax_ids': [Command.set(self._taxes(product, payload, fiscal_position).ids)],
                    'imb_woo_line_id': line['id'], 'imb_website_label': line['label'],
                    'imb_bundle_parent_id': parent['id'] if parent else 0}))
            if parent:
                for pack in bundle.packaging_ids:
                    product = pack.product_id
                    if not product.active or not product.is_storable or product.standard_price <= 0:
                        raise ReviewRequired('Bundle packaging inventory / cost needs review')
                    sequence += 10
                    values.append(Command.create({'product_id': product.id, 'product_uom_id': product.uom_id.id,
                        'product_uom_qty': pack.quantity * float(money(parent['quantity'])), 'price_unit': 0,
                        'sequence': sequence, 'tax_ids': [Command.clear()], 'imb_bundle_parent_id': parent['id']}))
        return values


class BundleSaleLine(models.Model):
    _inherit = 'sale.order.line'
    imb_bundle_parent_id = fields.Integer(copy=False, readonly=True)
