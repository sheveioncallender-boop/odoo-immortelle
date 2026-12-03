import json
import time

from odoo import http
from odoo.http import request
from odoo.exceptions import UserError, ValidationError
from ..core import MAX_BODY, ReviewRequired, verify_signature
from ..models.bridge import QUIET


class BridgeController(http.Controller):
    @http.route('/immortelle_bridge/v1/<string:key>/order', type='http', auth='public',
                methods=['POST'], csrf=False, save_session=False)
    def order(self, key, **kwargs):
        # A single narrow authenticated operation; no arbitrary model, domain, fields or method.
        raw = request.httprequest.get_data(cache=False)
        headers = request.httprequest.headers
        store = request.env['immortelle.woo.store'].sudo().search([('key', '=', key), ('active', '=', True)], limit=1)
        if len(raw) > MAX_BODY:
            return request.make_json_response({'error': 'payload_too_large'}, status=413)
        if not store or not store._request_origin_allowed(request.httprequest.host_url) or not verify_signature(store._secret(), 'POST', request.httprequest.path,
                                             headers.get('X-IMB-Time'), raw, headers.get('X-IMB-Signature'), time.time()):
            return request.make_json_response({'error': 'unauthorized'}, status=401)
        try:
            payload = json.loads(raw)
            scoped = store.with_user(store.user_id).with_company(store.company_id).with_context(allowed_company_ids=[store.company_id.id], **QUIET)
            result = scoped._accept(payload)
            return request.make_json_response(result, headers=[('Cache-Control', 'no-store')])
        except (ReviewRequired, ValueError, TypeError, UserError, ValidationError) as exc:
            return request.make_json_response({'error': 'review_required', 'message': str(exc)[:300]}, status=422)
