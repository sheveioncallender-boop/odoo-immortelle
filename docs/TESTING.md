# Acceptance status

This is an unfinished implementation. Local tests are useful evidence, not an end-to-end acceptance certificate.

## Established before this repository import

- 32 Python protocol/bundle tests passed.
- Three plugin PHP files parsed as PHP 8.3; 34 PHP runtime assertions passed in the official PHP-WASM runtime.
- WordPress staging installation and activation succeeded with connection synchronization disabled, no secret configured, no stock snapshot and an empty queue.
- Separate staging isolation checks passed; that guard is not part of the production connector.

## Required next checks

1. Install/upgrade the module in Odoo 19 and verify model fields, constraints, views, record rules, service permissions and scheduled jobs.
2. Implement a controlled validation mode without falsely certifying the production acceptance gate. Distinguish staging and production identities, destinations and order streams.
3. Refresh and approve each product/variant mapping using Odoo identity, size, scent, colour and sale unit. Resolve ambiguous or restricted items. Verify existing kit/BOM routes and packaging once.
4. Exercise new pending orders, successful reservations, captures, failed payments, order-pay retries, duplicate/out-of-order delivery, cancellation, expiry and late captures.
5. Prove concurrent POS/website stock reservation, last-unit races, production/delivery/manual-stock events, freshness expiry, partial-write recovery and missed-event reconciliation.
6. Complete refund/credit-note/physical-return orchestration, partial deliveries, backorders and delivery/pickup/tracking updates to WooCommerce.
7. Complete gift-card issuance/redemption/liabilities and loyalty/store-credit rules before permitting those tender/product paths.
8. Prove Odoo tax/price rules against exact checkout totals, discounts, bundles, shipping/fees and supported currencies. Preserve Woo marketing labels and intended promotions.
9. Prove invoices, captures, clearing accounts, fees, FX and bank settlement reconciliation with no duplicate accounting. Use isolated data for posted transaction tests.
10. Rehearse cutover, pause/recovery, credential rotation and rollback while preserving live activity and immutable import history.

For every case record the code commit, configuration, input, expected outcome, observed Odoo/Woo references, stock/accounting effects and cleanup. Do not record secret values, real gift-card codes or customer contact details in Git.
