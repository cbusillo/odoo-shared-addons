# Purchase Vendor Quotes

The vendor opens Odoo's usual emailed RFQ link and enters unit prices in
the RFQ's currency and unit of measure. The form starts with empty fields.
Prices and optional delivery dates are written to the quoted lines. Blank
prices leave the corresponding lines alone. Optional notes go to the buyer
in the order history.

The buyer receives a Review Vendor Quote activity. The internal order history
records the prices before and after each submission and marks changes of at
least 20% in either direction. Any change from zero is marked. Odoo's normal
confirmation and purchase approval rules apply. The form closes as soon as
the RFQ leaves draft or sent.

## Tenant integration

A tenant enables the form by extending
`purchase.order._vendor_quote_enabled()`. Before enabling it, verify that the
tenant's pre-confirmation RFQ page, emailed and token-accessible reports,
including PDF attachments, and electronic exports protect its pricing.
This addon adds the form to the native purchase portal and keeps the audit
entry internal.
