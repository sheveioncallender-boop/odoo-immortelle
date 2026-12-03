"""Durable outbound snapshots. Never perform HTTP inside a stock transaction."""
import time
from datetime import timedelta
import requests
from odoo import api, fields, models
from odoo.exceptions import UserError
from ..core import ReviewRequired, signature
from .bridge import QUIET


class Dispatch(models.Model):
    _name = 'immortelle.woo.dispatch'
    _description = 'Website outbound delivery audit'
    _order = 'sequence desc'
    _check_company_auto = True

    store_id = fields.Many2one('immortelle.woo.store', required=True, ondelete='restrict')
    company_id = fields.Many2one(related='store_id.company_id', store=True)
    sequence = fields.Integer(required=True)
    body = fields.Text(required=True, groups='base.group_system,immortelle_woo_bridge.group_bridge_service')
    state = fields.Selection([('pending','Pending'),('done','Acknowledged'),('superseded','Superseded')], default='pending', required=True)
    attempts = fields.Integer(default=0)
    next_attempt = fields.Datetime(default=fields.Datetime.now)
    last_error = fields.Char()
    sent_at = fields.Datetime()
    _sequence_unique = models.Constraint('UNIQUE(store_id, sequence)', 'Snapshot already queued.')

    @api.model
    def _cron_dispatch(self):
        # This method commits individual jobs; call only from the cron worker.
        if not self.env.context.get('cron_id'):
            raise ReviewRequired('Outbound delivery must run from the scheduled worker')
        jobs = self.sudo().search([('state','=','pending'),('next_attempt','<=',fields.Datetime.now()),
                                   ('store_id.enabled','=',True)], order='sequence desc', limit=50)
        for job in jobs:
            self.env.cr.execute('SELECT id FROM immortelle_woo_dispatch WHERE id=%s FOR UPDATE SKIP LOCKED', [job.id])
            if not self.env.cr.fetchone():
                continue
            job.invalidate_recordset()
            if job.state != 'pending':
                continue
            newer = self.sudo().search_count([('store_id','=',job.store_id.id),('sequence','>',job.sequence)])
            if newer:
                job.write({'state':'superseded'})
            else:
                store = job.store_id.with_user(job.store_id.user_id).with_company(job.company_id).with_context(allowed_company_ids=[job.company_id.id], **QUIET)
                store.invalidate_recordset()
                if not store.enabled:
                    continue
                stamp = str(int(time.time()))
                path = '/wp-json/immortelle-bridge/v1/stock'
                body = job.body.encode()
                try:
                    store._check_validation_scope()
                    response = requests.post(store.website_url.rstrip('/') + path, data=body,
                        headers={'Content-Type':'application/json','X-IMB-Time':stamp,
                                 'X-IMB-Signature':signature(store._secret(),'POST',path,stamp,body)},
                        timeout=(4,12), allow_redirects=False)
                    response.raise_for_status()
                    receipt = response.json()
                    if not isinstance(receipt, dict) or type(receipt.get('sequence')) is not int or receipt['sequence'] != job.sequence:
                        raise ReviewRequired('Stock acknowledgement did not match the queued snapshot')
                    job.write({'state':'done','attempts':job.attempts+1,'sent_at':fields.Datetime.now(),'last_error':False})
                    # Only after HTTP completes do we briefly acquire the store row.
                    store._lock()
                    if job.sequence >= store.last_ack_sequence:
                        store.sudo().write({'last_ack_sequence':job.sequence,'last_stock_at':fields.Datetime.now(),'stock_error':False})
                except (requests.RequestException, ValueError, ReviewRequired, UserError) as exc:
                    # Do not persist exception strings containing infrastructure URLs or response bodies.
                    code = type(exc).__name__
                    job.write({'attempts':job.attempts+1,'last_error':code,
                               'next_attempt':fields.Datetime.now()+timedelta(seconds=min(900,60*(job.attempts+1)))})
                    store.sudo().write({'stock_error':'Stock delivery failed: '+code})
            if not self.env['ir.cron']._commit_progress(1):
                return


class EventStore(models.Model):
    _inherit = 'immortelle.woo.store'
    last_ack_sequence = fields.Integer(readonly=True, default=0)
    dispatch_ids = fields.One2many('immortelle.woo.dispatch','store_id')

    @api.model
    def _stock_changed(self, company_ids):
        # No update of the store row here: a POS quant transaction must not invert
        # the store->quant lock order used by inbound website reservations.
        domain = [('enabled','=',True)]
        if company_ids:
            domain.append(('company_id','in',list(company_ids)))
        if self.sudo().search_count(domain,limit=1):
            cron = self.env.ref('immortelle_woo_bridge.cron_website_sync',raise_if_not_found=False)
            if cron:
                # Native Odoo trigger notification is emitted only after commit.
                cron.sudo()._trigger()


class StockQuant(models.Model):
    _inherit = 'stock.quant'

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        if any(v.get('quantity') or v.get('reserved_quantity') for v in vals_list):
            self.env['immortelle.woo.store']._stock_changed(records.company_id.ids)
        return records

    def write(self, vals):
        companies = set(self.company_id.ids)
        result = super().write(vals)
        if {'quantity','reserved_quantity','location_id','product_id','company_id'}.intersection(vals):
            self.env['immortelle.woo.store']._stock_changed(companies | set(self.company_id.ids))
        return result

    def unlink(self):
        companies = set(self.company_id.ids)
        result = super().unlink()
        self.env['immortelle.woo.store']._stock_changed(companies)
        return result


class StockProduct(models.Model):
    _inherit = 'product.product'

    def write(self, vals):
        result = super().write(vals)
        if {'active','sale_ok','is_storable','standard_price','uom_id'}.intersection(vals):
            self.env['immortelle.woo.store']._stock_changed(self.company_id.ids)
        return result


class StockProductTemplate(models.Model):
    _inherit = 'product.template'

    def write(self, vals):
        result = super().write(vals)
        if {'active','sale_ok','is_storable','standard_price','uom_id'}.intersection(vals):
            self.env['immortelle.woo.store']._stock_changed(self.company_id.ids)
        return result
