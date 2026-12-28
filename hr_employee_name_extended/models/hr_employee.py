from odoo import api, fields, models
from odoo.exceptions import ValidationError

from ..tools.name import NameFormatter


class HrEmployee(models.Model):
    _name = "hr.employee"
    _inherit = "hr.employee"

    # Odoo refuses staff without HR rights the whole employee when a field is
    # missing from hr.employee.public and has no group.
    first_name = fields.Char(index=True, tracking=True, groups="hr.group_hr_user")
    last_name = fields.Char(index=True, tracking=True, groups="hr.group_hr_user")
    nick_name = fields.Char(index=True, tracking=True, groups="hr.group_hr_user")

    name_format = fields.Selection(
        selection=[
            ("", "System Default"),
            ("western", "Western: First Last"),
            ("asian", "Asian: Last First"),
        ],
        default="",
        help="Optional per-employee override for name order.",
        groups="hr.group_hr_user",
    )

    # Odoo 19 keeps ``name`` related to ``resource_id.name``. A related field
    # ignores ``compute``/``inverse`` overrides, so create() and write() keep
    # ``name`` and the name parts in step instead.
    name = fields.Char(index=True)

    _NAME_PART_FIELDS = frozenset({"first_name", "last_name", "nick_name", "name_format"})

    @api.model_create_multi
    def create(self, vals_list: "list[odoo.values.hr_employee]") -> "odoo.model.hr_employee":
        for vals in vals_list:
            first = (vals.get("first_name") or "").strip()
            last = (vals.get("last_name") or "").strip()
            if not first and not last:
                # Odoo's own flows (a user's Create Employee, users created
                # with an employee) pass only ``name``; split it into parts.
                parsed = NameFormatter.split_full_name(
                    (vals.get("name") or "").strip(), self._effective_name_format(vals.get("name_format"))
                )
                first = parsed["first_name"]
                last = parsed["last_name"]
                if first:
                    vals["first_name"] = first
                if last:
                    vals["last_name"] = last
            if not first and not last:
                raise ValidationError(self.env._("At least one of First Name or Last Name is required."))
            if not vals.get("nick_name"):
                vals["nick_name"] = first or last
            # Odoo 19 hr.employee reads vals["name"] to create the resource.
            if not vals.get("name"):
                vals["name"] = NameFormatter.compose_legal_name(
                    self.env, first, last, vals.get("nick_name"), fmt_override=vals.get("name_format") or None
                )
        return super().create(vals_list)

    @api.model
    def default_get(self, fields_list: list[str]) -> "odoo.values.hr_employee":
        values = super().default_get(fields_list)
        if "name_format" in fields_list:
            icp = self.env["ir.config_parameter"].sudo()
            fmt = (icp.get_str("user_name_extended.format") or "").strip().lower()
            values["name_format"] = fmt if fmt in {"western", "asian"} else ""
        return values

    def write(self, vals: "odoo.values.hr_employee") -> bool:
        if "nick_name" in vals and not (vals["nick_name"] or "").strip() and "first_name" not in vals:
            vals = dict(vals)
            vals["nick_name"] = self.first_name
        if "name" in vals and self.env.context.get("keep_employee_name") and not self._NAME_PART_FIELDS.intersection(vals):
            vals = {key: value for key, value in vals.items() if key != "name"}
        result = super().write(vals)
        if self._NAME_PART_FIELDS.intersection(vals):
            self._sync_name_from_parts()
        elif vals.get("name"):
            self._sync_parts_from_name()
        return result

    def _sync_name_from_parts(self) -> None:
        for rec in self:
            name = NameFormatter.compose_legal_name(
                rec.env, rec.first_name or "", rec.last_name or "", rec.nick_name, fmt_override=rec.name_format or None
            )
            if name and name != rec.name:
                super(HrEmployee, rec).write({"name": name})

    @api.model
    def _effective_name_format(self, name_format: str | None) -> str:
        icp = self.env["ir.config_parameter"].sudo()
        return (name_format or icp.get_str("user_name_extended.format") or "western").strip().lower()

    def _sync_parts_from_name(self) -> None:
        for rec in self:
            if not rec.name:
                continue
            parsed = NameFormatter.split_full_name(rec.name, rec._effective_name_format(rec.name_format))
            vals = {}
            fn = parsed.get("first_name", "").strip()
            ln = parsed.get("last_name", "").strip()
            if fn and fn != (rec.first_name or ""):
                vals["first_name"] = fn
            if ln and ln != (rec.last_name or ""):
                vals["last_name"] = ln
            if vals:
                rec.with_context(skip_name_propagation=True).write(vals)

    @api.depends("nick_name", "first_name")
    def _compute_display_name(self) -> None:
        super()._compute_display_name()
        if not self.has_field_access(self._fields["nick_name"], "read"):
            return
        for rec in self:
            nick = (rec.nick_name or "").strip()
            first = (rec.first_name or "").strip()
            if nick and nick != first and rec.name:
                rec.display_name = f"{nick} ({rec.name})"

    @api.constrains("first_name", "last_name", "nick_name")
    def _check_name_parts(self) -> None:
        for rec in self:
            for fname in ("first_name", "last_name", "nick_name"):
                val = getattr(rec, fname)
                if val and val != val.strip():
                    raise ValidationError(
                        self.env._(
                            "%(field)s should not contain leading or trailing spaces.",
                            field=rec._fields[fname]._description_string(self.env),
                        )
                    )

    @api.model
    def name_search(
        self,
        name: str = "",
        domain: fields.Domain | list | tuple | None = None,
        operator: str = "ilike",
        limit: int = 100,
        *,
        args: list | None = None,
    ) -> list[tuple[int, str]]:
        search_domain = fields.Domain.AND([domain or fields.Domain.TRUE, args or fields.Domain.TRUE])
        if name:
            fields_to_search = ("name", "first_name", "last_name", "nick_name")
            or_domain = [(f, operator, name) for f in fields_to_search if self.has_field_access(self._fields[f], "read")]
            search_domain &= fields.Domain.OR([[condition] for condition in or_domain])
        recs = self.search(search_domain, limit=limit)
        return [(rec.id, rec.display_name or rec.name) for rec in recs]

    @api.model
    def _action_recompute_names(self) -> None:
        last_id = 0
        limit = 500
        while True:
            batch = self.search([("id", ">", last_id)], order="id", limit=limit)
            if not batch:
                break
            batch._sync_name_from_parts()
            last_id = batch[-1].id
