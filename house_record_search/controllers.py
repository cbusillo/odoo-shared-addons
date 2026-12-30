from odoo.exceptions import AccessError
from odoo.http import Controller, request, route

MAX_TERM_LENGTH = 256


class RecordSearchController(Controller):
    @route("/house_record_search/find", type="jsonrpc", auth="user", readonly=True)
    def find(self, kind: str, term: str, company_ids: list[int]) -> dict:
        if not isinstance(kind, str) or not isinstance(term, str) or len(term) > MAX_TERM_LENGTH:
            return {}
        allowed_companies = set(request.env.user.company_ids.ids)
        if not isinstance(company_ids, list) or any(
            type(company_id) is not int or company_id not in allowed_companies for company_id in company_ids
        ):
            return {}
        request.update_context(allowed_company_ids=company_ids)
        try:
            return request.env["house.record.search"]._find(kind, term)
        except AccessError:
            return {}
