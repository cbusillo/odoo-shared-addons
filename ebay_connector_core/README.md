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
- `get_orders(order_ids)` and `get_order_lines(line_ids)` fetch specific records.
  A partial response raises an error, including when an ID is unavailable.

`BuyerOrder.order_number` is the full eBay GraphQL `orderId`. Verify its
correspondence to Purchase History on the first authorized read. Seller ID
and username are on each line. The username can be absent, and a non-listing
line can omit item ID and quantity. Amounts carry a decimal value and original
currency. Order and line packages retain their own lists and line references,
including multiple shipments or legs. Order-level and line-level results can
reference the same shipment.

The offline purchase fixture adapts the redacted example in the eBay guide.
Seller identity, package tracking, and the scope failure are schema-based test
data. A redacted live buyer response is still needed for field verification.
