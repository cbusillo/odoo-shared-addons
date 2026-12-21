from collections.abc import Mapping
from hashlib import sha256
from json import dumps
from typing import Literal

from markupsafe import Markup
from odoo import fields, models

from .purchase_order_line import QuoteValues, VendorPrice

QUOTE_ACTIVITY = "purchase_vendor_quote.mail_activity_type_vendor_quote"
BIG_PRICE_CHANGE_FRACTION = 0.20


class PurchaseOrder(models.Model):
    _inherit = "purchase.order"

    def _vendor_quote_enabled(self) -> bool:
        self.ensure_one()
        return False

    def _vendor_quote_is_open(self) -> bool:
        self.ensure_one()
        return self.state in ("draft", "sent") and self._vendor_quote_enabled()

    def _vendor_quote_lines(self) -> "odoo.model.purchase_order_line":
        self.ensure_one()
        return self.order_line.filtered(lambda line: not line.display_type and not line.is_downpayment and line.product_qty > 0)

    def _vendor_quote_link_key(self) -> str:
        self.ensure_one()
        return sha256(self.access_token.encode()).hexdigest()

    def _vendor_quote_previous(self, lines: "odoo.model.purchase_order_line") -> dict[int, QuoteValues]:
        link_key = self._vendor_quote_link_key()
        return {line.id: line._vendor_quote_previous(link_key) for line in lines}

    def _vendor_quote_parts(self, lines: "odoo.model.purchase_order_line", previous: Mapping[int, QuoteValues]) -> str:
        self.ensure_one()
        terms = dumps(
            (
                self.currency_id.id,
                [(line.id, line.name, line.product_id.id, line.uom_id.id, line.product_qty, previous[line.id]) for line in lines],
            ),
            sort_keys=True,
        )
        return sha256(terms.encode()).hexdigest()

    def write(self, vals: "odoo.values.purchase_order") -> Literal[True]:
        if "partner_id" not in vals:
            return super().write(vals)
        changed_vendor = self.filtered(lambda order: order.partner_id.id != vals["partner_id"] and order._vendor_quote_enabled())
        if not changed_vendor:
            return super().write(vals)
        super(PurchaseOrder, changed_vendor).write(dict(vals, access_token=False))
        return super(PurchaseOrder, self - changed_vendor).write(vals)

    def _apply_vendor_quote(
        self, lines: "odoo.model.purchase_order_line", form: Mapping[str, str], previous: Mapping[int, QuoteValues]
    ) -> None:
        self.ensure_one()
        proposals = [(line, line._parse_vendor_quote(form)) for line in lines]
        buyer = self._vendor_quote_buyer()
        order = self.with_context(lang=buyer.lang)
        link_key = self._vendor_quote_link_key()
        entries = []
        for line, proposal in proposals:
            last_quote = previous[line.id]
            entries.append(order._vendor_quote_history_entry(line.with_env(order.env), proposal, last_quote))
            if any(f"{field}-{line.id}" in form for field in ("price", "date", "note")):
                line._save_vendor_quote(proposal, last_quote, link_key)

        body = Markup("<p>%s</p><ul>%s</ul>") % (
            order.env._("Quote submitted through the RFQ link for %(vendor)s.", vendor=order.partner_id.display_name),
            Markup().join(entries),
        )
        order.message_post(body=body, subtype_xmlid="mail.mt_note", notify_skip_followers=True)
        order._schedule_vendor_quote_review(buyer)

    def _vendor_quote_history_entry(
        self, line: "odoo.model.purchase_order_line", proposal: VendorPrice, previous: QuoteValues
    ) -> Markup:
        if proposal.price is None:
            change = self.env._("Left blank. Part unchanged.")
        elif proposal.price == previous.get("price"):
            change = self.env._("Vendor resubmitted the same unit price.")
        else:
            change = self.env._(
                "%(before)s → %(after)s %(currency)s per %(unit)s",
                before=line.price_unit,
                after=proposal.price,
                currency=self.currency_id.name,
                unit=line.uom_id.display_name,
            )
            difference = abs(proposal.price - line.price_unit)
            if difference and difference >= abs(line.price_unit) * BIG_PRICE_CHANGE_FRACTION:
                change = self.env._("%(change)s (big change)", change=change)
        delivery_date = proposal.delivery_date
        if delivery_date is not None:
            change = self.env._("%(change)s. Proposed delivery: %(date)s.", change=change, date=delivery_date.isoformat())
        if proposal.note:
            change = self.env._("%(change)s Vendor note: %(note)s", change=change, note=proposal.note)
        return Markup("<li><strong>%s</strong> — %s</li>") % (line.name, change)

    def _schedule_vendor_quote_review(self, buyer: "odoo.model.res_users") -> None:
        activity = self.activity_search([QUOTE_ACTIVITY])
        if activity:
            activity.with_context(mail_activity_quick_update=True).write({"user_id": buyer.id})
        else:
            self.with_context(mail_activity_quick_update=True).activity_schedule(
                QUOTE_ACTIVITY, user_id=buyer.id, note=self.env._("Review the vendor's quote in the order history.")
            )

    def _vendor_quote_buyer(self) -> "odoo.model.res_users":
        if self.user_id.active and self.user_id._is_internal() and self.company_id in self.user_id.company_ids:
            return self.user_id
        purchase_manager = self.env["res.users"].search(
            fields.Domain("company_ids", "in", self.company_id.ids)
            & fields.Domain("all_group_ids", "in", self.env.ref("purchase.group_purchase_manager").ids),
            order="id",
            limit=1,
        )
        return purchase_manager or self.env.ref("base.user_admin")
