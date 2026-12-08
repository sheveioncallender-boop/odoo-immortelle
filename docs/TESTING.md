# Acceptance status

The installed connector has passed a controlled signed order and stock test. It is **not ready for full live-store activation**: theme checkout, gateways and the commercial paths below remain incomplete.

## Administrator execution update — 8 December 2026

Odoo 0.3.2 adds existing-Administrator execution without a second user, an atomic paused reassignment preserving connection identity/history, company-restricted non-superuser execution, and inactive-account checks before import, expiration or stock delivery. Ten new native cases cover archived-user replacement, duplicate/cancellation behavior, exact company rules, scope/clone rejection, failed-setup rollback, unpaid-only validation, BOM/product checks and production-mode compatibility in disposable CI. Run `48080710457` passed all 79 native cases on both Python 3.12 and 3.13, both module upgrades, 32 Python protocol cases and 87 PHP assertions. Exact commit `10de973fecdd3209b903e5541acd3bd0561042a0` was fetched through CloudPepper and the Odoo module upgraded after a completed backup. The upgraded connection form and Administrator switch loaded successfully; synchronization is paused. WordPress remains 0.3.1. This is automated and installation evidence; it does not claim a new connected order test under Administrator.

## Previously verified deployment and automated checks

Functional commit `5edbaa844ec521534059a256aa27ac4b045c56e6` is deployed through CloudPepper as Odoo `19.0.0.3.1`; WordPress staging has plugin `0.3.1`, protocol schema 2. A completed backup preceded the Odoo upgrade. Automatic repository-wide module upgrades and Python requirements remain off. Restore has not been rehearsed.

GitHub Actions run `47008611512` passed 69 native Odoo cases on each of Python 3.12 and 3.13, both module upgrades, 32 Python protocol cases and 87 PHP assertions. Native tests used disposable PostgreSQL 16 databases and official Odoo revision `4056fa8036ddad11c898cd775b7fa21ba4f8a5de`. HTTP and the cron commit boundary were mocked in CI. Posted accounting/reconciliation evidence comes from those disposable databases, not the business company.

The separate private staging guard 1.2.0 passed 83 local PHP assertions and all ten actual staging isolation checks. That guard is not included in the production connector.

## Connected validation — 2 December 2026, Trinidad time

A dedicated service user was limited to an isolated test company, warehouse, synthetic products and BOM. Accounting, banking and administrator access were off. The user securely saved matching secrets through both administrator setup screens; no SSH was required. An explicitly approved one-hour window allowed only signed unpaid synthetic orders and signed stock replies. Checkout, gateways, email and copied scheduled work stayed blocked.

| Case | Observed result |
| --- | --- |
| Native manufacturing | Six test components produced three finished units at the designated test stock location. Manufacturing cost was TTD120 total / TTD40 per unit. |
| Signed stock delivery | Woo received three available units from Odoo, preserving its distinct display name and SKU. Odoo acknowledged the stock delivery. |
| One-unit unpaid order | One native Odoo sales order and Ready delivery reserved one unit at the test location; Woo availability became two. |
| Duplicate resend | The same order reference was returned, without a second bridge order or additional stock reservation. |
| Unpaid cancellation | The Odoo delivery was cancelled, reserved quantity became zero, and Woo availability returned to three. |
| Insufficient stock | A four-unit request with only three available was held for review with no linked sale or reservation. |
| Corrected-order retry | Reducing the order to three units at the original unit price produced one confirmed sale and fully reserved delivery; Woo availability became zero. |
| Final cleanup | Both synthetic orders and their deliveries were cancelled. Reserved quantities became zero, Woo availability returned to three and the final stock sequence was acknowledged. Both endpoints were paused and the test window closed. |

The final stock sequence and acknowledgement matched, with no unresolved dispatch error. Test-order queue rows had no remaining issue. No real customer, captured payment, invoice, validated delivery or business-company transaction was used. The synthetic manufacturing output remains in the isolated warehouse as an explicit test fixture.

These tests used administrator-prepared Woo orders and a selected-order sender. They prove the actual signed transport, service permissions, native reservations and scheduled stock delivery for that narrow path. **They do not prove theme checkout, automatic Woo queue execution, concurrency, real gateway capture or business accounting.** Detailed record references and configuration evidence are retained privately, not in Git.

## Required next checks

1. Exercise actual staging checkout and its theme/extension hooks through a separately bounded test path. Keep copied historical work blocked. Verify guests, registered customers, unpaid holds, expiry, failed payments, order-pay retries, duplicate/out-of-order delivery and late captures.
2. Refresh and approve each production product/variant mapping using Odoo identity, size, scent, colour and sale unit. Resolve ambiguous or restricted items; verify existing kit/BOM routes and packaging once.
3. Prove concurrent POS/website reservation, last-unit races, production/delivery/manual-stock events, freshness expiry, partial-write recovery and missed-event reconciliation. The sequential three-unit/zero-stock case above is not a concurrency test.
4. Complete refunds, credit notes and physical returns, partial deliveries/backorders and delivery/pickup/tracking updates to WooCommerce.
5. Complete gift-card issuance/redemption/liabilities and loyalty/store-credit rules before allowing those paths.
6. Prove price/tax rules against exact checkout totals, discounts, bundles, shipping/fees and supported currencies, preserving Woo marketing content.
7. Prove gateway sandbox capture, invoices, clearing accounts, fees, FX and bank settlement reconciliation without duplicate accounting. Keep posted tests isolated from business records.
8. Rehearse production cutover, pause/recovery, credential rotation and restore/rollback while preserving live activity and immutable import history. Create a separate production identity; never promote the commissioned test identity.

For each case record the exact code commit, configuration, input, expected outcome, observed references, stock/accounting effects and cleanup. Keep private credentials, mappings, real customer contact details, gift-card codes and business payloads out of Git.
