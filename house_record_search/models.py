import re
from collections.abc import Callable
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
    closed_order: str = ""
    icon: str = "search"
    detail_fields: tuple[str, ...] = ()
    scope: Domain = field(default_factory=lambda: Domain.TRUE)
    extra_matches: Callable[[str, str], Domain] | None = None
    priority: int = 0
    show_all: bool = True
    title_fields: tuple[tuple[str, ...], ...] = ()
    detail_limit: int = 1
    list_action: str = ""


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
        if kind.extra_matches:
            extra |= kind.extra_matches("ilike", term)
        if kind.model == "res.partner":
            extra |= _phone_domain(term)
        if not extra.is_false():
            ids += records.search(domain & Domain("id", "not in", ids) & extra, limit=remaining).ids
    return records.browse(ids)._filtered_access("read")


def _read_details(records: BaseModel, kind: SearchKind) -> dict[int, dict]:
    text_fields = set(kind.detail_fields).union(*kind.title_fields)
    fields = records.fields_get(text_fields, attributes=("type", "relation")) if text_fields else {}
    readable = {name: info for name, info in fields.items() if info["type"] in ("char", "many2one")}
    rows = records.read(["display_name", *readable], load="")
    for name, info in readable.items():
        if info["type"] != "many2one":
            continue
        related = records.env[info["relation"]]
        labels = {}
        if related.has_access("read"):
            ids = {row[name] for row in rows if row[name]}
            visible = related.browse(ids)._filtered_access("read")
            labels = {row["id"]: row["display_name"] for row in visible.read(["display_name"])}
        for row in rows:
            row[name] = labels.get(row[name], "")
    return {
        row["id"]: {
            "name": " · ".join(
                piece for group in kind.title_fields if (piece := next((row[name] for name in group if row.get(name)), ""))
            )
            or row["display_name"],
            "detail": " · ".join(
                list(dict.fromkeys(row[name] for name in kind.detail_fields if row.get(name)))[: kind.detail_limit]
            ),
        }
        for row in rows
    }


class RecordSearch(models.AbstractModel):
    _name = "house.record.search"
    _description = "House Record Search"

    def _search_kinds(self) -> dict[str, SearchKind]:
        sales_finished = Domain("invoice_status", "=", "invoiced")
        if "sale.order" in self.env and "delivery_status" in self.env["sale.order"]._fields:
            sales_finished &= Domain("delivery_status", "in", (False, "full"))
        return {
            "contacts": SearchKind(
                "res.partner",
                self.env._("Contacts"),
                10,
                exact_fields=("name", "ref", "email", "phone"),
                number_fields=("ref",),
                closed=Domain([("active", "=", False)]),
                closed_label=self.env._("Archived"),
                icon="person",
                detail_fields=("city", "parent_id"),
            ),
            "products": SearchKind(
                "product.product",
                self.env._("Products"),
                20,
                exact_fields=("name", "default_code", "barcode"),
                number_fields=("default_code", "barcode"),
                closed=Domain([("active", "=", False)]),
                closed_label=self.env._("Archived"),
                icon="inventory_2",
            ),
            "orders": SearchKind(
                "sale.order",
                self.env._("Sales Orders"),
                30,
                exact_fields=("name", "client_order_ref"),
                number_fields=("name", "client_order_ref"),
                contains_fields=("client_order_ref",),
                closed=Domain("state", "=", "cancel") | sales_finished,
                closed_label=self.env._("Closed"),
                icon="receipt_long",
                detail_fields=("partner_id",),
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
        exact_extra = kind.extra_matches("=ilike", term) if kind.extra_matches else Domain.FALSE
        exact = _exact_domain(kind, term) | exact_extra
        lookup_fields = dict.fromkeys(("display_name", *kind.exact_fields, *kind.contains_fields))
        contains = Domain.OR(Domain(name, "ilike", escape_like_value(term)) for name in lookup_fields)
        hits = []
        found = records.browse()
        for lifecycle, limit, status in (
            (~kind.closed, OPEN_LIMIT, ""),
            (kind.closed, CLOSED_LIMIT, kind.closed_label or self.env._("Closed")),
        ):
            domain = kind.scope & lifecycle
            if domain.is_false():
                continue
            if status and kind.closed_order:
                matches = records.search(domain & (exact | contains), order=kind.closed_order, limit=limit)
                exact_ids = set(records.search(Domain("id", "in", matches.ids) & exact).ids)
                found |= matches
                hits.extend({"id": record_id, "exact": record_id in exact_ids, "status": status} for record_id in matches.ids)
                continue
            matches = records.search(domain & exact, limit=limit)
            remainder = records.browse()
            if remaining := limit - len(matches):
                scope = domain & Domain("id", "not in", matches.ids)
                remainder = _partial_matches(records, kind, term, scope, remaining)
            for is_exact, batch in ((True, matches), (False, remainder)):
                found |= batch
                hits.extend({"id": record_id, "exact": is_exact, "status": status} for record_id in batch.ids)
        details = _read_details(found, kind) if found else {}
        list_domain = kind.scope
        if kind.list_action:
            wanted = contains | exact_extra
            if term.isascii() and term.isdecimal():
                wanted |= Domain.OR(Domain(name, "ilike", term.lstrip("0") or "0") for name in kind.number_fields)
            list_domain &= wanted
        return {
            "model": kind.model,
            "label": kind.label,
            "sequence": kind.sequence,
            "priority": kind.priority,
            "show_all": kind.show_all,
            "list_action": kind.list_action,
            "list_domain": list(list_domain),
            "icon": kind.icon,
            "has_title_fields": bool(kind.title_fields),
            "hits": [hit | details[hit["id"]] for hit in hits],
        }


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    def session_info(self) -> dict:
        info = super().session_info()
        kinds = self.env["house.record.search"]._readable_kinds()
        info["house_record_search_kinds"] = {
            key: kind.label for key, kind in sorted(kinds.items(), key=lambda item: (item[1].priority, item[1].sequence))
        }
        return info
