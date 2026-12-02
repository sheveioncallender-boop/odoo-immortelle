<?php
/**
 * Plugin Name: Immortelle Odoo Bridge
 * Description: Odoo-owned variant mapping and inventory with auditable website order reservations.
 * Version: 0.2.0
 * Requires PHP: 8.1
 * Requires Plugins: woocommerce
 * License: GPL-2.0-or-later
 */
defined('ABSPATH') || exit;
require_once __DIR__ . '/includes/class-imb-bridge.php';
require_once __DIR__ . '/includes/class-imb-protocol.php';
register_activation_hook(__FILE__, ['IMB_Bridge', 'install']);
add_action('plugins_loaded', static function () {
    if (class_exists('WooCommerce')) {
        IMB_Bridge::boot();
    }
});
add_action('before_woocommerce_init', static function () {
    if (class_exists('Automattic\WooCommerce\Utilities\FeaturesUtil')) {
        // Current store uses legacy order storage. Do not claim HPOS acceptance before staging proves it.
        Automattic\WooCommerce\Utilities\FeaturesUtil::declare_compatibility('custom_order_tables', __FILE__, false);
    }
});
