# Immortelle WooCommerce ↔ Odoo

Draft connector for Odoo 19 and WooCommerce. **Not ready for live order synchronization.**

Implementation branch: [`19.0-integration`](../../tree/19.0-integration). The default branch initially contains this overview only; the unfinished addon must not be treated as a production release.

Odoo owns product identity, internal references, inventory, reservations, recipes, fulfilment and accounting. WooCommerce remains the storefront and retains its display names, descriptions, design and marketing content. Website orders match explicitly approved Odoo product variants; website labels never rename Odoo products.

## Repository layout

- `immortelle_woo_bridge/`: installable Odoo addon at the repository root for CloudPepper discovery.
- `wordpress/immortelle-odoo-bridge/`: matching WordPress plugin, packaged separately.
- `immortelle_woo_bridge/tests/`: native Odoo transaction tests using synthetic records.
- `tests/` and `scripts/`: protocol, bundle-allocation and PHP handler tests.
- `.github/workflows/bridge-tests.yml`: disposable PostgreSQL/Odoo CI, pinned to the deployed Odoo source revision.
- `docs/DEPLOYMENT.md`: Git and CloudPepper rollout procedure.
- `docs/TESTING.md`: verification scope and remaining acceptance work.
- `docs/VALIDATION.md`: isolated, unpaid staging mode and clone-safe connection identity.

Odoo `19.0.0.3.2` adds existing-Administrator execution and a paused, audited reassignment without creating another user. WordPress remains `0.3.1` with schema `2`; no WordPress deployment is needed for this change. The Odoo update passed CI and was deployed on 8 December 2026 after a completed backup; the existing connection remains paused.

Verified installed versions: Odoo `19.0.0.3.2`, WordPress staging `0.3.1`, Odoo functional commit `10de973fecdd3209b903e5541acd3bd0561042a0`. Administrator setup is available without SSH. Secure pairing and a controlled signed order/stock test passed on 2 December 2026 (Trinidad time). Both endpoints were paused after cleanup; full storefront acceptance remains outstanding. Protocol schema: `2`.

The addon and plugin start with synchronization disabled. Installation does not constitute activation or acceptance. No product mappings, customer records, reconciliation exports, real order payloads, private credentials or database backups belong in this repository.

## Current capabilities

The draft implements signed narrow endpoints, explicit product mapping, order revision checks, duplicate protection, native Odoo stock reservations, controlled warehouse changes for untouched orders, selected parent-priced bundles, stock delivery retries, an activation boundary for new orders, and invoice/payment scaffolding disabled by default.

Native reservations, manufacturing/kit behavior, invoices, receipts and reconciliation now have isolated Odoo transaction tests. Actual storefront gateway evidence, refunds/returns, gift cards/credits, fulfilment updates, prices/tax policies and concurrent stock operations still need implementation and application-level acceptance. Successful offline tests do not establish that these flows work in the installed Odoo/WooCommerce environments.

## Local checks

```sh
python -m pip install lxml
python scripts/check.py
npm ci
node scripts/check-php.mjs
```

Python tests use the standalone protocol core and do not start Odoo. PHP tests run the real handlers with test doubles using WordPress's PHP-WASM runtime; they do not start a full WooCommerce site.

Follow the deployment and testing documents before enabling either connection. Historical website orders require a separate reconciliation process and are never imported automatically.

## BOM ownership

Manufacturing recipes and component movements remain in Odoo. A website sale of an already manufactured finished product reserves that finished product; it does not consume its recipe a second time. Native inventory kits use their existing Odoo BOM to reserve components. Website labels and stock messages never create, replace or export the detailed manufacturing recipe.
