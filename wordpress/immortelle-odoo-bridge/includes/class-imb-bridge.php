<?php
defined('ABSPATH') || exit;

final class IMB_Bridge {
    const GROUP = 'immortelle-odoo';
    const HOOK = 'imb_send_order';
    const REPAIR = 'imb_repair_queue';
    const URL = 'https://shop.immortellett.com';
    private static array $changed_orders = [];

    public static function install() {
        global $wpdb;
        require_once ABSPATH . 'wp-admin/includes/upgrade.php';
        $table = $wpdb->prefix . 'imb_queue';
        dbDelta("CREATE TABLE $table (
            order_id bigint unsigned NOT NULL,
            generation bigint unsigned NOT NULL DEFAULT 1,
            sent_generation bigint unsigned NOT NULL DEFAULT 0,
            locked_until datetime NULL,
            last_attempt datetime NULL,
            attempts int unsigned NOT NULL DEFAULT 0,
            last_error text NULL,
            sale_reference varchar(100) NULL,
            state varchar(30) NOT NULL DEFAULT 'pending',
            PRIMARY KEY (order_id)
        ) " . $wpdb->get_charset_collate() . ';');
        add_option('imb_settings', ['enabled' => 0, 'cutover_at' => '', 'acceptance' => 0, 'complete_orders' => 0], '', false);
        add_option('imb_stock_sequence', 0, '', false);
        add_option('imb_stock_at', 0, '', false);
        add_option('imb_mapping', [], '', false);
        add_option('imb_bundles', [], '', false);
    }

    public static function boot() {
        add_action('admin_menu', [__CLASS__, 'menu']);
        add_action('admin_post_imb_save', [__CLASS__, 'save']);
        add_action('admin_post_imb_setup', [__CLASS__, 'setup']);
        add_action('admin_post_imb_retry', [__CLASS__, 'retry']);
        add_action('rest_api_init', [__CLASS__, 'routes']);
        add_action('action_scheduler_init', [__CLASS__, 'schedule_repair']);
        add_action(self::REPAIR, [__CLASS__, 'repair']);
        add_action(self::HOOK, [__CLASS__, 'send'], 10, 1);
        add_action('shutdown', [__CLASS__, 'flush_changed_orders']);
        add_action('woocommerce_after_order_object_save', [__CLASS__, 'changed'], 30, 1);
        add_action('woocommerce_order_refunded', [__CLASS__, 'changed'], 30, 1);
        add_action('woocommerce_saved_order_items', [__CLASS__, 'changed'], 30, 1);
        add_action('woocommerce_checkout_order_processed', [__CLASS__, 'checkout'], 30, 3);
        add_action('woocommerce_store_api_checkout_order_processed', [__CLASS__, 'block_checkout'], 30, 1);
        add_action('woocommerce_before_pay_action', [__CLASS__, 'pay_order'], 30, 1);
        add_filter('woocommerce_can_reduce_order_stock', [__CLASS__, 'native_stock'], PHP_INT_MAX, 2);
        add_filter('woocommerce_can_restore_order_stock', [__CLASS__, 'native_stock'], PHP_INT_MAX, 2);
        add_filter('woocommerce_can_restock_refunded_items', [__CLASS__, 'native_stock'], PHP_INT_MAX, 2);
        add_filter('woocommerce_is_purchasable', [__CLASS__, 'purchasable'], PHP_INT_MAX, 2);
        add_filter('woocommerce_variation_is_purchasable', [__CLASS__, 'purchasable'], PHP_INT_MAX, 2);
        add_action('woocommerce_check_cart_items', [__CLASS__, 'cart_check']);
    }

    private static function settings() { return get_option('imb_settings', []); }
    private static function enabled() {
        if (empty(self::settings()['enabled'])) { return false; }
        try { return get_option('imb_connection_scope', []) === self::connection_scope(); }
        catch (Throwable $error) { return false; }
    }
    private static function authoritative() { return !empty(self::settings()['enabled']) || (bool) get_option('imb_commissioned', false); }
    private static function credentials() {
        $value = get_option('imb_private_connection', []);
        return is_array($value) ? $value : [];
    }
    private static function validation_mode() {
        return defined('IMMORTELLE_ODOO_VALIDATION') ? IMMORTELLE_ODOO_VALIDATION === true : !empty(self::credentials()['validation']);
    }
    private static function connection_scope() {
        $validation = self::validation_mode();
        $configuration = self::credentials();
        $key = defined('IMMORTELLE_ODOO_STORE_KEY') ? IMMORTELLE_ODOO_STORE_KEY : ($configuration['key'] ?? 'immortelle');
        $site = defined('IMMORTELLE_WOO_SITE_URL') ? rtrim(IMMORTELLE_WOO_SITE_URL, '/') : ($configuration['site_url'] ?? 'https://immortellett.com');
        if (!is_string($key) || !preg_match('/^[a-z0-9_-]{1,40}$/D', $key) ||
            str_starts_with($key, 'validation_') !== $validation) {
            throw new RuntimeException('Connection key does not match the configured operating mode');
        }
        $parts = wp_parse_url($site);
        if (($parts['scheme'] ?? '') !== 'https' || empty($parts['host']) || isset($parts['user']) || isset($parts['query']) || isset($parts['fragment']) ||
            !empty($parts['path']) || (isset($parts['port']) && $parts['port'] !== 443) || rtrim(home_url('/'), '/') !== $site) {
            throw new RuntimeException('This website does not match its pinned connection address');
        }
        if (($validation && wp_get_environment_type() !== 'staging') || (!$validation && wp_get_environment_type() !== 'production')) {
            throw new RuntimeException('Connection mode does not match the WordPress environment');
        }
        return ['site_url' => $site, 'odoo_url' => self::base_url(), 'key' => $key, 'validation' => $validation];
    }
    private static function base_url() {
        $url = defined('IMMORTELLE_ODOO_BASE_URL') ? rtrim(IMMORTELLE_ODOO_BASE_URL, '/') : self::URL;
        $host = defined('IMMORTELLE_ODOO_ALLOWED_HOST') ? IMMORTELLE_ODOO_ALLOWED_HOST : 'shop.immortellett.com';
        $parts = wp_parse_url($url);
        if (($parts['scheme'] ?? '') !== 'https' || ($parts['host'] ?? '') !== $host || isset($parts['user']) || isset($parts['query']) || isset($parts['fragment']) || !empty($parts['path']) || (isset($parts['port']) && $parts['port'] !== 443)) {
            throw new RuntimeException('Odoo destination is not explicitly allowed');
        }
        return $url;
    }
    private static function secret() {
        return defined('IMMORTELLE_ODOO_SHARED_SECRET') ? (string) IMMORTELLE_ODOO_SHARED_SECRET : (string) (self::credentials()['secret'] ?? '');
    }
    private static function decimal($value) { return wc_format_decimal($value, 6); }
    private static function iso($date) { return $date ? gmdate('Y-m-d\TH:i:s\Z', $date->getTimestamp()) : null; }
    private static function signature($method, $path, $stamp, $body) {
        return hash_hmac('sha256', strtoupper($method) . "\n" . $path . "\n" . $stamp . "\n" . hash('sha256', $body), self::secret());
    }
    private static function managed($order) {
        if (!self::authoritative() || !$order || !$order->get_date_created() || $order instanceof WC_Order_Refund) { return false; }
        $cutover = strtotime((self::settings()['cutover_at'] ?? '') . ' UTC');
        return $cutover && $order->get_date_created()->getTimestamp() >= $cutover;
    }
    public static function native_stock($allowed, $order) {
        // Once activated, even changes to old Woo orders must not change the
        // Odoo-controlled stock cache. Historical fulfilment/returns need review.
        return self::authoritative() ? false : $allowed;
    }

    public static function schedule_repair() {
        if (!as_has_scheduled_action(self::REPAIR, [], self::GROUP)) {
            as_schedule_recurring_action(time() + 60, 60, self::REPAIR, [], self::GROUP, true);
        }
    }
    public static function changed($order) {
        global $wpdb;
        $order = is_numeric($order) ? wc_get_order((int) $order) : $order;
        if (!self::managed($order) || in_array($order->get_status(), ['auto-draft', 'checkout-draft'], true)) { return; }
        $wpdb->query($wpdb->prepare("INSERT INTO {$wpdb->prefix}imb_queue (order_id,generation,state) VALUES (%d,1,'pending')
            ON DUPLICATE KEY UPDATE generation=generation+1,state='pending'", $order->get_id()));
        // Do not let a background worker race an order while checkout is still
        // creating its items or synchronously reserving them before payment.
        self::$changed_orders[(int) $order->get_id()] = true;
    }
    public static function flush_changed_orders() {
        if (!function_exists('as_enqueue_async_action') || !did_action('action_scheduler_init')) { return; }
        foreach (array_keys(self::$changed_orders) as $id) {
            as_enqueue_async_action(self::HOOK, [$id], self::GROUP, true);
        }
        self::$changed_orders = [];
    }
    public static function repair() {
        global $wpdb;
        if (!self::enabled()) { return; }
        $ids = $wpdb->get_col("SELECT order_id FROM {$wpdb->prefix}imb_queue WHERE generation>sent_generation AND
            (locked_until IS NULL OR locked_until<UTC_TIMESTAMP()) AND
            (last_attempt IS NULL OR last_attempt<DATE_SUB(UTC_TIMESTAMP(), INTERVAL 60 SECOND)) ORDER BY order_id LIMIT 50");
        foreach ($ids as $id) { as_enqueue_async_action(self::HOOK, [(int) $id], self::GROUP, true); }
    }

    private static function snapshot($order, $revision) {
        if (self::validation_mode()) {
            $address = $order->get_address('billing');
            if ($order->get_customer_id() || !str_ends_with(strtolower(trim($address['email'] ?? '')), '.invalid') ||
                $order->get_date_paid() || $order->get_transaction_id()) {
                throw new RuntimeException('Validation accepts only unpaid synthetic guest orders with an .invalid email address');
            }
        }
        $lines = [];
        $special = false;
        $metadata = [];
        foreach ($order->get_items() as $id => $item) {
            $children = $item->get_meta('_bundled_items', true);
            $metadata[(int) $id] = ['key' => $item->get_meta('_bundle_cart_key', true),
                'parent' => $item->get_meta('_bundled_by', true), 'children' => $children === '' ? [] : $children];
        }
        $links = IMB_Protocol::bundle_links($metadata);
        foreach ($order->get_items() as $id => $item) {
            $product = $item->get_product();
            $lines[] = [
                'id' => (int) $id, 'product_id' => (int) $item->get_product_id(),
                'variation_id' => (int) $item->get_variation_id(), 'quantity' => self::decimal($item->get_quantity()),
                'subtotal' => self::decimal($item->get_subtotal()), 'subtotal_tax' => self::decimal($item->get_subtotal_tax()),
                'total' => self::decimal($item->get_total()), 'tax' => self::decimal($item->get_total_tax()),
                'label' => mb_substr(wp_strip_all_tags($item->get_name()), 0, 300),
                'type' => $product ? $product->get_type() : 'missing',
                'bundle_parent' => $links[(int) $id]['bundle_parent'],
                'bundle_children' => $links[(int) $id]['bundle_children'],
                'bundled_item_id' => (int) $item->get_meta('_bundled_item_id', true),
                'priced_individually' => $item->get_meta('_bundled_item_priced_individually', true) === 'yes',
            ];
        }
        // Transfer presence flags, never redeemable gift-card codes or arbitrary plugin metadata.
        foreach ($order->get_meta_data() as $meta) {
            $data = $meta->get_data();
            if (preg_match('/ywgc.*applied|gift.?card.*used|acfw.*store.?credit/i', (string) $data['key']) && !empty($data['value'])) { $special = true; }
        }
        $shipping = [];
        foreach ($order->get_items('shipping') as $id => $item) {
            $shipping[] = ['id' => (int) $id, 'method' => $item->get_method_id(), 'instance_id' => (int) $item->get_instance_id(),
                           'label' => mb_substr(wp_strip_all_tags($item->get_name()), 0, 300), 'total' => self::decimal($item->get_total()), 'tax' => self::decimal($item->get_total_tax())];
        }
        $fees = [];
        foreach ($order->get_items('fee') as $id => $item) {
            $fees[] = ['id' => (int) $id, 'label' => mb_substr(wp_strip_all_tags($item->get_name()), 0, 300), 'total' => self::decimal($item->get_total()), 'tax' => self::decimal($item->get_total_tax())];
        }
        $refunds = [];
        foreach ($order->get_refunds() as $refund) {
            $refunds[] = ['id' => $refund->get_id(), 'amount' => self::decimal($refund->get_amount()), 'created_at' => self::iso($refund->get_date_created())];
        }
        $gateway = $order->get_payment_method();
        $captured = (bool) $order->get_date_paid() && (bool) $order->get_transaction_id() && !in_array($gateway, ['cod', 'bacs', 'cheque'], true);
        if (str_starts_with($gateway, 'stripe')) {
            $captured = $captured && in_array($order->get_meta('_stripe_charge_captured', true), ['yes', '1', 1, true], true);
        }
        return ['schema' => 2, 'order_id' => (int) $order->get_id(), 'order_number' => (string) $order->get_order_number(),
                'revision' => (int) $revision, 'created_at' => self::iso($order->get_date_created()), 'status' => $order->get_status(),
                'currency' => $order->get_currency(), 'total' => self::decimal($order->get_total()),
                'tax_total' => self::decimal($order->get_total_tax()), 'discount_total' => self::decimal($order->get_discount_total()),
                'customer_id' => (int) $order->get_customer_id(), 'billing' => $order->get_address('billing'),
                'shipping' => $order->get_address('shipping'), 'customer_note' => mb_substr($order->get_customer_note(), 0, 2000),
                'payment' => ['gateway' => $gateway, 'transaction_id' => $order->get_transaction_id(),
                              'paid_at' => self::iso($order->get_date_paid()), 'captured' => $captured],
                'lines' => $lines, 'shipping_lines' => $shipping, 'fee_lines' => $fees, 'refunds' => $refunds, 'special_tender' => $special];
    }

    public static function send($order_id) {
        global $wpdb;
        $order = wc_get_order((int) $order_id);
        if (!self::managed($order) || !self::enabled()) { return ['reserved' => false]; }
        if (strlen(self::secret()) < 32) { return ['reserved' => false, 'message' => 'Connection secret missing']; }
        $table = $wpdb->prefix . 'imb_queue';
        $locked = $wpdb->query($wpdb->prepare("UPDATE $table SET locked_until=DATE_ADD(UTC_TIMESTAMP(),INTERVAL 90 SECOND),
            last_attempt=UTC_TIMESTAMP(),attempts=attempts+1 WHERE order_id=%d AND (locked_until IS NULL OR locked_until<UTC_TIMESTAMP())", $order_id));
        if (!$locked) { return ['reserved' => false, 'message' => 'Order is being synchronized']; }
        $row = $wpdb->get_row($wpdb->prepare("SELECT * FROM $table WHERE order_id=%d", $order_id));
        try {
            $order = wc_get_order((int) $order_id);
            $body = wp_json_encode(self::snapshot($order, (int) $row->generation), JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
            $current = (int) $wpdb->get_var($wpdb->prepare("SELECT generation FROM $table WHERE order_id=%d", $order_id));
            if ($current !== (int) $row->generation) { throw new RuntimeException('Order changed during synchronization; retry the new revision'); }
            $stamp = (string) time();
            $scope = self::connection_scope();
            $path = '/immortelle_bridge/v1/' . $scope['key'] . '/order';
            $response = wp_remote_post($scope['odoo_url'] . $path, ['timeout' => 20, 'redirection' => 0, 'sslverify' => true,
                'headers' => ['Content-Type' => 'application/json', 'X-IMB-Time' => $stamp,
                              'X-IMB-Signature' => self::signature('POST', $path, $stamp, $body)], 'body' => $body]);
            if (is_wp_error($response)) { throw new RuntimeException('Odoo request failed: ' . $response->get_error_code()); }
            $result = json_decode(wp_remote_retrieve_body($response), true);
            if (wp_remote_retrieve_response_code($response) !== 200 || !is_array($result) || (int) ($result['order_id'] ?? 0) !== (int) $order_id ||
                ($result['revision'] ?? null) !== (int) $row->generation || ($result['result'] ?? '') === 'stale') {
                throw new RuntimeException('Odoo rejected the order: ' . sanitize_text_field($result['message'] ?? 'Check connection status'));
            }
            $current = (int) $wpdb->get_var($wpdb->prepare("SELECT generation FROM $table WHERE order_id=%d", $order_id));
            if ($current !== (int) $row->generation) { throw new RuntimeException('Order changed while Odoo was reserving it; retry the new revision'); }
            $wpdb->query($wpdb->prepare("UPDATE $table SET sent_generation=%d,state=%s,last_error=%s,sale_reference=%s
                WHERE order_id=%d AND generation=%d", $row->generation, $result['state'] ?? 'review',
                mb_substr(sanitize_text_field($result['message'] ?? ''), 0, 1000), sanitize_text_field($result['sale_reference'] ?? ''), $order_id, $row->generation));
            if (!empty($result['reserved']) && function_exists('wc_release_stock_for_order')) { wc_release_stock_for_order($order); }
            return $result;
        } catch (Throwable $error) {
            $wpdb->update($table, ['last_error' => mb_substr($error->getMessage(), 0, 1000), 'state' => 'error'], ['order_id' => $order_id]);
            return ['reserved' => false, 'message' => 'Synchronization needs attention'];
        } finally {
            $wpdb->update($table, ['locked_until' => null], ['order_id' => $order_id]);
        }
    }

    public static function checkout($order_id, $posted_data, $order) {
        if (!self::managed($order)) { return; }
        self::changed($order);
        $result = self::send($order_id);
        if (empty($result['reserved'])) {
            // No gateway charge is initiated by this plugin. Fail before Woo's payment step.
            throw new Exception(__('We could not reserve the full order. Please try again shortly or contact the shop.', 'immortelle-odoo'));
        }
    }
    public static function block_checkout($order) { self::checkout($order->get_id(), [], $order); }
    public static function pay_order($order) {
        if (!self::authoritative()) { return; }
        if (!self::managed($order)) {
            wc_add_notice(__('Please contact the shop to confirm this earlier order before paying.', 'immortelle-odoo'), 'error');
            return;
        }
        // Woo's before-pay hook runs outside its exception handler. Add a notice
        // so its later payment step stops cleanly instead of returning a fatal error.
        try { self::checkout($order->get_id(), [], $order); }
        catch (Exception $error) { wc_add_notice($error->getMessage(), 'error'); }
    }

    private static function mapped($product) {
        $id = $product->get_id();
        $mapping = get_option('imb_mapping', []);
        return !empty($mapping[$id]['approved']);
    }
    public static function purchasable($purchasable, $product) {
        if (!self::authoritative()) { return $purchasable; }
        if (!self::enabled()) { return false; }
        if ($product->is_type('variable')) { return $purchasable; }
        if ($product->is_type('bundle')) {
            $bundles = get_option('imb_bundles', []);
            return $purchasable && !empty($bundles[$product->get_id()]);
        }
        return $purchasable && self::mapped($product) && in_array($product->get_type(), ['simple', 'variation'], true);
    }
    public static function cart_check() {
        if (!self::authoritative() || !WC()->cart) { return; }
        if (!self::enabled()) { wc_add_notice(__('Ordering is temporarily paused while stock is reconciled.', 'immortelle-odoo'), 'error'); return; }
        if (time() - (int) get_option('imb_stock_at', 0) > 180) {
            wc_add_notice(__('Stock is being refreshed. Please try again shortly.', 'immortelle-odoo'), 'error');
            return;
        }
        foreach (WC()->cart->get_cart() as $item) {
            if (!self::purchasable(true, $item['data'])) {
                wc_add_notice(__('An item needs the shop to confirm its stock before checkout.', 'immortelle-odoo'), 'error');
                break;
            }
        }
    }

    public static function routes() {
        register_rest_route('immortelle-bridge/v1', '/stock', ['methods' => 'POST',
            'permission_callback' => [__CLASS__, 'authorize'], 'callback' => [__CLASS__, 'stock']]);
    }
    public static function authorize($request) {
        $body = $request->get_body();
        $stamp = $request->get_header('x-imb-time');
        if (!self::enabled() || strlen(self::secret()) < 32 || strlen($body) > 512000 || !ctype_digit((string) $stamp) || abs(time() - (int) $stamp) > 300) {
            return new WP_Error('imb_unauthorized', 'Unauthorized', ['status' => 401]);
        }
        $expected = self::signature('POST', '/wp-json/immortelle-bridge/v1/stock', $stamp, $body);
        return hash_equals($expected, (string) $request->get_header('x-imb-signature')) ? true : new WP_Error('imb_unauthorized', 'Unauthorized', ['status' => 401]);
    }
    public static function stock($request) {
        global $wpdb;
        $data = $request->get_json_params();
        if (!is_array($data) || array_diff(array_keys($data), ['schema', 'sequence', 'products', 'bundles', 'generated_at']) || ($data['schema'] ?? null) !== 2 || !is_int($data['sequence'] ?? null) || $data['sequence'] <= 0 || !is_array($data['products'] ?? null) || !is_array($data['bundles'] ?? null)) {
            return new WP_Error('imb_invalid', 'Invalid stock envelope', ['status' => 422]);
        }
        $generated = is_string($data['generated_at'] ?? null) ? strtotime($data['generated_at']) : false;
        if (!$generated || abs(time() - $generated) > 180) {
            return new WP_Error('imb_stale', 'A fresh stock snapshot is required', ['status' => 409]);
        }
        $lock_name = 'imb_stock_' . md5($wpdb->prefix);
        if (!$wpdb->get_var($wpdb->prepare('SELECT GET_LOCK(%s, 2)', $lock_name))) {
            return new WP_Error('imb_busy', 'Stock update busy', ['status' => 503]);
        }
        try {
            if ($data['sequence'] <= (int) get_option('imb_stock_sequence', 0)) {
                return ['sequence' => $data['sequence'], 'duplicate' => true];
            }
            $valid = [];
            $mapping = [];
            $bundles = [];
            // Validate the entire batch before touching any product.
            foreach ($data['products'] as $entry) {
                if (!is_array($entry) || array_diff(array_keys($entry), ['product_id', 'variation_id', 'odoo_product_id', 'approved', 'quantity']) ||
                    !is_int($entry['product_id'] ?? null) || $entry['product_id'] <= 0 ||
                    !is_int($entry['variation_id'] ?? null) || $entry['variation_id'] < 0 ||
                    !is_int($entry['odoo_product_id'] ?? null) || $entry['odoo_product_id'] <= 0 ||
                    !is_int($entry['quantity'] ?? null) || $entry['quantity'] < 0 || !is_bool($entry['approved'] ?? null)) {
                    throw new RuntimeException('Invalid stock fields');
                }
                $id = (int) ($entry['variation_id'] ?: $entry['product_id']);
                $product = wc_get_product($id);
                if (!$product || isset($mapping[$id]) || !in_array($product->get_type(), ['simple', 'variation'], true) ||
                    ((int) $entry['variation_id'] && $product->get_parent_id() !== (int) $entry['product_id'])) {
                    throw new RuntimeException('Product identity mismatch');
                }
                $valid[] = [$product, $entry];
                $mapping[$id] = ['approved' => $entry['approved'], 'odoo_id' => (int) $entry['odoo_product_id']];
            }
            foreach ($data['bundles'] as $entry) {
                if (!is_array($entry) || array_diff(array_keys($entry), ['product_id', 'approved', 'quantity']) ||
                    !is_int($entry['product_id'] ?? null) || $entry['product_id'] <= 0 ||
                    !is_bool($entry['approved'] ?? null) || !is_int($entry['quantity'] ?? null) || $entry['quantity'] < 0) {
                    throw new RuntimeException('Invalid bundle availability');
                }
                $product = wc_get_product($entry['product_id']);
                if (!$product || !$product->is_type('bundle') || array_key_exists($product->get_id(), $bundles) || isset($mapping[$product->get_id()])) {
                    throw new RuntimeException('Bundle identity mismatch');
                }
                $valid[] = [$product, $entry];
                $bundles[$product->get_id()] = $entry['approved'];
            }
            $parents = [];
            // A partial database/product-save failure must leave checkout paused
            // until a full retry succeeds, not preserve a misleading fresh clock.
            update_option('imb_stock_at', 0, false);
            foreach ($valid as [$product, $entry]) {
                // Explicit allowlist. No set_name, SKU, pricing, image, description or recipe writes.
                $product->set_manage_stock(true);
                $product->set_backorders('no');
                $product->set_stock_quantity($entry['approved'] ? $entry['quantity'] : 0);
                $product->set_stock_status($entry['approved'] && $entry['quantity'] > 0 ? 'instock' : 'outofstock');
                $product->save();
                wc_delete_product_transients($product->get_id());
                if ($product->get_parent_id()) { $parents[$product->get_parent_id()] = true; }
            }
            foreach (array_keys($parents) as $parent_id) { WC_Product_Variable::sync($parent_id); }
            update_option('imb_mapping', $mapping, false);
            update_option('imb_bundles', $bundles, false);
            update_option('imb_stock_sequence', $data['sequence'], false);
            update_option('imb_stock_at', time(), false);
            return ['sequence' => $data['sequence'], 'updated' => count($valid)];
        } catch (Throwable $error) {
            return new WP_Error('imb_invalid', $error->getMessage(), ['status' => 422]);
        } finally {
            $wpdb->get_var($wpdb->prepare('SELECT RELEASE_LOCK(%s)', $lock_name));
        }
    }

    public static function menu() {
        add_submenu_page('woocommerce', 'Odoo Connection', 'Odoo Connection', 'manage_woocommerce', 'immortelle-odoo', [__CLASS__, 'page']);
    }
    public static function page() {
        if (!current_user_can('manage_woocommerce')) { return; }
        global $wpdb;
        $settings = self::settings();
        echo '<div class="wrap"><h1>Odoo Connection</h1><p>Odoo controls product identity and stock. Website names and marketing content stay in WooCommerce.</p>';
        echo '<p><strong>Draft 0.3.1 — production acceptance remains required.</strong> Parent-priced bundles require explicit composition and packaging approval. Gift cards, special tenders and refunds need further handling. This draft is not ready for full-store activation.</p>';
        echo '<p>Operating mode: ' . (self::validation_mode() ? 'Unpaid synthetic staging validation' : 'Production (acceptance required)') . '.</p>';
        echo '<p>Secret configured: ' . (strlen(self::secret()) >= 32 ? 'Yes' : 'No') . '. Last stock update: ' . esc_html(get_option('imb_stock_at') ? gmdate('Y-m-d H:i:s \U\T\C', get_option('imb_stock_at')) : 'Never') . '.</p>';
        if (current_user_can('manage_options')) {
            $default_key = rtrim(home_url('/'), '/') === 'https://staging4.immortellett.com' ? 'validation_staging4' : 'immortelle';
            echo '<h2>Secure connection setup</h2><p>Enter the same unique random secret used in Odoo. The saved secret is never displayed. Setup leaves synchronization paused.</p>';
            echo '<form method="post" action="' . esc_url(admin_url('admin-post.php')) . '"><input type="hidden" name="action" value="imb_setup">';
            wp_nonce_field('imb_setup');
            echo '<p>Connection key: <input name="connection_key" value="' . esc_attr(self::credentials()['key'] ?? $default_key) . '" required></p>';
            echo '<p>New shared secret: <input type="password" name="shared_secret" value="" autocomplete="new-password" minlength="32" maxlength="512" required></p>';
            submit_button('Save secure configuration');
            echo '</form>';
        }
        echo '<form method="post" action="' . esc_url(admin_url('admin-post.php')) . '"><input type="hidden" name="action" value="imb_save">';
        wp_nonce_field('imb_save');
        echo '<p>Activation boundary (UTC): <input name="cutover_at" value="' . esc_attr($settings['cutover_at'] ?? '') . '" placeholder="YYYY-MM-DD HH:MM:SS"></p>';
        echo '<p><label><input type="checkbox" name="acceptance" value="1" ' . checked(!empty($settings['acceptance']), true, false) . '> Documented staging acceptance passed</label></p>';
        echo '<p><label><input type="checkbox" name="enabled" value="1" ' . checked(!empty($settings['enabled']), true, false) . '> Enable mapped product ordering and stock synchronization</label></p>';
        submit_button('Save connection');
        echo '</form><h2>Order sync queue</h2><table class="widefat"><thead><tr><th>Order ID</th><th>Odoo reference</th><th>Status</th><th>Attempts</th><th>Issue</th></tr></thead><tbody>';
        $rows = $wpdb->get_results("SELECT order_id,sale_reference,state,attempts,last_error FROM {$wpdb->prefix}imb_queue ORDER BY order_id DESC LIMIT 100");
        foreach ($rows as $row) {
            echo '<tr><td>' . esc_html($row->order_id) . '</td><td>' . esc_html($row->sale_reference) . '</td><td>' . esc_html($row->state) . '</td><td>' . esc_html($row->attempts) . '</td><td>' . esc_html($row->last_error) . '</td></tr>';
        }
        echo '</tbody></table><form method="post" action="' . esc_url(admin_url('admin-post.php')) . '"><input type="hidden" name="action" value="imb_retry">';
        wp_nonce_field('imb_retry'); submit_button('Retry reviewed / failed orders'); echo '</form></div>';
    }
    private static function configure_credentials($secret, $key) {
        if (!current_user_can('manage_options')) { throw new RuntimeException('Administrator access required'); }
        if (!empty(self::settings()['enabled'])) { throw new RuntimeException('Pause synchronization before configuring or rotating the secret'); }
        foreach (['IMMORTELLE_ODOO_SHARED_SECRET', 'IMMORTELLE_ODOO_VALIDATION', 'IMMORTELLE_ODOO_STORE_KEY', 'IMMORTELLE_WOO_SITE_URL'] as $constant) {
            if (defined($constant)) { throw new RuntimeException('This connection is managed by host constants; do not mix host and administrator setup'); }
        }
        if (!is_string($secret) || strlen($secret) < 32 || strlen($secret) > 512 || preg_match('/\s/u', $secret)) {
            throw new RuntimeException('Use a random shared secret of 32–512 characters without spaces');
        }
        $site = rtrim(home_url('/'), '/');
        $validation = $site === 'https://staging4.immortellett.com';
        if (!in_array($site, ['https://immortellett.com', 'https://staging4.immortellett.com'], true) ||
            ($validation ? wp_get_environment_type() !== 'staging' : wp_get_environment_type() !== 'production') ||
            self::base_url() !== self::URL) {
            throw new RuntimeException('Administrator setup requires the approved website, Odoo destination and matching environment');
        }
        if (!is_string($key) || !preg_match('/^[a-z0-9_-]{1,40}$/D', $key) || str_starts_with($key, 'validation_') !== $validation) {
            throw new RuntimeException('Connection key does not match this website mode');
        }
        $scope = ['site_url' => $site, 'odoo_url' => self::base_url(), 'key' => $key, 'validation' => $validation];
        $previous = get_option('imb_connection_scope', []);
        if (($previous && $previous !== $scope) || (get_option('imb_commissioned', false) && !$previous)) {
            throw new RuntimeException('The commissioned connection identity cannot be replaced by setup');
        }
        // Not registered for REST exposure, not autoloaded, never echoed. Like
        // other WordPress integration credentials, backups require protection.
        update_option('imb_private_connection', ['site_url' => $site, 'key' => $key, 'validation' => $validation, 'secret' => $secret], false);
    }
    public static function setup() {
        if (!current_user_can('manage_options')) { wp_die('Administrator access required'); }
        check_admin_referer('imb_setup');
        try {
            self::configure_credentials(wp_unslash($_POST['shared_secret'] ?? ''), wp_unslash($_POST['connection_key'] ?? ''));
        } catch (Throwable $error) { wp_die(esc_html($error->getMessage())); }
        wp_safe_redirect(admin_url('admin.php?page=immortelle-odoo')); exit;
    }
    public static function save() {
        if (!current_user_can('manage_options')) { wp_die('Administrator access required'); }
        check_admin_referer('imb_save');
        $old = self::settings();
        $cutover = sanitize_text_field(wp_unslash($_POST['cutover_at'] ?? ''));
        $enabled = !empty($_POST['enabled']);
        if ($enabled) {
            try { $scope = self::connection_scope(); }
            catch (Throwable $error) { wp_die(esc_html($error->getMessage())); }
            $previous = get_option('imb_connection_scope', []);
            if (($previous && $previous !== $scope) || (get_option('imb_commissioned', false) && !$previous)) { wp_die('The original connection identity is permanent. A clone or legacy connection needs separate reviewed commissioning.'); }
            if (strlen(self::secret()) < 32 || (!self::validation_mode() && empty($_POST['acceptance'])) ||
                (self::validation_mode() && !empty($_POST['acceptance'])) ||
                !preg_match('/^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$/', $cutover) || !strtotime($cutover . ' UTC')) {
                wp_die('A secret and valid UTC cutover are required. Production needs acceptance; validation must leave acceptance unchecked.');
            }
        }
        if (self::authoritative() && $cutover !== ($old['cutover_at'] ?? '')) { wp_die('The activation boundary is permanent after first activation. Historical orders need a separate review.'); }
        if ($enabled) { update_option('imb_connection_scope', $scope, false); }
        update_option('imb_settings', ['enabled' => (int) $enabled, 'cutover_at' => $cutover, 'acceptance' => !empty($_POST['acceptance'])], false);
        if ($enabled) { update_option('imb_commissioned', true, false); }
        wp_safe_redirect(admin_url('admin.php?page=immortelle-odoo')); exit;
    }
    public static function retry() {
        if (!current_user_can('manage_woocommerce')) { wp_die('Access denied'); }
        check_admin_referer('imb_retry');
        global $wpdb;
        $ids = $wpdb->get_col("SELECT order_id FROM {$wpdb->prefix}imb_queue WHERE state IN ('error','review') LIMIT 100");
        foreach ($ids as $id) { self::changed((int) $id); }
        wp_safe_redirect(admin_url('admin.php?page=immortelle-odoo')); exit;
    }
}
