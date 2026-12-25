# eBay buyer orders

In **Settings → General Settings → eBay**, a Settings administrator can connect
the eBay purchasing account. Keep that Odoo session open while the purchasing
account holder signs in and consents at eBay. The Settings status indicates
whether Odoo has a buyer grant for the configured application. Use **Reconnect
eBay Buyer** if eBay revokes or expires the grant.

Configure `EBAY_BUYER_CLIENT_ID`, `EBAY_BUYER_CLIENT_SECRET`, and
`EBAY_BUYER_RUNAME` for the production buyer purpose. The production OAuth
RuName's accepted URL is the database's HTTPS URL followed by
`/ebay/buyer/oauth/callback`. The same path can handle a declined authorization.
Before live consent, verify the proxy and Odoo access logs omit the callback
query string, which contains the short-lived authorization code. Odoo logs
the query string at its default HTTP access log level. The refresh token
is stored in the database under the buyer purpose and removed on
neutralization. Protect database backups as credentials.

eBay supports these order queries on its production endpoint. Consent and
reads require `PLATFORM_INSTANCE=prod`. A neutralized database cannot read or
authorize the buyer connection. eBay requires the purchasing user's grant for
`buy.order.read` and `commerce.identity.readonly` on the application keyset.
[Buy Order Management Guide](https://developer.ebay.com/develop/guides/buy/buy-order-management-guide)

An addon depending on `ebay_connector_core` can import `buyer_client(env)`
from `odoo.addons.ebay_connector_core.services.buyer_connection` in
server-side code. It returns `None` when the buyer connection is unavailable.
On a connected client:

- `get_purchases(start, end, by_updated_date=False)` fetches the complete
  window with cursor pagination. Pass timezone-aware datetimes. Set
  `by_updated_date=True` to pick up changes such as newly added tracking.
  A malformed order raises an error for the whole window.
- `get_purchases_with_skips(start, end, by_updated_date=False)` returns
  `orders` and `skipped_fields`. Each entry in `skipped_fields` names the
  first field that prevented parsing one order, or `order` for a non-object
  entry. Use its length for the skip count. Skips are logged by count and
  field name. Page, pagination, GraphQL, and connection failures still raise.
  Scheduled callers can save the valid orders idempotently. If there are
  skips, report the issue and keep the checkpoint so the same range is
  retried. Move it only after resolving the skips and saving the orders.
  The skip record omits order numbers to keep diagnostics free of order data.
  Retry the range to cover orders with missing IDs. If a skip persists, use
  narrower date ranges within the same window to isolate it and investigate
  the field before moving the checkpoint.
- `get_orders(order_ids)` and `get_order_lines(line_ids)` fetch specific records.
  These lookups require every named record. An unavailable ID or malformed
  record raises an error.

`BuyerOrder.order_number` is the full eBay GraphQL `orderId`. Verify its
correspondence to Purchase History on the first authorized read. Seller ID
and username are on each line. The username can be absent, and a non-listing
line can omit item ID and quantity. Amounts carry a decimal value and original
currency. The reader keeps shipping, handling, tax, original order total,
buyer running total, and order and line refund and cancellation details. A
refund includes its adjustment ID, status and net buyer amount from eBay.
That amount excludes later provisional-refund recoveries. Check the status
before treating it as received and deduplicate order and line adjustments by
adjustment ID before totaling them. Order reads also report the ID and state of
post-purchase payment adjustments. Use the order read for that information
when starting from a line lookup. Window reads include cancelled orders. A listing item may have a REST variation ID and
seller SKU. Order and line packages retain their own lists and line references,
including multiple shipments or legs. Order-level and line-level results can
reference the same shipment.

Listing titles are best-effort. The reader uses Trading `GetItem` with the
Buy Order user token and limits lookup time. Use the SKU, listing ID and
`listing_url` when the title is missing. eBay can return recently ended
listings, subject to its retention rules. The Trading API is scheduled to shut
down by June 30, 2027.
[GetItem](https://developer.ebay.com/devzone/xml/docs/reference/ebay/getitem.html) · [eBay Q4 2026 update](https://developer.ebay.com/updates/newsletter/q4_2026)

`expected_delivery_at` is a timezone-aware timestamp when eBay supplies an
estimate. Read the order for the fulfillment plan before shipment, or when
line-level shipping estimates are absent.

The purchase fixtures are made up from eBay's public schema and guide.
Field availability and the earliest retrievable order still need an authorized
live verification. The public GraphQL guide and schema give no retention
period for buyer orders.
[Buy Order schema](https://developer.ebay.com/develop/api/spec/buy_order.graphqls)
