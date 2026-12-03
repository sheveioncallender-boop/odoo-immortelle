# Controlled staging validation

The 0.3 draft adds **unpaid synthetic checkout/reservation validation**. This is separate from production acceptance and cannot be promoted into a production connection. It does not authorize testing real charges, posted accounting or customer communication in the existing business company.

## Odoo scope

Prepare a separate test company with its own products, pricelists, warehouse and BOMs. Use a dedicated integration user limited to that company. Do not copy or reassign real product masters, stock, recipes, customer records or accounting balances into the test scope. The main business company, globally shared products and shared BOM components are rejected.

Set the connection's `validation_mode` and use a distinct key beginning `validation_`. Leave acceptance, automatic payments and automatic invoices off. Set an activation boundary immediately before the test so copied historical Woo orders remain excluded. The company's identity, connection key, mode and boundary become permanent after activation.

An authorized host administrator must pin the exact scope in `IMMORTELLE_WOO_VALIDATION_SCOPE`, as JSON with these four keys:

```json
{"key":"validation_example","company_id":123,"website_url":"https://staging.example.invalid","secret_env":"IMMORTELLE_WOO_VALIDATION_SECRET"}
```

The numeric company ID and URL above are placeholders. Record actual approved IDs from Odoo; never guess them. `IMMORTELLE_WOO_ALLOWED_HOSTS` must separately allow that exact website hostname. Configure a unique random shared secret of at least 32 characters through secure host settings under the specified environment-variable name. Do not reuse the production secret or put a secret in Git, logs, screenshots or documentation.

Activation and every import/stock export recheck this scope. The service user must have only the test company. All mapped items, packaging, BOMs and nested components must belong to that company. Accounting automation remains blocked. The only accepted input is a guest order with an email ending `.invalid`, no captured-payment flag and no transaction reference.

## WordPress scope

The matching plugin uses these deployment constants, set through the authorized staging host configuration:

```php
define('WP_ENVIRONMENT_TYPE', 'staging');
define('IMMORTELLE_ODOO_VALIDATION', true);
define('IMMORTELLE_ODOO_STORE_KEY', 'validation_example');
define('IMMORTELLE_WOO_SITE_URL', 'https://staging.example.invalid');
```

Existing Odoo target constants remain exact-host HTTPS allowlists. The shared secret is configured separately and is never entered into the plugin settings page. The connection stores the website origin, Odoo origin, key and mode when commissioned. It stops sending if those change or if the site is cloned to a different origin/environment. A failed scope check keeps checkout paused and never restores independent Woo stock writes.

Leave the acceptance checkbox clear for validation. Production commissioning still requires it. Use synthetic guest customers only, unpaid COD/bank-transfer test orders, and explicit test product mappings. No real gateway should be available in this validation stage.

## Staging isolation and release order

The current staging quarantine still blocks checkout and outbound Odoo calls. Installing this draft does not remove it. After code verification and the exact isolated company/user/secret are configured, adapt that guard only for the approved test connection route and test queue actions. Keep mail, marketing, live gateways, general scheduled work and old queues blocked. This requires an explicit reviewed hosting change; never remove the whole guard.

Run a reservation, duplicate update, unpaid cancellation, shortage and warehouse/location test through the actual staging checkout. Reconcile the resulting Odoo sale/delivery references and stock effects in the test company. Retain the test connection and audit history; create a separate production connection later.

Actual gateway sandbox, taxes/promotions, refunds, gift cards, accounting/settlement, concurrent stock and full-catalogue acceptance remain separate required tests. Posted-accounting tests currently run only in disposable CI databases.

## Existing 0.2 installations

Both deployed connectors are unconfigured and disabled, so no connection-history migration is required for this project. A commissioned legacy installation without a stored scope must undergo reviewed migration; the plugin deliberately refuses to guess or silently adopt its identity. Never reset its cutover or reuse staged orders as production history.
