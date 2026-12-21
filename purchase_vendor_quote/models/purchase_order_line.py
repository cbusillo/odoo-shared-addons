from collections.abc import Mapping
from datetime import date
from math import isfinite
from re import fullmatch
from typing import NamedTuple

from odoo import models
from odoo.exceptions import ValidationError

NOTE_LENGTH = 1000
MANUAL_PRICE_BASELINE = -1.0


class VendorPrice(NamedTuple):
    price: float | None
    delivery_date: date | None
    note: str


class PurchaseOrderLine(models.Model):
    _inherit = "purchase.order.line"

    def _write_vendor_price(self, price: float) -> None:
        self.ensure_one()
        values: "odoo.values.purchase_order_line" = {"price_unit": price}
        if self.technical_price_unit == price:
            values["technical_price_unit"] = MANUAL_PRICE_BASELINE
        self.write(values)

    def _parse_vendor_quote(self, form: Mapping[str, str]) -> VendorPrice:
        self.ensure_one()
        price_text = form.get(f"price-{self.id}", "").strip()
        date_text = form.get(f"date-{self.id}", "").strip()
        note = form.get(f"note-{self.id}", "").replace("\r\n", "\n").strip()
        if len(note) > NOTE_LENGTH:
            raise ValidationError(self.env._("The vendor note is too long."))
        try:
            delivery_date = date.fromisoformat(date_text) if date_text else None
        except ValueError as error:
            raise ValidationError(self.env._("Enter a valid delivery date.")) from error
        return VendorPrice(self._parse_vendor_price(price_text), delivery_date, note)

    def _parse_vendor_price(self, price_text: str) -> float | None:
        if not price_text:
            return None
        if not fullmatch(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", price_text):
            raise ValidationError(self.env._("Enter a valid unit price of zero or more."))
        price = float(price_text)
        if not isfinite(price) or not isfinite(price * self.product_qty / self.currency_id.rounding):
            raise ValidationError(self.env._("Enter a valid unit price of zero or more."))
        return price
