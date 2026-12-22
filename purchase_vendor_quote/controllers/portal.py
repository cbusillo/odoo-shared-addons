from hmac import compare_digest
from typing import Any

from odoo import http
from odoo.addons.purchase.controllers.portal import CustomerPortal
from odoo.exceptions import AccessError, MissingError, ValidationError
from odoo.http import request
from werkzeug.exceptions import BadRequest, Conflict, NotFound


def _matches_quote_token(order: "odoo.model.purchase_order", access_token: str | None) -> bool:
    return bool(access_token and order.access_token and compare_digest(order.access_token.encode(), access_token.encode()))


class PurchaseVendorQuotePortal(CustomerPortal):
    def _purchase_order_get_page_view_values(
        self, order: "odoo.model.purchase_order", access_token: str | None, **kwargs: Any
    ) -> dict[str, Any]:
        values = super()._purchase_order_get_page_view_values(order, access_token, **kwargs)
        if kwargs.get("update") != "True" and order._vendor_quote_is_open() and _matches_quote_token(order, access_token):
            lines = order._vendor_quote_lines()
            previous = order._vendor_quote_previous(lines)
            values.update(
                vendor_quote_line_ids=set(lines.ids),
                vendor_quote_previous=previous,
                vendor_quote_parts=order._vendor_quote_parts(lines, previous),
                vendor_quote_submitted=kwargs.get("vendor_quote_submitted") == "1",
            )
        return values

    # noinspection PyArgumentList
    @http.route("/my/purchase/<int:order_id>/quote", type="http", auth="public", website=True, methods=["POST"])
    def submit_vendor_quote(self, order_id: int, **_kwargs: Any) -> http.Response:
        form = request.httprequest.form
        access_token = form.get("access_token") or ""
        try:
            order = self._document_check_access("purchase.order", order_id, access_token=access_token)
        except (AccessError, MissingError) as error:
            raise NotFound() from error
        if not _matches_quote_token(order, access_token) or not order._vendor_quote_enabled():
            raise NotFound()

        if not order.try_lock_for_update() or not order._vendor_quote_is_open():
            raise Conflict(request.env._("This request for quotation is closed or is being updated. Reload the page."))

        lines = order._vendor_quote_lines()
        if lines != lines.try_lock_for_update():
            raise Conflict(request.env._("These parts are being updated. Reload the page."))
        previous = order._vendor_quote_previous(lines)
        if form.get("quote_parts") != order._vendor_quote_parts(lines, previous):
            raise Conflict(request.env._("The request or quote has changed. Reload the page before quoting."))
        allowed_fields = {"access_token", "csrf_token", "quote_parts"} | {
            f"{field}-{line.id}" for line in lines for field in ("price", "date", "note")
        }
        if set(form) - allowed_fields or any(len(values) != 1 for _, values in form.lists()):
            raise BadRequest(request.env._("This submission does not match the request for quotation. Reload the page."))

        try:
            order._apply_vendor_quote(lines, form.to_dict(), previous)
        except ValidationError as error:
            raise BadRequest(error.args[0]) from error
        return request.redirect(order.get_portal_url(query_string="&vendor_quote_submitted=1"))
