"""Administrator-only connection setup without host shell access.

Secrets are kept in a restricted database model, never in a store view or a
returned action. Database administrators and backup custodians remain trusted.
The existing environment configuration is still supported when no module
credential has been configured.
"""
from urllib.parse import urlparse

from odoo import SUPERUSER_ID, fields, models
from odoo.exceptions import AccessError, UserError


class ConnectionCredential(models.Model):
    _name = 'immortelle.woo.credential'
    _description = 'Private website connection configuration'
    _allow_sudo_commands = False

    store_id = fields.Many2one('immortelle.woo.store', required=True, ondelete='cascade', copy=False)
    company_id = fields.Many2one(related='store_id.company_id', store=True)
    scope = fields.Json(required=True, copy=False, groups='base.group_system')
    shared_secret = fields.Char(copy=False, groups='base.group_system')
    configured_by = fields.Many2one('res.users', required=True, copy=False)
    configured_at = fields.Datetime(required=True, copy=False)
    _store_unique = models.Constraint('UNIQUE(store_id)', 'Connection already configured.')


class ModuleSetupStore(models.Model):
    _inherit = 'immortelle.woo.store'

    credential_source = fields.Char(compute='_compute_credential_status', groups='base.group_system')
    secret_configured = fields.Boolean(compute='_compute_credential_status', groups='base.group_system')
    previous_executor_id = fields.Many2one('res.users', readonly=True, copy=False, groups='base.group_system')
    executor_changed_by = fields.Many2one('res.users', readonly=True, copy=False, groups='base.group_system')
    executor_changed_at = fields.Datetime(readonly=True, copy=False, groups='base.group_system')

    def _module_credential(self):
        self.ensure_one()
        return self.env['immortelle.woo.credential'].sudo().search([('store_id', '=', self.id)], limit=1)

    def _module_scope(self):
        self.ensure_one()
        params = self.env['ir.config_parameter'].sudo()
        return {
            'key': self.key, 'company_id': self.company_id.id, 'user_id': self.user_id.id,
            'warehouse_id': self.warehouse_id.id, 'website_url': self.website_url.rstrip('/'),
            'validation': bool(self.validation_mode),
            'database_uuid': params.get_param('database.uuid'), 'database_name': self.env.cr.dbname,
            'odoo_url': (params.get_param('web.base.url') or '').rstrip('/'),
        }

    def _check_module_configuration(self):
        credential = self._module_credential()
        if credential and (credential.scope != self._module_scope() or len(credential.shared_secret or '') < 32):
            raise UserError('The saved connection configuration no longer matches this database, company or website. Pause and review administrator setup.')
        return credential

    def _secret(self):
        credential = self._module_credential()
        if credential:
            # Fail authentication closed after a clone, scope change or revocation.
            return (credential.shared_secret or '') if credential.scope == self._module_scope() else ''
        return super()._secret()

    def _request_origin_allowed(self, origin):
        credential = self._module_credential()
        return not credential or (
            credential.scope == self._module_scope()
            and origin.rstrip('/') == credential.scope.get('odoo_url'))

    def _compute_credential_status(self):
        for store in self:
            store.credential_source = 'Odoo module' if store._module_credential() else 'Server environment'
            store.secret_configured = len(store._secret()) >= 32

    def _require_setup_administrator(self):
        if not self.env.su and not self.env.user.has_group('base.group_system'):
            raise AccessError('Only an Odoo administrator can configure the website connection.')
        self.check_access('write')

    def action_connection_setup(self):
        self.ensure_one()
        self._require_setup_administrator()
        if self.enabled:
            raise UserError('Pause the connection before configuring or rotating its secret.')
        return {'type': 'ir.actions.act_window', 'name': 'Secure connection setup',
                'res_model': 'immortelle.woo.setup', 'view_mode': 'form', 'target': 'new',
                'context': {'default_store_id': self.id}}

    def action_use_current_administrator(self):
        """Explicit paused reassignment; never read or return the paired secret."""
        self.ensure_one()
        self._require_setup_administrator()
        administrator = self.env.user
        if administrator.id == SUPERUSER_ID or not administrator.has_group('base.group_system'):
            raise AccessError('Sign in as the existing Administrator without superuser mode to change the execution user.')
        self._lock()
        if self.enabled:
            raise UserError('Pause the connection before changing its execution user.')
        # Require the entire OLD scope to match first. This action must not repair
        # a copied database, changed host, warehouse, company or revoked secret.
        credential = self._check_module_configuration()
        if not credential:
            raise UserError('Complete secure module setup before reassigning the execution user.')
        if self.user_id == administrator:
            self._readiness()
            return {'type': 'ir.actions.client', 'tag': 'reload'}
        with self.env.cr.savepoint():
            previous = self.user_id
            self.write({'user_id': administrator.id})
            credential.sudo().write({
                'scope': self._module_scope(),
                'configured_by': administrator.id, 'configured_at': fields.Datetime.now(),
            })
            self._readiness()
            self.write({'previous_executor_id': previous.id, 'executor_changed_by': administrator.id,
                        'executor_changed_at': fields.Datetime.now()})
        self.invalidate_recordset(['credential_source', 'secret_configured'])
        return {'type': 'ir.actions.client', 'tag': 'reload'}

    def _configure_in_module(self, shared_secret):
        self.ensure_one()
        self._require_setup_administrator()
        self._lock()
        if self.enabled:
            raise UserError('Pause the connection before configuring or rotating its secret.')
        if not isinstance(shared_secret, str) or not 32 <= len(shared_secret) <= 512 or any(ch.isspace() for ch in shared_secret):
            raise UserError('Use a random shared secret of 32–512 characters without spaces.')
        scope = self._module_scope()
        origin = urlparse(scope['odoo_url'])
        if (origin.scheme != 'https' or not origin.hostname or origin.username or origin.password
                or origin.port not in (None, 443) or origin.path or origin.query or origin.fragment
                or not scope['database_uuid']):
            raise UserError('Odoo must have a valid HTTPS base URL and database identity before setup.')
        self._check_configuration()
        other = self.sudo().search([('id', '!=', self.id)])
        if any(shared_secret == record._secret() for record in other):
            raise UserError('Use a unique secret for each connection.')
        values = {'store_id': self.id, 'scope': scope, 'shared_secret': shared_secret,
                  'configured_by': self.env.uid, 'configured_at': fields.Datetime.now()}
        # The whole setup rolls back if any isolation check fails. No public
        # credential create/write permission is granted, even to the service role.
        with self.env.cr.savepoint():
            credential = self._module_credential()
            if credential:
                credential.sudo().write(values)
            else:
                self.env['immortelle.woo.credential'].sudo().create(values)
            self._check_validation_scope()
        self.invalidate_recordset(['credential_source', 'secret_configured'])


class ConnectionSetup(models.TransientModel):
    _name = 'immortelle.woo.setup'
    _description = 'Administrator website connection setup'
    _allow_sudo_commands = False

    store_id = fields.Many2one('immortelle.woo.store', required=True, readonly=True)
    shared_secret = fields.Char(required=True, copy=False, groups='base.group_system')

    def action_apply(self):
        self.ensure_one()
        self.store_id._configure_in_module(self.shared_secret)
        # Do not retain the entry in the transient record until the vacuum runs.
        self.unlink()
        return {'type': 'ir.actions.act_window_close'}
