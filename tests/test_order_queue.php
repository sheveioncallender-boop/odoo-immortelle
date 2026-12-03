<?php
// Handler-level transport tests. The Woo object/database/HTTP boundaries are doubles.
define('ABSPATH', '/');
define('IMMORTELLE_ODOO_SHARED_SECRET', str_repeat('synthetic-only-', 4));
require '/plugin/includes/class-imb-protocol.php';
require '/plugin/includes/class-imb-bridge.php';
$count = 0;
function check($ok, $message) { global $count; if (!$ok) throw new RuntimeException($message); $count++; }
class WP_Error { public function get_error_code() { return 'synthetic_timeout'; } }
class WC_Order_Refund {}
class Product { public function get_type() { return 'simple'; } }
class Item {
    public function get_product() { return new Product(); }
    public function get_product_id() { return 101; }
    public function get_variation_id() { return 0; }
    public function get_quantity() { return 1; }
    public function get_subtotal() { return 112.5; }
    public function get_subtotal_tax() { return 0; }
    public function get_total() { return 112.5; }
    public function get_total_tax() { return 0; }
    public function get_name() { return 'Website marketing title'; }
    public function get_meta($key, $single) { return ''; }
}
class Meta { public function get_data() { return ['key' => '_ywgc_applied_gift_cards', 'value' => ['SYNTHETIC-NONREDEEMABLE' => 5]]; } }
class Order {
    public $gateway = 'stripe', $captured = 'yes', $paid = true, $special = false;
    public function get_id() { return 501; }
    public function get_order_number() { return 'SYNTHETIC-501'; }
    public function get_date_created() { return new DateTimeImmutable('2026-12-02T12:00:00Z'); }
    public function get_date_paid() { return $this->paid ? new DateTimeImmutable('2026-12-02T12:01:00Z') : null; }
    public function get_status() { return $this->paid ? 'processing' : 'pending'; }
    public function get_payment_method() { return $this->gateway; }
    public function get_transaction_id() { return $this->paid ? 'synthetic_capture_501' : ''; }
    public function get_currency() { return 'TTD'; }
    public function get_total() { return 112.5; }
    public function get_total_tax() { return 0; }
    public function get_discount_total() { return 0; }
    public function get_customer_id() { return 0; }
    public function get_customer_note() { return 'Synthetic queue test'; }
    public function get_address($type) { return ['country' => 'TT', 'email' => 'synthetic@example.invalid']; }
    public function get_meta($key, $single) { return $key === '_stripe_charge_captured' ? $this->captured : ''; }
    public function get_meta_data() { return $this->special ? [new Meta()] : []; }
    public function get_items($kind = 'line_item') { return $kind === 'line_item' ? [1 => new Item()] : []; }
    public function get_refunds() { return []; }
}
class WPDB {
    public $prefix = 'synthetic_', $locked = false, $generation = 7, $sent = 0, $released = false, $state = 'pending';
    public function prepare($query, ...$args) { return ['sql' => $query, 'args' => $args]; }
    public function query($prepared) {
        $query = $prepared['sql'];
        if (str_contains($query, 'SET locked_until=')) { return $this->locked ? 0 : 1; }
        if (str_contains($query, 'SET sent_generation=')) {
            $this->sent = $prepared['args'][0]; $this->state = $prepared['args'][1];
        }
        return 1;
    }
    public function get_row($query) { return (object) ['generation' => $this->generation]; }
    public function get_var($query) { return $this->generation; }
    public function update($table, $values, $where) {
        if (array_key_exists('locked_until', $values)) $this->released = $values['locked_until'] === null;
        if (isset($values['state'])) $this->state = $values['state'];
    }
}
function get_option($key, $fallback = false) { global $options; return $options[$key] ?? $fallback; }
function home_url($path = '/') { global $site_url; return ($site_url ?? 'https://immortellett.com') . '/'; }
function wp_get_environment_type() { global $environment; return $environment ?? 'production'; }
function synthetic_scope() { return ['site_url' => 'https://immortellett.com', 'odoo_url' => 'https://shop.immortellett.com', 'key' => 'immortelle', 'validation' => false]; }
function wc_get_order($id) { global $order; return $order; }
function wc_format_decimal($value, $digits) { return number_format((float) $value, $digits, '.', ''); }
function wp_strip_all_tags($value) { return strip_tags($value); }
function wp_parse_url($value) { return parse_url($value); }
function wp_json_encode($value, $flags) { return json_encode($value, $flags); }
function sanitize_text_field($value) { return strip_tags($value); }
function is_wp_error($value) { return $value instanceof WP_Error; }
function wp_remote_retrieve_body($response) { return json_encode($response['body']); }
function wp_remote_retrieve_response_code($response) { return $response['status']; }
function wc_release_stock_for_order($order) { global $released_stock; $released_stock++; }
function wp_remote_post($url, $args) {
    global $calls, $reply, $wpdb, $change_during_request;
    $calls[] = [$url, $args];
    if ($change_during_request) $wpdb->generation++;
    return $reply;
}
function reset_case() {
    global $order, $wpdb, $options, $reply, $calls, $released_stock, $change_during_request;
    $order = new Order(); $wpdb = new WPDB(); $calls = []; $released_stock = 0; $change_during_request = false;
    $options = ['imb_settings' => ['enabled' => 1, 'cutover_at' => '2026-12-01 00:00:00'], 'imb_connection_scope' => synthetic_scope()];
    $reply = ['status' => 200, 'body' => ['result' => 'applied', 'order_id' => 501, 'revision' => 7,
              'state' => 'ready', 'reserved' => true, 'sale_reference' => 'SYNTHETIC-SO', 'message' => '']];
}
reset_case(); $result = IMB_Bridge::send(501);
check($result['reserved'] && $wpdb->sent === 7 && $wpdb->released, 'Successful reservation acknowledges exactly one generation and unlocks');
check($released_stock === 1, 'Woo temporary hold released only after Odoo reservation acknowledgement');
[$url, $args] = $calls[0];
check($url === 'https://shop.immortellett.com/immortelle_bridge/v1/immortelle/order' && $args['redirection'] === 0 && $args['sslverify'], 'Only the pinned HTTPS endpoint is used without redirects');
$expected = hash_hmac('sha256', "POST\n/immortelle_bridge/v1/immortelle/order\n" . $args['headers']['X-IMB-Time'] . "\n" . hash('sha256', $args['body']), IMMORTELLE_ODOO_SHARED_SECRET);
check(hash_equals($expected, $args['headers']['X-IMB-Signature']), 'Signature authenticates the exact JSON body and route');
$payload = json_decode($args['body'], true);
check($payload['payment']['captured'] === true && $payload['lines'][0]['product_id'] === 101 && $payload['lines'][0]['label'] === 'Website marketing title', 'Capture evidence and product identity are distinct from marketing name');
reset_case(); $order->captured = 'no'; IMB_Bridge::send(501);
check(json_decode($calls[0][1]['body'], true)['payment']['captured'] === false, 'Stripe authorization without capture is not an accounting receipt');
reset_case(); $order->gateway = 'cod'; IMB_Bridge::send(501);
check(json_decode($calls[0][1]['body'], true)['payment']['captured'] === false, 'Offline marked-paid status does not fabricate gateway money');
reset_case(); $order->special = true; IMB_Bridge::send(501);
check(json_decode($calls[0][1]['body'], true)['special_tender'] === true && !str_contains($calls[0][1]['body'], 'SYNTHETIC-NONREDEEMABLE'), 'Gift-card presence is sent without redeemable codes');
reset_case(); $wpdb->locked = true; $result = IMB_Bridge::send(501);
check(!$result['reserved'] && !$calls && !$wpdb->released, 'Competing worker cannot send or release another worker lease');
reset_case(); $reply = new WP_Error(); $result = IMB_Bridge::send(501);
check(!$result['reserved'] && $wpdb->sent === 0 && $wpdb->released && !$released_stock, 'Uncertain HTTP result remains retryable and preserves Woo hold');
reset_case(); $reply['body']['revision'] = 6; $result = IMB_Bridge::send(501);
check(!$result['reserved'] && $wpdb->sent === 0 && !$released_stock, 'Old acknowledgement cannot approve current checkout');
reset_case(); $reply['body']['order_id'] = 502; $result = IMB_Bridge::send(501);
check(!$result['reserved'] && $wpdb->sent === 0, 'Another order acknowledgement cannot approve checkout');
reset_case(); $reply['body']['result'] = 'stale'; $result = IMB_Bridge::send(501);
check(!$result['reserved'] && $wpdb->sent === 0, 'Stale revision response requires reconciliation');
reset_case(); $change_during_request = true; $result = IMB_Bridge::send(501);
check(!$result['reserved'] && $wpdb->sent === 0 && !$released_stock, 'Order edited during HTTP cannot pay using obsolete reservation');
reset_case(); $reply['body']['state'] = 'review'; $reply['body']['reserved'] = false; $result = IMB_Bridge::send(501);
check(!$result['reserved'] && $wpdb->state === 'review' && $wpdb->sent === 7 && !$released_stock, 'Received for review is distinct from reserved and cannot pass payment gate');
reset_case(); $options['imb_settings']['enabled'] = 0; $result = IMB_Bridge::send(501);
check(!$result['reserved'] && !$calls && !$wpdb->released, 'Disabled draft never makes an HTTP request');
reset_case(); $site_url = 'https://staging4.immortellett.com'; $result = IMB_Bridge::send(501);
check(!$result['reserved'] && !$calls, 'A cloned production connection cannot send from a different website');
check(IMB_Bridge::native_stock(true, null) === false, 'A misconfigured commissioned connection never falls back to independent Woo stock');
$site_url = 'https://immortellett.com';
reset_case(); $options['imb_connection_scope']['key'] = 'validation_test'; $result = IMB_Bridge::send(501);
check(!$result['reserved'] && !$calls, 'Changed store identity cannot reuse an existing import stream');
reset_case(); unset($options['imb_connection_scope']); $result = IMB_Bridge::send(501);
check(!$result['reserved'] && !$calls, 'Unpinned legacy configuration cannot send automatically');
reset_case(); $environment = 'staging'; $result = IMB_Bridge::send(501);
check(!$result['reserved'] && !$calls, 'Production connection cannot run in a staging environment');
$environment = 'production';
echo json_encode(['passed' => $count, 'php_version' => PHP_VERSION]);
