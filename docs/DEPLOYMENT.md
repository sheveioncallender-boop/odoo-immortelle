# Git and CloudPepper deployment

## Deployment target

Use the existing Odoo instance, as authorized while it is still being prepared for go-live. Develop against the WordPress staging site first. Preserve the migrated Odoo products, stock movements, accounting and recipes throughout validation.

The Git repository carries reviewed code. CloudPepper adds `immortelle_woo_bridge` to the chosen Odoo instance; Odoo Apps installs or upgrades the addon. The matching WordPress plugin is installed separately. Deploying this addon does not deploy a WordPress site or copy a database.

Use branch `19.0-integration` for the unfinished implementation. Record the exact tested commit and create a release only after acceptance. Do not connect a moving development branch to automatic production updates.

## Odoo installation

1. Verify the target instance, Odoo 19 version, database and a usable backup before installation. Inspect existing custom modules and their accounting/stock effects.
2. In the instance's CloudPepper **Addons** tab, add this Git repository and select `19.0-integration`.
3. Select only `immortelle_woo_bridge`. Avoid adding unrelated addons. The module directory is at the repository root.
4. Refresh the Odoo app list and install **Immortelle WooCommerce Bridge**. Verify views, access rules, cron registration and defaults with synchronization disabled.
5. Use the existing Administrator as the execution user through secure module setup; do not create or reactivate an additional user for this installation. Version 0.3.2 supports an explicit paused **Use my Administrator** action that rebinds only the execution identity and records who changed it. Existing secret, test company, warehouse, host, cutover, order history and stock sequence are preserved. The entire old credential scope must still match; this action cannot repair a clone or a changed warehouse/host. Runtime execution drops superuser mode and pins `allowed_company_ids` to the configured company. Administrator must already have access to that company. An optional dedicated account remains supported for installations that choose one; it needs the bridge service role plus the relevant contact, sales, inventory, manufacturing and separately approved accounting rights.
6. Use the administrator-only **Secure setup** wizard on the paused connection; SSH is not required. It stores the secret in restricted database configuration and pins the connection scope. Protect database backups as credential-bearing data. Optional host-managed installations can continue using `IMMORTELLE_WOO_SHARED_SECRET` and `IMMORTELLE_WOO_ALLOWED_HOSTS`. Keep secret values outside Git and logs. See `VALIDATION.md` for isolated validation and clone requirements.
7. Create the connection disabled. Verify warehouse, stock location, company, tax policy, approved product mappings, currency pricelists, delivery/fee products and payment clearing configuration.

The application acceptance gate remains in place. A controlled validation mode is required before end-to-end tests; do not mark unfinished acceptance as passed just to turn on syncing. Automatic invoices and payments remain off until their accounting tests pass.

## WordPress installation

Package only `wordpress/immortelle-odoo-bridge/` in a plugin ZIP with that directory as its root. Install it on the staging site and keep synchronization disabled. Check the settings screen and empty queue before configuring a destination.

Use administrator **Secure connection setup** with the matching secret and key, or retain the existing host-constant method. The UI only permits the project's exact staging/live origins and the approved Odoo destination. Never copy production gateway credentials, scheduled campaigns or historical queue work into active test execution. Staging isolation is managed separately and is not included in the production plugin.

The private staging guard now supports an administrator-approved one-hour window for the exact signed unpaid test-order route and signed stock replies. It stays closed by default. Checkout, email, gateways, copied historical jobs and unrelated external requests remain blocked during this window. After each session, release test reservations, verify the final stock acknowledgement, pause both endpoints and close the window. Do not remove the guard or treat this manual order test as checkout acceptance.

## Validation against the existing Odoo database

Read-only catalog and configuration checks can use authoritative records. Transaction tests must be explicitly identified, bounded, and reconciled back to their baseline. Unposted accounting and reversible reservations should be used first. Do not validate real deliveries, issue invoices, record customer receipts, change inventory balances or rewrite recipes merely to demonstrate a test.

Use a disposable local/test database for automated tests that require posted accounting or destructive cleanup. Retain the existing Odoo deployment for installation and controlled integration checks. A backup is not permission to restore over later legitimate work.

## Cutover

After acceptance, deploy the same reviewed release of the plugin to the live WordPress store, and configure the live destination/secret scope. Refresh product mapping and stock, verify freshness, then record the immutable activation boundary. Enable only the tested commercial paths.

Never copy the staging WordPress files/database wholesale over the live store. Preserve continuing live orders, customers, design and marketing work. Do not reuse staging order IDs or a test store's activation identity as the production import history. Use a separate production connection identity and clean queue/stock sequence commissioning.

During an incident, pause the connection and review affected orders using their Woo and Odoo references. Preserve deduplication records. Do not delete the addon, reset the activation timestamp, replay historical orders or erase accounting to recover.

Official CloudPepper procedure: https://cloudpepper.io/docs/module-management/deploy-modules-git/
