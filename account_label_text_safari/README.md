# Product Link on Invoice and Order Lines in Safari

In Odoo 20's product and description box on invoice and sales order lines,
the arrow next to the product opens that product. In Safari, pressing the
arrow moved focus out of the description, and the line redrew before the
click landed, so nothing opened. This addon keeps focus in the description
while the arrow is pressed, so the click reaches it in every browser.

Odoo installs it alongside Invoicing on a new database. On an existing
database, a tenant addon lists `account_label_text_safari` in its `depends`.
