# Acceptance status

This is an unfinished implementation. Local tests are useful evidence, not an end-to-end acceptance certificate.

## Established checks

- 32 Python protocol/bundle tests passed.
- Three plugin PHP files parsed as PHP 8.3; 87 PHP runtime assertions passed locally in the official PHP-WASM runtime for the 0.3.1 candidate. Native CI results below are tied to their exact commits.
- WordPress staging installation and activation succeeded with connection synchronization disabled, no secret configured, no stock snapshot and an empty queue.
- Separate staging isolation checks passed; that guard is not part of the production connector.

## Odoo installation verified — 2 December 2026

Source commit `18355b04fa0cbd447a6d3dae0364cb86d02492f3` was added through CloudPepper from `19.0-integration`, selecting only `immortelle_woo_bridge`. A fresh backup completed before deployment. Automatic module upgrades and Python-requirements installation were left off.

The Odoo app catalog was refreshed and **Immortelle WooCommerce Bridge** installed successfully in the authorized existing Odoo 19 instance. The **Website Sync** application and its order list, connection list and connection/accounting form render successfully for the administrator.

Both lists are empty. The unsaved connection form confirmed synchronization, acceptance, automatic invoices and automatic payments are off, with tax policy unverified. That form was discarded; no connection or test transaction was created.

Patch `19.0.0.2.1`, source commit `c67083baf07ad7c5b7dd6d2b464348457d852363`, was subsequently deployed through CloudPepper and upgraded in Odoo after another completed backup. The module reports Installed; Website Sync views load and both lists remain empty. Automatic repository-wide upgrades and requirements installation remain off. No business transaction or product/BOM change was made by deployment.

## Native transaction verification — 2 December 2026

A disposable PostgreSQL 16 database, synthetic company and dedicated service user were used with Odoo source revision `4056fa8036ddad11c898cd775b7fa21ba4f8a5de`. The existing Odoo database and WordPress orders were not used for these tests.

At commit `c67083baf07ad7c5b7dd6d2b464348457d852363`, all **46 native Odoo tests passed on Python 3.12 and 3.13**, followed by a successful module upgrade in each runtime. GitHub Actions run `46997414443` passed all three jobs, including the 50 PHP handler assertions. The native suite includes a TTD invoice and receipt using Odoo's synthetic transaction-date exchange rate and native receivable reconciliation; the test rate is not a proposed business exchange rate.

The tests exercise real Odoo sales, stock reservations, warehouse changes, cancellations/expiry, native kits, manufacturing component consumption, included taxes, invoices, posted receipts, reconciliation, duplicate protection and dispatch acknowledgement/retry behavior. Only outbound HTTP and the cron commit boundary are replaced with test doubles. This does not prove concurrent workers or the installed Woo theme/gateway flow.

The native tests found and drove these corrections:

- Check actual reserved quantities, not just the picking's Assigned status.
- Select the stock revision sequence by its installed identity across companies; never emit revision zero.
- Check required service-user model permissions before activation, including Contact Creation.
- Enforce conversion precision and keep approval evidence on approved product mappings.
- Detect a capture already linked to another order before posting a second receipt.
- Hold an order closed short for review before invoicing unshipped units.
- Allow the untouched-warehouse operation when the optional Purchase Stock addon is absent.

BOM tests confirm that selling finished goods preserves the recipe and does not consume ingredients again. Native manufacturing consumes the Odoo BOM components at the selected stock location and updates the finished-product availability; only that availability is published to WooCommerce.

## Required next checks

The 0.3.0 deployment was completed after a fresh successful backup: CloudPepper confirmed functional commit `4b286e7b30fd105afacffbc0d47a46cbb8d69501`, Odoo was upgraded to `19.0.0.3.0`, and its validation fields render with accounting/acceptance locked off. WordPress staging was updated to `0.3.0`; synchronization remains off and all ten deployed quarantine checks pass. The approved dedicated service user was saved with only the test company, product viewing, sales/inventory/manufacturing/contact creation and the integration-service role. Accounting, banking and administrator access remain off. At that stage no connection or test order had been created.

The **0.3.1 release candidate at `5edbaa844ec521534059a256aa27ac4b045c56e6` passed all jobs in run `47008611512`: 69 native Odoo tests on Python 3.12 and 3.13, both upgrades, 32 Python protocol cases and 87 PHP assertions**. Twelve additional native cases cover permissions, secret storage/rotation, isolated reservations without host settings, scope changes, origins, clone identifiers, failed-setup rollback and revoked queued dispatch.

After a fresh completed backup, CloudPepper deployed that exact functional commit and Odoo was upgraded to `19.0.0.3.1`. The administrator setup dialog renders correctly. WordPress staging `0.3.1` is installed; its setup screen renders and all ten quarantine checks pass. One disabled isolated validation connection is saved with the dedicated service user, synthetic company/warehouse and test-only TTD/USD pricelists. No secret, cutover, product mapping or test order is configured yet. Setup has not enabled synchronization or claimed production acceptance.

The 0.3 development patch adds isolated unpaid validation and a pinned WordPress connection identity. At commit `4b286e7b30fd105afacffbc0d47a46cbb8d69501`, run `47003134583` passed **57 native Odoo tests on Python 3.12 and 3.13**, both module upgrades, **32 Python protocol tests** and **66 PHP assertions**. The 11 added native cases exercise scope, company, customer, accounting and queued-dispatch isolation. Two test-fixture permission errors were corrected by exercising the intended administrator/service-user contexts; production permissions were not broadened. This CI result does not itself change the deployment evidence above or prove connected checkout.

1. Validate the actual deployment's dedicated service account, company scope and scheduled worker configuration. Native field constraints, service operations, upgrade and accounting now pass in disposable CI; HTTP and the cron commit boundary still require a connected test.
2. Verify and configure the controlled validation mode without falsely certifying the production acceptance gate. Distinguish staging and production identities, destinations and order streams; follow `VALIDATION.md`.
3. Refresh and approve each product/variant mapping using Odoo identity, size, scent, colour and sale unit. Resolve ambiguous or restricted items. Verify existing kit/BOM routes and packaging once.
4. Exercise new pending orders, successful reservations, captures, failed payments, order-pay retries, duplicate/out-of-order delivery, cancellation, expiry and late captures.
5. Prove concurrent POS/website stock reservation, last-unit races, production/delivery/manual-stock events, freshness expiry, partial-write recovery and missed-event reconciliation.
6. Complete refund/credit-note/physical-return orchestration, partial deliveries, backorders and delivery/pickup/tracking updates to WooCommerce.
7. Complete gift-card issuance/redemption/liabilities and loyalty/store-credit rules before permitting those tender/product paths.
8. Prove Odoo tax/price rules against exact checkout totals, discounts, bundles, shipping/fees and supported currencies. Preserve Woo marketing labels and intended promotions.
9. Prove invoices, captures, clearing accounts, fees, FX and bank settlement reconciliation with no duplicate accounting. Use isolated data for posted transaction tests.
10. Rehearse cutover, pause/recovery, credential rotation and rollback while preserving live activity and immutable import history.

For every case record the code commit, configuration, input, expected outcome, observed Odoo/Woo references, stock/accounting effects and cleanup. Do not record secret values, real gift-card codes or customer contact details in Git.
