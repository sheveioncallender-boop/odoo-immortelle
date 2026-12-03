"""Transport rules, independent of Odoo; no catalog mutation is supported."""
import hashlib
import hmac
import json
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

MAX_BODY = 512_000
STATUSES = {'pending', 'on-hold', 'processing', 'completed', 'cancelled', 'failed', 'refunded'}


class ReviewRequired(ValueError):
    pass


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def signature(secret, method, path, timestamp, body):
    digest = hashlib.sha256(body).hexdigest()
    message = '\n'.join((method.upper(), path, str(timestamp), digest))
    return hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest()


def verify_signature(secret, method, path, timestamp, body, supplied, now):
    if not secret or len(secret) < 32 or len(body) > MAX_BODY or not isinstance(supplied, str) or not re.fullmatch(r'[0-9a-f]{64}', supplied):
        return False
    try:
        if abs(int(now) - int(timestamp)) > 300:
            return False
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(signature(secret, method, path, timestamp, body), str(supplied))


def money(value):
    # JSON decimal strings only: avoid float representation drift and NaN/Infinity.
    if not isinstance(value, str) or not re.fullmatch(r'-?\d{1,12}(\.\d{1,6})?', value):
        raise ReviewRequired('Invalid decimal amount')
    try:
        result = Decimal(value)
    except InvalidOperation as exc:
        raise ReviewRequired('Invalid amount') from exc
    return result


def utc(value):
    try:
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if dt.tzinfo is None:
            raise ValueError('timezone missing')
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    except (ValueError, AttributeError) as exc:
        raise ReviewRequired('Timestamp must have a timezone') from exc


def positive_int(value, label):
    if type(value) is not int or value <= 0 or value > 2**31 - 1:
        raise ReviewRequired('Invalid ' + label)
    return value


def zero_or_id(value, label):
    if type(value) is not int or value < 0 or value > 2**31 - 1:
        raise ReviewRequired('Invalid ' + label)
    return value


def shape(value, allowed, required, label):
    if not isinstance(value, dict) or set(value) - allowed or required - set(value):
        raise ReviewRequired('Invalid ' + label + ' fields')


def bounded_text(value, maximum, label):
    if not isinstance(value, str) or len(value) > maximum or '\x00' in value:
        raise ReviewRequired('Invalid ' + label)


def collection(value, maximum, label):
    if not isinstance(value, list) or len(value) > maximum:
        raise ReviewRequired('Invalid ' + label)
    return value


def validate_order(payload):
    allowed = {'schema', 'order_id', 'order_number', 'revision', 'created_at', 'status',
               'currency', 'total', 'tax_total', 'discount_total', 'payment', 'billing',
               'shipping', 'customer_id', 'lines', 'shipping_lines', 'fee_lines', 'refunds',
               'special_tender', 'customer_note'}
    shape(payload, allowed, allowed - {'customer_note'}, 'order; catalog writes are forbidden')
    if type(payload.get('schema')) is not int or payload.get('schema') != 2:
        raise ReviewRequired('Unsupported schema')
    for key in ('order_id', 'revision'):
        positive_int(payload.get(key), key)
    zero_or_id(payload['customer_id'], 'customer ID')
    bounded_text(payload['order_number'], 80, 'order number')
    bounded_text(payload.get('customer_note', ''), 2000, 'customer note')
    if type(payload['special_tender']) is not bool:
        raise ReviewRequired('Invalid special tender flag')
    if not isinstance(payload.get('status'), str) or payload.get('status') not in STATUSES:
        raise ReviewRequired('Unsupported order status')
    if payload.get('currency') not in ('TTD', 'USD'):
        raise ReviewRequired('Currency requires an approved accounting configuration')
    utc(payload.get('created_at'))
    payment = payload['payment']
    payment_keys = {'gateway', 'transaction_id', 'paid_at', 'captured'}
    shape(payment, payment_keys, payment_keys, 'payment')
    bounded_text(payment['gateway'], 100, 'payment gateway')
    bounded_text(payment['transaction_id'], 200, 'transaction reference')
    if type(payment['captured']) is not bool:
        raise ReviewRequired('Invalid capture flag')
    if payment['paid_at'] is not None:
        utc(payment['paid_at'])
    if payment['captured'] and (not payment['transaction_id'] or not payment['paid_at']):
        raise ReviewRequired('Captured payment requires a transaction reference and paid date')
    lines = collection(payload['lines'], 200, 'order lines')
    if not 1 <= len(lines) <= 200:
        raise ReviewRequired('Order must have 1 to 200 items')
    seen = set()
    amount = Decimal(0)
    taxes = Decimal(0)
    line_fields = {'id', 'product_id', 'variation_id', 'quantity', 'subtotal', 'subtotal_tax',
                   'total', 'tax', 'label', 'type', 'bundle_parent', 'bundle_children',
                   'bundled_item_id', 'priced_individually'}
    for line in lines:
        shape(line, line_fields, line_fields, 'item')
        line_id = positive_int(line.get('id'), 'line ID')
        if line_id in seen:
            raise ReviewRequired('Duplicate line ID')
        seen.add(line_id)
        positive_int(line.get('product_id'), 'product ID')
        zero_or_id(line['variation_id'], 'variation ID')
        zero_or_id(line['bundle_parent'], 'bundle parent ID')
        zero_or_id(line['bundled_item_id'], 'bundled slot ID')
        if type(line['priced_individually']) is not bool:
            raise ReviewRequired('Invalid bundle pricing flag')
        bounded_text(line['label'], 300, 'item label')
        bounded_text(line['type'], 60, 'item type')
        children = collection(line['bundle_children'], 200, 'bundle children')
        for child in children:
            positive_int(child, 'bundle child ID')
        if len(children) != len(set(children)) or line_id in children or line['bundle_parent'] == line_id:
            raise ReviewRequired('Invalid bundle relationship')
        qty = money(line.get('quantity'))
        if qty <= 0 or qty != qty.to_integral() or qty > 10000:
            raise ReviewRequired('Website quantity must be a positive whole sale unit')
        for key in ('subtotal', 'subtotal_tax', 'total', 'tax'):
            if money(line.get(key)) < 0:
                raise ReviewRequired('Negative item amounts require a refund workflow')
        if money(line['total']) > money(line['subtotal']):
            raise ReviewRequired('Item total exceeds its pre-discount subtotal')
        amount += money(line['total']) + money(line['tax'])
        taxes += money(line['tax'])
    for kind in ('shipping_lines', 'fee_lines'):
        extra_fields = {'id', 'label', 'total', 'tax'} | ({'method', 'instance_id'} if kind == 'shipping_lines' else set())
        for line in collection(payload[kind], 100, kind):
            shape(line, extra_fields, extra_fields, kind)
            line_id = positive_int(line['id'], 'charge line ID')
            if line_id in seen:
                raise ReviewRequired('Duplicate line ID')
            seen.add(line_id)
            bounded_text(line['label'], 300, 'charge label')
            if kind == 'shipping_lines':
                bounded_text(line['method'], 100, 'shipping method')
                zero_or_id(line['instance_id'], 'shipping instance ID')
            for key in ('total', 'tax'):
                val = money(line.get(key))
                if val < 0:
                    raise ReviewRequired('Negative fees / credit tenders need accounting review')
                amount += val
            taxes += money(line['tax'])
    for key in ('total', 'tax_total', 'discount_total'):
        if money(payload[key]) < 0:
            raise ReviewRequired('Negative order totals are not supported')
    if amount.quantize(Decimal('.01')) != money(payload['total']).quantize(Decimal('.01')):
        raise ReviewRequired('Order lines do not reconcile to checkout total')
    if taxes.quantize(Decimal('.01')) != money(payload['tax_total']).quantize(Decimal('.01')):
        raise ReviewRequired('Order tax totals do not reconcile')
    seen_refunds = set()
    for refund in collection(payload['refunds'], 200, 'refunds'):
        shape(refund, {'id', 'amount', 'created_at'}, {'id', 'amount', 'created_at'}, 'refund')
        refund_id = positive_int(refund['id'], 'refund ID')
        if refund_id in seen_refunds or money(refund['amount']) < 0:
            raise ReviewRequired('Invalid refund')
        seen_refunds.add(refund_id)
        utc(refund['created_at'])
    for part in ('billing', 'shipping'):
        address = payload.get(part, {})
        allowed_address = {'first_name', 'last_name', 'company', 'address_1', 'address_2',
                           'city', 'state', 'postcode', 'country', 'email', 'phone'}
        if not isinstance(address, dict) or set(address) - allowed_address:
            raise ReviewRequired('Unsupported address fields')
        if any(not isinstance(v, str) or len(v) > 500 for v in address.values()):
            raise ReviewRequired('Invalid address text')
        for value in address.values():
            bounded_text(value, 500, 'address text')
    return payload


def commercial_fingerprint(payload):
    # Revision, status and capture updates cannot change a confirmed contract.
    keys = ('currency', 'total', 'tax_total', 'discount_total', 'billing', 'shipping',
            'customer_id', 'lines', 'shipping_lines', 'fee_lines', 'special_tender')
    data = {key: payload.get(key) for key in keys}
    # Display labels are informational, never product identity or mutable product fields.
    data['lines'] = [{k: v for k, v in line.items() if k != 'label'} for line in data['lines']]
    return hashlib.sha256(canonical(data).encode()).hexdigest()


def revision_action(old_revision, old_hash, new_revision, new_hash):
    if new_revision < old_revision:
        return 'stale'
    if new_revision == old_revision:
        if old_hash != new_hash:
            raise ReviewRequired('Revision reused with different content')
        return 'duplicate'
    return 'apply'


def allocate_minor(total, weights):
    """Largest-remainder allocation; exact cents, deterministic tie breaking."""
    raw_cents = money(total) * 100
    if raw_cents != raw_cents.to_integral():
        raise ReviewRequired('Bundle total must be an exact number of currency cents')
    cents = int(raw_cents)
    amounts = [money(str(w)) for w in weights]
    if cents < 0 or not amounts or any(w <= 0 for w in amounts):
        raise ReviewRequired('Bundle allocation requires positive reference prices')
    raw = [Decimal(cents) * w / sum(amounts) for w in amounts]
    rounded = [int(v) for v in raw]
    for index in sorted(range(len(raw)), key=lambda i: (raw[i] - rounded[i], -i), reverse=True)[:cents - sum(rounded)]:
        rounded[index] += 1
    return [Decimal(v) / 100 for v in rounded]


def plan_order_items(lines, policies):
    """Resolve complete bundle graphs, then allocate parent-price totals once.

    Policies are local approved configuration, never supplied by WooCommerce.
    Bundled item IDs identify slots, even when a product occurs twice in a bundle.
    Only parent-priced bundles are implemented here; mixed pricing needs a
    separately reviewed policy. Packaging is supplied by the Odoo adapter.
    """
    by_id = {line['id']: line for line in lines}
    if len(by_id) != len(lines):
        raise ReviewRequired('Duplicate order item ID')
    claimed = set()
    result = []
    for parent in lines:
        if parent['bundle_parent']:
            continue
        if parent['type'] != 'bundle':
            if parent['bundle_children'] or parent['bundled_item_id'] or parent['type'] not in ('simple', 'variation'):
                raise ReviewRequired('Unsupported product or invalid bundle structure')
            result.append({'parent': None, 'items': [(parent, money(parent['total']) + money(parent['tax']))]})
            claimed.add(parent['id'])
            continue
        policy = policies.get(parent['product_id'])
        if not policy or parent['variation_id'] or parent['bundled_item_id'] or not parent['bundle_children']:
            raise ReviewRequired('Bundle configuration is not approved')
        if len(parent['bundle_children']) != len(set(parent['bundle_children'])):
            raise ReviewRequired('A bundle child is repeated')
        children = []
        seen_slots = set()
        weights = []
        for child_id in parent['bundle_children']:
            child = by_id.get(child_id)
            if not child or child_id in claimed or child['bundle_parent'] != parent['id']:
                raise ReviewRequired('Bundle parent/child links do not reconcile')
            if child['type'] not in ('simple', 'variation') or child['bundle_children']:
                raise ReviewRequired('Nested bundles and non-physical bundle items require review')
            slot_id = child['bundled_item_id']
            slot = policy['slots'].get(slot_id)
            if not slot or slot_id in seen_slots:
                raise ReviewRequired('Unexpected or repeated bundle slot')
            seen_slots.add(slot_id)
            identity = (child['product_id'], child['variation_id'])
            if identity not in slot['identities']:
                raise ReviewRequired('Selected bundle variant is not approved for this slot')
            per_bundle = money(child['quantity']) / money(parent['quantity'])
            if per_bundle != per_bundle.to_integral() or not slot['min'] <= per_bundle <= slot['max']:
                raise ReviewRequired('Bundle component quantity does not match its approved recipe')
            if child['priced_individually'] or money(child['total']) or money(child['tax']):
                raise ReviewRequired('This bundle requires parent-only pricing; mixed prices need review')
            weight = policy['weights'].get(identity)
            if weight is None:
                raise ReviewRequired('Bundle reference prices need approval')
            weights.append(money(str(weight)) * money(child['quantity']))
            children.append(child)
            claimed.add(child_id)
        if any(slot['min'] > 0 and slot_id not in seen_slots for slot_id, slot in policy['slots'].items()):
            raise ReviewRequired('A required bundle component is missing')
        total = money(parent['total']) + money(parent['tax'])
        allocations = allocate_minor(str(total), weights)
        result.append({'parent': parent, 'items': list(zip(children, allocations))})
        claimed.add(parent['id'])
    if claimed != set(by_id):
        raise ReviewRequired('An orphan bundle item has no valid parent')
    return result
