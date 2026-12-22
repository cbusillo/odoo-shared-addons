from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.fields import Domain
from odoo.tools.misc import clean_context

from ..paper import cups_paper_size, paper_points
from ..transport import PAPER_TOLERANCE_TENTHS_MM, Rejected, Unconfirmed


def physical_size(paperformat: "odoo.model.report_paperformat") -> tuple[int, int]:
    paperformat.ensure_one()
    size = sorted((round(paperformat.print_page_width * 10), round(paperformat.print_page_height * 10)))
    if size[0] <= 0:
        raise ValidationError(paperformat.env._("%(paper)s has no physical paper size.", paper=paperformat.display_name))
    return size[0], size[1]


def size_label(width: int, height: int) -> str:
    return f"{width / 10:g} × {height / 10:g} mm"


def _searchable(text: str) -> str:
    return "".join(text.casefold().replace("×", "x").split())


class ReportPaperformat(models.Model):
    _inherit = "report.paperformat"

    @api.depends_context("printnode_paper_size")
    def _compute_display_name(self) -> None:
        super()._compute_display_name()
        if not self.env.context.get("printnode_paper_size"):
            return
        for paper in self:
            if paper.print_page_width > 0 and paper.print_page_height > 0:
                paper.display_name = f"{size_label(*physical_size(paper))} ({paper.name})"

    @api.model
    def _search_display_name(self, operator: str, value: str) -> Domain:
        domain = super()._search_display_name(operator, value)
        if not self.env.context.get("printnode_paper_size") or operator != "ilike" or not isinstance(value, str):
            return domain
        needle = _searchable(value)
        sized = [paper.id for paper in self.search([]) if needle in _searchable(paper.display_name)]
        return Domain.OR([domain, [("id", "in", sized)]])


class PrintNodePrinter(models.Model):
    _name = "printnode.printer"
    _description = "Discovered printer"

    name = fields.Char(required=True)
    external_id = fields.Integer(required=True)
    printer_dpi = fields.Integer(
        "Printer DPI", help="Dots per inch of the printhead, such as 203. With a driver paper, labels print dot for dot."
    )
    paper_ids = fields.One2many("printnode.printer.paper", "printer_id", string="Driver papers")
    _external_uniq = models.Constraint("unique(external_id)", "This printer is already listed.")
    _positive_dpi = models.Constraint("CHECK(printer_dpi >= 0)", "Printer DPI must be a positive number.")

    def _driver_paper_for(self, size: tuple[int, int]) -> str | None:
        self.ensure_one()
        if not self.printer_dpi:
            return None
        candidates = [
            (max(abs(a - b) for a, b in zip((paper.width, paper.height), size, strict=True)), paper.name) for paper in self.paper_ids
        ]
        difference, name = min(candidates, default=(None, None))
        return name if difference is not None and difference <= PAPER_TOLERANCE_TENTHS_MM else None

    @api.model
    def action_discover(self, *, reload_catalog_view: bool = True) -> dict:
        routing = self.env["printnode.routing"]
        routing._check_actor()
        try:
            printers = routing._client().printers()
        except (Rejected, Unconfirmed) as error:
            raise UserError(
                self.env._("Printer discovery failed. Your saved choices are unchanged; try discovery later.")
            ) from error
        catalog = self.sudo().with_context(clean_context(self.env.context))
        for printer in printers:
            name = f"{printer['name']} on {printer['computer']['name']}"
            existing = catalog.search([("external_id", "=", printer["id"])], limit=1)
            if existing:
                existing.name = name
            else:
                catalog.create({"external_id": printer["id"], "name": name})
        if printers:
            message = self.env._("Found %(count)s printers.", count=len(printers))
        else:
            message = self.env._("No printers found. Check that the PrintNode computer is on and connected.")
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "message": message,
                "type": "success" if printers else "warning",
                "sticky": not printers,
                **({"next": {"type": "ir.actions.client", "tag": "reload"}} if reload_catalog_view else {}),
            },
        }


class PrintNodePrinterPaper(models.Model):
    _name = "printnode.printer.paper"
    _description = "Printer driver paper"

    printer_id = fields.Many2one("printnode.printer", required=True, ondelete="cascade")
    name = fields.Char(
        "Driver paper",
        required=True,
        help="The printer driver's paper name for one label stock, such as w162h288. Its first number runs across the printhead.",
    )
    width = fields.Integer(compute="_compute_size", store=True)
    height = fields.Integer(compute="_compute_size", store=True)
    size_label = fields.Char(compute="_compute_size_label", string="Size")
    _printer_size_uniq = models.Constraint(
        "unique(printer_id, width, height)", "This printer already has a driver paper for that size."
    )

    @api.depends("name")
    def _compute_size(self) -> None:
        for paper in self:
            paper.width, paper.height = sorted(cups_paper_size(paper.name or "") or (0, 0))

    @api.depends("name")
    def _compute_size_label(self) -> None:
        for paper in self:
            points = paper_points(paper.name or "")
            if not points:
                paper.size_label = False
                continue
            across, along = (f"{length * 25.4 / 72:.1f}" for length in points)
            paper.size_label = self.env._("%(across)s mm across × %(along)s mm along the feed", across=across, along=along)

    @api.constrains("name")
    def _check_name(self) -> None:
        if any(cups_paper_size(paper.name) is None for paper in self):
            raise ValidationError(self.env._("Enter a driver paper name such as w162h288 or custom_label_4x2in."))


class ResUsers(models.Model):
    _inherit = "res.users"

    printnode_preference_ids = fields.One2many(
        "printnode.preference",
        "user_id",
        string="Personal printers",
        groups="base.group_user",
        user_writeable=True,
        copy=False,
        context={"printnode_self_preferences": True},
    )


class PrintNodePreference(models.Model):
    _name = "printnode.preference"
    _description = "Personal printer"
    _rec_name = "size_label"

    user_id = fields.Many2one("res.users", required=True, default=lambda self: self.env.user, ondelete="cascade")
    paperformat_id = fields.Many2one(
        "report.paperformat",
        domain=lambda self: self._paperformat_domain(),
        context={"printnode_paper_size": True},
        string="Paper size",
        required=True,
        ondelete="restrict",
    )
    size_label = fields.Char(compute="_compute_size_label", string="Physical size")
    width = fields.Integer(compute="_compute_size", store=True)
    height = fields.Integer(compute="_compute_size", store=True)
    printer_id = fields.Many2one("printnode.printer", required=True, ondelete="restrict", string="Printer")
    _user_size_uniq = models.Constraint("unique(user_id, width, height)", "This person already has a printer for this paper size.")

    @api.model
    def _paperformat_domain(self) -> list:
        choices = {}
        for paper in self.env["report.paperformat"].search([], order="id"):
            if paper.print_page_width <= 0 or paper.print_page_height <= 0:
                continue
            size = physical_size(paper)
            choices.setdefault(size, paper.id)
        return [("id", "in", list(choices.values()))]

    @api.depends("paperformat_id")
    def _compute_size(self) -> None:
        for preference in self:
            if not preference.paperformat_id:
                preference.width = preference.height = 0
                continue
            preference.width, preference.height = physical_size(preference.paperformat_id)

    @api.depends("width", "height", "paperformat_id.format")
    def _compute_size_label(self) -> None:
        for preference in self:
            label = size_label(preference.width, preference.height)
            if preference.paperformat_id.format not in (False, "custom"):
                label = f"{preference.paperformat_id.format} ({label})"
            preference.size_label = label

    def _check_owners(self, user_ids: list[int], manager_group: str = "printnode_direct_print.group_printer_admin") -> None:
        if not any(user_id != self.env.uid for user_id in user_ids):
            return
        if self.env.context.get("printnode_self_preferences") or not self.env.user.has_group(manager_group):
            raise AccessError(self.env._("You can change only your own printers."))

    @api.model_create_multi
    def create(self, vals_list: list[dict]) -> "odoo.model.printnode_preference":
        default_user = self.default_get(["user_id"]).get("user_id", self.env.uid)
        self._check_owners([values.get("user_id", default_user) for values in vals_list])
        for values in vals_list:
            values.pop("width", None)
            values.pop("height", None)
        return super().create(vals_list)

    def write(self, values: dict) -> bool:
        self._check_owners(self.user_id.ids + ([values["user_id"]] if "user_id" in values else []))
        values = {key: value for key, value in values.items() if key not in ("width", "height")}
        return super().write(values)

    def unlink(self) -> bool:
        self._check_owners(self.user_id.ids, "base.group_system")
        return super().unlink()

    @api.model
    @api.readonly
    def action_my_printers(self) -> dict:
        self.env["printnode.routing"]._check_actor()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Personal printers"),
            "res_model": self._name,
            "views": [(False, "list"), (False, "form")],
            "domain": [("user_id", "=", self.env.uid)],
            "context": {"default_user_id": self.env.uid},
        }
