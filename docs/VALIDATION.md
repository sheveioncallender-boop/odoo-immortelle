# Controlled staging validation

The 0.3 draft adds **unpaid synthetic checkout/reservation validation**. This is separate from production acceptance and cannot be promoted into a production connection. It does not authorize testing real charges, posted accounting or customer communication in the existing business company.

## Odoo scope

Prepare a separate test company with its own products, pricelists, warehouse and BOMs. Use the existing Administrator through secure module setup; runtime execution is restricted to this company with superuser mode off. No additional user is required. An optional non-administrator execution user must be limited to the test company. Do not copy or reassign real product masters, stock, recipes, customer records or accounting balances into the test scope. The main business company, globally shared products and shared BOM components are rejected.

Set the connection's `validation_mode` and use a distinct key beginning `validation_`. Leave acceptance, automatic payments and automatic invoices off. Set an activation boundary immediately before the test so copied historical Woo orders remain excluded. The company's identity, connection key, mode and boundary become permanent after activation.

### Administrator setup (Odoo 0.3.2)

SSH is not required. Save a paused connection with the isolated company, existing execution user, test warehouse, staging URL, `validation_` key and validation mode selected. An Odoo administrator can then use **Secure setup** to enter a unique random shared secret of 32–512 characters. This saves the exact company, user, warehouse, website, mode, database name/UUID and Odoo HTTPS base URL. It does not enable synchronization or certify production acceptance.

A non-administrator service account cannot read the private credential model or open/use the setup wizard. The secret is never returned in an action or shown on the connection form; the temporary entry is deleted after saving. Credentials are stored in a restricted database table, not encrypted with an independent external key. Database administrators and backup custodians are trusted and must protect database copies. No secret belongs in Git, logs or audit reports.

To replace an inactive test account, leave the paired connection paused and use **Use my Administrator** while signed in as the existing Administrator. The action verifies the complete old scope, changes only the execution user, updates the scope atomically, checks readiness and records the previous user and change time. It does not create/reactivate users, rotate/expose the secret, enable syncing or reset history. If validation fails the reassignment is rolled back. Directly editing the user field still invalidates the saved credential until reviewed secure setup.

Pause before rotating the secret. Changing pinned scope invalidates authentication and dispatch until an administrator explicitly reviews setup. Database UUID/name/base-URL changes and unexpected inbound hosts are rejected. A byte-for-byte server clone that preserves all identifiers cannot be distinguished by database-only configuration: neutralize its scheduled work and credentials before starting it. This is an operational clone requirement, not a claim of host-level network isolation.

The module defaults to allowing the two project website hosts (`immortellett.com` and `staging4.immortellett.com`). An explicit host allowlist in the environment still takes precedence. Arbitrary destinations remain rejected.

### Optional host-managed setup

Existing host-based configuration remains supported if no module credential is configured. An authorized host administrator can pin the exact scope in `IMMORTELLE_WOO_VALIDATION_SCOPE`, as JSON with these four keys:

```json
{"key":"validation_example","company_id":123,"website_url":"https://staging.example.invalid","secret_env":"IMMORTELLE_WOO_VALIDATION_SECRET"}
```

The numeric company ID and URL above are placeholders. Record actual approved IDs from Odoo; never guess them. `IMMORTELLE_WOO_ALLOWED_HOSTS` must separately allow that exact website hostname. Configure a unique random shared secret of at least 32 characters through secure host settings under the specified environment-variable name. Do not reuse the production secret or put a secret in Git, logs, screenshots or documentation.

Activation and every import/stock export recheck this scope. Host-managed validation still requires a user limited to the test company. An Administrator with wider company access requires the exact module-stored user/company scope and executes with only the test company selected. All mapped items, packaging, BOMs and nested components must belong to that company. Accounting automation remains blocked. The only accepted input is a guest order with an email ending `.invalid`, no captured-payment flag and no transaction reference.

## WordPress scope

With 0.3.1, a WordPress administrator can use **WooCommerce → Odoo Connection → Secure connection setup**. Enter the same connection key and shared secret as Odoo. The plugin derives staging/production mode from the exact approved website and checks the WordPress environment. The current staging quarantine already declares the staging environment. Setup leaves synchronization off; it does not change the immutable cutover or existing commissioning identity. The stored secret is not autoloaded, exposed through a REST settings registration or echoed back into HTML. WordPress database/backup administrators remain trusted.

Host-managed installations can instead keep these deployment constants; the UI refuses to mix the two configuration methods:

```php
define('WP_ENVIRONMENT_TYPE', 'staging');
define('IMMORTELLE_ODOO_VALIDATION', true);
define('IMMORTELLE_ODOO_STORE_KEY', 'validation_example');
define('IMMORTELLE_WOO_SITE_URL', 'https://staging.example.invalid');
```

Existing Odoo target constants remain exact-host HTTPS allowlists. In host mode the shared secret is configured separately. The connection stores the website origin, Odoo origin, key and mode when commissioned. It stops sending if those change or if the site is cloned to a different origin/environment. A failed scope check keeps checkout paused and never restores independent Woo stock writes.

Leave the acceptance checkbox clear for validation. Production commissioning still requires it. Use synthetic guest customers only, unpaid COD/bank-transfer test orders, and explicit test product mappings. No real gateway should be available in this validation stage.

## Staging isolation and release order

The private staging quarantine 1.2.0 supports a nonce-protected administrator control for an approved one-hour test window, bound to the saved site/key/secret and install path. It permits only the exact signed unpaid synthetic order route and signed stock replies. Outside the window both directions are blocked; the original connector HMAC verification still runs. A separate administrator button sends one eligible selected order without releasing copied scheduled work. Checkout, mail, marketing, live gateways, general scheduled work and old queues remain blocked. The guard is not shipped in the production connector.

On 2 December 2026 (Trinidad time), secure pairing, native manufacturing, signed stock delivery, manual unpaid order reservation, duplicate resend, cancellation, shortage rejection and corrected-order retry passed against the isolated company. Both test orders were cancelled, reservations released, final stock acknowledged, both endpoints paused and the window closed. Detailed private record references stay outside Git. See `TESTING.md` for the limits of this evidence.

Run a reservation, duplicate update, unpaid cancellation, shortage and warehouse/location test through the actual staging checkout. Reconcile the resulting Odoo sale/delivery references and stock effects in the test company. Retain the test connection and audit history; create a separate production connection later.

Actual gateway sandbox, taxes/promotions, refunds, gift cards, accounting/settlement, concurrent stock and full-catalogue acceptance remain separate required tests. Posted-accounting tests currently run only in disposable CI databases.

## Existing 0.2 installations

The test connection is commissioned and currently paused; Odoo 0.3.2 is installed and WordPress remains 0.3.1. Preserve its identity, cutover, order history and stock sequence when resuming; do not recreate it. The earlier 0.2 installation was uncommissioned when upgraded. A commissioned legacy installation without a stored scope must undergo reviewed migration; the plugin deliberately refuses to guess or silently adopt its identity. Never reset its cutover or reuse staged orders as production history.
