from odoo import http
from odoo.http import request


class ReviewArrival(http.Controller):
    @http.route("/environment_banner/review", type="http", auth="public", methods=["GET"], readonly=True, save_session=False)
    def arrive(self) -> http.Response:
        if not request.env["ir.http"]._is_release_review_testing():
            raise request.not_found()
        return request.render(
            "environment_banner.review_arrival",
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )
