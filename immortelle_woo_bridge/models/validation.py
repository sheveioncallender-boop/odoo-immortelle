"""Unpaid staging validation in an explicitly pinned, isolated Odoo company.

This is not production acceptance and cannot be promoted into a production
connection. Secure module or server configuration pins the test scope first.
"""
import json
import os

from odoo import fields, models
from odoo.exceptions import UserError

from ..core import ReviewRequired


class ValidationStore(models.Model):
    _inherit = 'immortelle.woo.store'

    validation_mode = fields.Boolean(
        default=False, copy=False,
        help='Unpaid synthetic staging orders only, in a separate company pinned by secure configuration. This does not certify production acceptance.')

    def _check_validation_scope(self, payload=None):
        self.ensure_one()
        module_configuration = self._check_module_configuration()
        self._check_execution_user()
        if not self.validation_mode:
            if self.key.startswith('validation_'):
                raise UserError('Validation connection keys cannot be used for production.')
            return
        try:
            scope = json.loads(os.environ.get('IMMORTELLE_WOO_VALIDATION_SCOPE', ''))
        except (ValueError, TypeError):
            scope = None
        expected = {'key': self.key, 'company_id': self.company_id.id,
                    'website_url': self.website_url.rstrip('/'),
                    'secret_env': self.sudo().secret_env}
        if (not module_configuration and (not isinstance(scope, dict) or scope != expected)) or not self.key.startswith('validation_'):
            raise UserError('The exact validation company, website, connection key and secret name must be authorized in server configuration.')
        if self.company_id == self.env.ref('base.main_company'):
            raise UserError('Validation cannot use the main business company.')
        pinned_administrator = module_configuration and self.user_id.has_group('base.group_system')
        if not pinned_administrator and set(self.user_id.company_ids.ids) != {self.company_id.id}:
            raise UserError('A non-administrator validation user must have access only to the isolated test company.')
        if self.auto_payments or self.auto_invoices or self.acceptance_complete:
            raise UserError('Validation must keep automatic accounting and production acceptance off.')
        if not module_configuration and self.sudo().secret_env == 'IMMORTELLE_WOO_SHARED_SECRET':
            raise UserError('Validation requires a separate secret configuration.')
        other = self.sudo().search([('id', '!=', self.id)])
        secret = self._secret()
        if secret and any(secret == store._secret() for store in other):
            raise UserError('Validation and other connections must not share a secret.')
        if any(price.company_id != self.company_id for price in self.pricelist_ids):
            raise UserError('Validation pricelists must belong only to the isolated test company.')
        products = self.mapping_ids.product_id | self.shipping_product_id | self.fee_product_id
        if 'bundle_ids' in self._fields:
            products |= self.bundle_ids.packaging_ids.product_id
        seen = set()
        while products:
            products = products.filtered(lambda product: product.id not in seen)
            if not products:
                break
            if any(product.company_id != self.company_id for product in products):
                raise UserError('Validation may use only company-specific test products, including packaging and BOM components.')
            seen.update(products.ids)
            boms = self.env['mrp.bom'].search([
                ('product_tmpl_id', 'in', products.product_tmpl_id.ids),
                ('company_id', 'in', [False, self.company_id.id])])
            if any(bom.company_id != self.company_id for bom in boms):
                raise UserError('Validation cannot use shared business BOMs.')
            products = boms.bom_line_ids.product_id
        if payload is not None:
            email = payload['billing'].get('email', '').strip().lower()
            if payload['customer_id'] or not email.endswith('.invalid'):
                raise ReviewRequired('Validation requires a synthetic guest customer with an .invalid email address.')
            if payload['payment']['captured'] or payload['payment'].get('transaction_id'):
                raise ReviewRequired('This validation stage accepts unpaid orders only; gateway/accounting tests use a disposable database.')


class ValidationOrder(models.Model):
    _inherit = 'immortelle.woo.order'

    def _customer(self, payload):
        if not self.store_id.validation_mode:
            return super()._customer(payload)
        # Never reuse a global customer or an account copied from the live site.
        self.store_id._check_validation_scope(payload)
        return self._partner(payload['billing'], 'contact')

    def _apply(self, payload):
        self.store_id._check_validation_scope(payload)
        return super()._apply(payload)

    def _accounting(self):
        if self.store_id.validation_mode:
            self.store_id._check_validation_scope()
            return
        return super()._accounting()
