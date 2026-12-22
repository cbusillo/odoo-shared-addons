from collections.abc import Mapping
from datetime import date
from math import isfinite
from re import fullmatch
from typing import NamedTuple

from odoo import fields, models
from odoo.exceptions import ValidationError

NOTE_LENGTH = 1000
MANUAL_PRICE_BASELINE = -1.0
QuoteValues = dict[str, float | str | None]


class VendorPrice(NamedTuple):
    price: float | None
    delivery_date: date | None
    note: str


class PurchaseOrderLine(models.Model):
    _inherit = "purchase.order.line"

    vendor_quote_submission = fields.Json(copy=False, groups="base.group_system")

    def _vendor_quote_price_label(self) -> str:
        self.ensure_one()
        if self.uom_id == self.env.ref("uom.product_uom_unit"):
            return self.env._("Price each")
        return self.env._("Price per %(unit)s", unit=self.uom_id.display_name)

    def _vendor_quote_submission_scope(self, link_key: str) -> list[str | int]:
        self.ensure_one()
        return [link_key, self.order_id.partner_id.id, self.product_id.id, self.uom_id.id, self.currency_id.id]

    def _vendor_quote_previous(self, link_key: str) -> QuoteValues:
        self.ensure_one()
        submission = self.vendor_quote_submission or {}
        return submission["values"] if submission.get("scope") == self._vendor_quote_submission_scope(link_key) else {}

    def _save_vendor_quote(self, quote: VendorPrice, previous: QuoteValues, link_key: str) -> None:
        price = quote.price
        delivery_date = quote.delivery_date
        values = {"price": price, "delivery_date": delivery_date.isoformat() if delivery_date else None, "note": quote.note}
        if values == previous:
            return
        if price != previous.get("price") and price is not None:
            self._write_vendor_price(price)
        if (
            price is not None
            and delivery_date
            and (previous.get("price") is None or values["delivery_date"] != previous.get("delivery_date"))
        ):
            self._update_date_planned(self._convert_to_middle_of_day(delivery_date))
        self.vendor_quote_submission = {"scope": self._vendor_quote_submission_scope(link_key), "values": values}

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
            raise ValidationError(self.env._("Enter a valid expected arrival date.")) from error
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
