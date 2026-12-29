import re
from dataclasses import dataclass, field

from odoo import models
from odoo.fields import Domain
from odoo.models import BaseModel
from odoo.orm.query import TableSQL
from odoo.tools import SQL
from odoo.tools.sql import escape_like_value

MIN_TERM_LENGTH = 3
OPEN_LIMIT = 4
CLOSED_LIMIT = 2


@dataclass(frozen=True)
class SearchKind:
    model: str
    label: str
    sequence: int
    exact_fields: tuple[str, ...] = ("name",)
    number_fields: tuple[str, ...] = ()
    contains_fields: tuple[str, ...] = ()
    closed: Domain = field(default_factory=lambda: Domain.FALSE)
    closed_label: str = ""


def _number_domain(field_name: str, digits: str) -> Domain:
    def to_sql(table: TableSQL) -> SQL:
        return SQL("%s ~ %s", table[field_name], f"^[^0-9]*0*{digits}$")

    return Domain.custom(to_sql=to_sql)


def _exact_domain(kind: SearchKind, term: str) -> Domain:
    exact = Domain.OR(Domain(field_name, "=ilike", escape_like_value(term)) for field_name in kind.exact_fields)
    if term.isascii() and term.isdecimal():
        digits = term.lstrip("0") or "0"
        exact |= Domain.OR(_number_domain(field_name, digits) for field_name in kind.number_fields)
    return exact


def _phone_domain(term: str) -> Domain:
    if not re.fullmatch(r"[0-9+(). -]+", term):
        return Domain.FALSE
    digits = re.sub(r"[^0-9]", "", term)
    if len(digits) < MIN_TERM_LENGTH:
        return Domain.FALSE

    def to_sql(table: TableSQL) -> SQL:
        return SQL("regexp_replace(%s, '[^0-9]', '', 'g') LIKE %s", table["phone"], f"%{digits}%")

    return Domain.custom(to_sql=to_sql)


def _partial_matches(records: BaseModel, kind: SearchKind, term: str, domain: Domain, limit: int) -> BaseModel:
    ids = [record_id for record_id, _label in records.name_search(term, domain=domain, limit=limit)]
    if remaining := limit - len(ids):
        extra = Domain.OR(Domain(name, "ilike", escape_like_value(term)) for name in kind.contains_fields)
        if kind.model == "res.partner":
            extra |= _phone_domain(term)
        if not extra.is_false():
            ids += records.search(domain & Domain("id", "not in", ids) & extra, limit=remaining).ids
    return records.browse(ids)._filtered_access("read")


class RecordSearch(models.AbstractModel):
    _name = "house.record.search"
    _description = "House Record Search"

    def _search_kinds(self) -> dict[str, SearchKind]:
        return {
            "contacts": SearchKind(
                "res.partner",
                self.env._("Contacts"),
                10,
                exact_fields=("name", "ref", "email", "phone"),
                number_fields=("ref",),
                closed=Domain([("active", "=", False)]),
                closed_label=self.env._("Archived"),
            ),
            "products": SearchKind(
                "product.product",
                self.env._("Products"),
                20,
                exact_fields=("name", "default_code", "barcode"),
                number_fields=("default_code", "barcode"),
                closed=Domain([("active", "=", False)]),
                closed_label=self.env._("Archived"),
            ),
            "orders": SearchKind(
                "sale.order",
                self.env._("Sales Orders"),
                30,
                exact_fields=("name", "client_order_ref"),
                number_fields=("name", "client_order_ref"),
                contains_fields=("client_order_ref",),
                closed=Domain("state", "=", "cancel") | Domain([("invoicing_closed", "=", True)]),
                closed_label=self.env._("Closed"),
            ),
        }

    def _readable_kinds(self) -> dict[str, SearchKind]:
        if not self.env.user._is_internal():
            return {}
        return {
            key: kind
            for key, kind in self._search_kinds().items()
            if kind.model in self.env and self.env[kind.model].has_access("read")
        }

    def _find(self, key: str, term: str) -> dict:
        kind = self._readable_kinds().get(key)
        term = term.strip()
        if not kind or len(term) < MIN_TERM_LENGTH:
            return {}
        records = self.env[kind.model].with_context(active_test=False)
        exact = _exact_domain(kind, term)
        hits = []
        for domain, limit, status in (
            (~kind.closed, OPEN_LIMIT, ""),
            (kind.closed, CLOSED_LIMIT, kind.closed_label or self.env._("Closed")),
        ):
            if domain.is_false():
                continue
            matches = records.search(domain & exact, limit=limit)
            remainder = records.browse()
            if remaining := limit - len(matches):
                scope = domain & Domain("id", "not in", matches.ids)
                remainder = _partial_matches(records, kind, term, scope, remaining)
            for is_exact, batch in ((True, matches), (False, remainder)):
                hits.extend(
                    {"id": row["id"], "name": row["display_name"], "exact": is_exact, "status": status}
                    for row in batch.read(["display_name"])
                )
        return {"model": kind.model, "label": kind.label, "sequence": kind.sequence, "hits": hits}


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    def session_info(self) -> dict:
        info = super().session_info()
        info["house_record_search_kinds"] = list(self.env["house.record.search"]._readable_kinds())
        return info
