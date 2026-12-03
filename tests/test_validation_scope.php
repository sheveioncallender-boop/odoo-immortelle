<?php
define('ABSPATH', '/');
define('IMMORTELLE_ODOO_VALIDATION', true);
define('IMMORTELLE_ODOO_STORE_KEY', 'validation_synthetic');
define('IMMORTELLE_WOO_SITE_URL', 'https://staging.example.invalid');
require '/plugin/includes/class-imb-bridge.php';
$count = 0; $options = []; $site = IMMORTELLE_WOO_SITE_URL; $environment = 'staging';
function check($ok, $message) { global $count; if (!$ok) throw new RuntimeException($message); $count++; }
function get_option($key, $fallback = false) { global $options; return $options[$key] ?? $fallback; }
function wp_parse_url($value) { return parse_url($value); }
function home_url($path = '/') { global $site; return $site . '/'; }
function wp_get_environment_type() { global $environment; return $environment; }
function bridge_private($name, ...$args) { return (new ReflectionMethod(IMB_Bridge::class, $name))->invoke(null, ...$args); }
$scope = bridge_private('connection_scope');
check($scope['key'] === 'validation_synthetic' && $scope['validation'] === true, 'Test connection has a distinct explicit identity');
check($scope['site_url'] === IMMORTELLE_WOO_SITE_URL, 'Test connection pins the actual staging origin');
$options = ['imb_settings' => ['enabled' => 1], 'imb_connection_scope' => $scope];
check(bridge_private('enabled'), 'Configured staging mode works without falsely setting production acceptance');
$site = 'https://immortellett.com';
check(!bridge_private('enabled'), 'Copying the staging configuration to live cannot enable it');
check(IMB_Bridge::native_stock(true, null) === false, 'Unsafe clone cannot silently regain independent stock writes');
$site = IMMORTELLE_WOO_SITE_URL; $environment = 'production';
check(!bridge_private('enabled'), 'Staging mode is rejected outside a staging environment');
$environment = 'staging'; $options['imb_connection_scope']['odoo_url'] = 'https://other.example.invalid';
check(!bridge_private('enabled'), 'Existing commissioning cannot redirect to another Odoo target');
class Order {
    public $email = 'synthetic@example.invalid', $customer = 0, $paid = false, $transaction = '';
    public function get_address($kind) { return ['email' => $this->email]; }
    public function get_customer_id() { return $this->customer; }
    public function get_date_paid() { return $this->paid; }
    public function get_transaction_id() { return $this->transaction; }
}
foreach (['email' => 'real@example.com', 'customer' => 10, 'paid' => true, 'transaction' => 'charge'] as $field => $value) {
    $order = new Order(); $order->$field = $value; $blocked = false;
    try { bridge_private('snapshot', $order, 1); }
    catch (RuntimeException $error) { $blocked = str_contains($error->getMessage(), 'unpaid synthetic guest'); }
    check($blocked, 'Staging rejects copied customer/payment evidence before serializing or sending an order: ' . $field);
}
echo json_encode(['passed' => $count, 'php_version' => PHP_VERSION]);
