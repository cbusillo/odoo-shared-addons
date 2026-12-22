# Purchase Vendor Quotes

The vendor opens Odoo's usual emailed RFQ link and enters unit prices in
the RFQ's currency and unit of measure. The form shows what was last submitted
through the current link. It starts empty before the vendor submits a quote.
Prices and optional expected arrival dates are written to the quoted lines. Blank
prices leave the corresponding lines alone. Optional notes go to the buyer
in the order history.

The buyer receives a Review Vendor Quote activity. The internal order history
records the prices before and after each submission and marks changes of at
least 20% in either direction. Any change from zero is marked. Odoo's normal
confirmation and purchase approval rules apply. The form closes as soon as
the RFQ leaves draft or sent.

## Tenant integration

A tenant enables the form by extending `purchase.order._vendor_quote_enabled()`.
RFQ price privacy is included through `purchase_rfq_privacy`.
