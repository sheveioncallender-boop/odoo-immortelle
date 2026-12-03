<?php
define('ABSPATH', '/');
require '/plugin/includes/class-imb-bridge.php';
$count = 0; $options = []; $site = 'https://staging4.immortellett.com'; $environment = 'staging'; $administrator = true; $nonce_ok = true;
function check($ok, $message) { global $count; if (!$ok) throw new RuntimeException($message); $count++; }
function get_option($key, $fallback = false) { global $options; return $options[$key] ?? $fallback; }
function update_option($key, $value, $autoload = false) { global $options, $autoload_values; $options[$key] = $value; $autoload_values[$key] = $autoload; }
function current_user_can($permission) { global $administrator; return $permission === 'manage_options' ? $administrator : true; }
function home_url($path = '/') { global $site; return $site . '/'; }
function wp_get_environment_type() { global $environment; return $environment; }
function wp_parse_url($value) { return parse_url($value); }
function wp_die($message) { throw new RuntimeException($message); }
function check_admin_referer($action) { global $nonce_ok; if (!$nonce_ok) wp_die('Invalid nonce'); }
function wp_unslash($value) { return $value; }
function esc_html($value) { return htmlspecialchars((string) $value); }
function esc_attr($value) { return esc_html($value); }
function esc_url($value) { return $value; }
function admin_url($value) { return '/wp-admin/' . $value; }
function wp_nonce_field($value) { echo '<input name="nonce" value="synthetic">'; }
function submit_button($text) { echo '<button>' . esc_html($text) . '</button>'; }
function checked($value, $expected, $echo) { return $value === $expected ? 'checked' : ''; }
function bridge_private($name, ...$args) { return (new ReflectionMethod(IMB_Bridge::class, $name))->invoke(null, ...$args); }
function blocked($callable) { try { $callable(); return false; } catch (RuntimeException $error) { return true; } }
class WPDB { public $prefix = 'synthetic_'; public function get_results($query) { return []; } }
$wpdb = new WPDB();
$secret = 'synthetic-admin-only-' . str_repeat('k', 48);
$configure = fn($value = null, $key = 'validation_staging4') => bridge_private('configure_credentials', $value ?? $secret, $key);
$administrator = false;
check(blocked($configure) && !$options, 'Shop manager cannot configure private connection');
$administrator = true; $options['imb_settings'] = ['enabled' => 1];
check(blocked($configure) && !isset($options['imb_private_connection']), 'Must pause before setup or rotation');
$options['imb_settings'] = ['enabled' => 0, 'cutover_at' => '2026-12-02 00:00:00'];
foreach (['short', str_repeat(' ', 48), str_repeat('s', 513), ['invalid']] as $bad) {
    check(blocked(fn() => $configure($bad)), 'Malformed secret is rejected without persistence');
}
check(blocked(fn() => $configure($secret, 'immortelle')), 'Staging cannot use production key');
$environment = 'production';
check(blocked($configure), 'Staging requires staging environment');
$environment = 'staging'; $site = 'https://unknown.example.invalid';
check(blocked($configure), 'Administrator setup cannot choose arbitrary host');
$site = 'https://staging4.immortellett.com';
$configure();
$scope = bridge_private('connection_scope');
check($scope['validation'] && $scope['key'] === 'validation_staging4', 'Administrator setup derives isolated staging mode');
check(bridge_private('secret') === $secret && $autoload_values['imb_private_connection'] === false, 'Secret is saved separately without autoload');
check($options['imb_settings']['enabled'] === 0 && !isset($options['imb_commissioned']), 'Setup does not enable or commission synchronization');
ob_start(); IMB_Bridge::page(); $html = ob_get_clean();
check(!str_contains($html, $secret) && str_contains($html, 'name="shared_secret" value=""'), 'Settings page never echoes existing secret');
$before = $options; $nonce_ok = false;
check(blocked(fn() => IMB_Bridge::setup()) && $options === $before, 'Invalid CSRF nonce prevents mutation');
$nonce_ok = true;
$options['imb_connection_scope'] = $scope; $options['imb_commissioned'] = true;
check(blocked(fn() => $configure($secret, 'validation_changed')), 'Commissioned connection key cannot be replaced');
$configure('synthetic-replacement-' . str_repeat('r', 48));
check($options['imb_connection_scope'] === $scope && $options['imb_settings']['cutover_at'] === '2026-12-02 00:00:00', 'Paused secret rotation preserves identity and activation boundary');
$options['imb_settings']['enabled'] = 1;
check(bridge_private('enabled'), 'Configured staging scope passes identity check');
$site = 'https://immortellett.com'; $environment = 'production';
check(!bridge_private('enabled'), 'Copy to live cannot activate staging configuration');
check(IMB_Bridge::native_stock(true, null) === false, 'Clone mismatch does not enable independent Woo stock');
$options = []; $configure($secret, 'immortelle');
check(!bridge_private('validation_mode') && empty($options['imb_settings']['acceptance']) && empty($options['imb_settings']['enabled']), 'Production setup does not claim acceptance or activate orders');
define('IMMORTELLE_ODOO_SHARED_SECRET', str_repeat('h', 48));
check(blocked(fn() => $configure($secret, 'immortelle')), 'Host-managed credentials cannot be silently replaced through settings');
echo json_encode(['passed' => $count, 'php_version' => PHP_VERSION]);
