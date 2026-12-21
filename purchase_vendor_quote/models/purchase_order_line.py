from collections.abc import Mapping
from datetime import date
from math import isfinite
from re import fullmatch
from typing import NamedTuple

from odoo import fields, models
from odoo.exceptions import ValidationError

NOTE_LENGTH = 1000


class VendorPrice(NamedTuple):
    price: float | None
    delivery_date: date | None
    note: str


class PurchaseOrderLine(models.Model):
    _inherit = "purchase.order.line"

    vendor_price_quoted = fields.Boolean(copy=False)

    def _compute_price_unit_and_date_planned_and_name(self) -> None:
        unquoted = self.filtered(lambda line: not line.vendor_price_quoted)
        super(PurchaseOrderLine, unquoted)._compute_price_unit_and_date_planned_and_name()

    def _parse_vendor_quote(self, form: Mapping[str, str]) -> VendorPrice:
        self.ensure_one()
        price_text = form.get(f"price-{self.id}", "").strip()
        date_text = form.get(f"date-{self.id}", "").strip()
        note = form.get(f"note-{self.id}", "").strip()
        if len(note) > NOTE_LENGTH:
            raise ValidationError(self.env._("The vendor note is too long."))
        if not price_text:
            return VendorPrice(None, None, note)
        if not fullmatch(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", price_text):
            raise ValidationError(self.env._("Enter a valid unit price of zero or more."))
        price = float(price_text)
        if price < 0 or not isfinite(price) or not isfinite(price * self.product_qty / self.currency_id.rounding):
            raise ValidationError(self.env._("Enter a valid unit price of zero or more."))
        try:
            delivery_date = date.fromisoformat(date_text) if date_text else None
        except ValueError as error:
            raise ValidationError(self.env._("Enter a valid delivery date.")) from error
        return VendorPrice(price, delivery_date, note)
