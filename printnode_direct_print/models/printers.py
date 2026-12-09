from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.fields import Domain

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
    _external_uniq = models.Constraint("unique(external_id)", "This printer is already listed.")

    @api.model
    def action_discover(self) -> dict:
        routing = self.env["printnode.routing"]
        routing._check_actor()
        try:
            printers = routing._client().printers()
        except (Rejected, Unconfirmed) as error:
            raise UserError(
                self.env._("Printer discovery failed. Your saved choices are unchanged; try discovery later.")
            ) from error
        catalog = self.sudo()
        for printer in printers:
            name = f"{printer['name']} on {printer['computer']['name']}"
            existing = catalog.search([("external_id", "=", printer["id"])], limit=1)
            if existing:
                existing.name = name
            else:
                catalog.create({"external_id": printer["id"], "name": name})
        if printers:
            message = self.env._(
                "Found %(count)s printers. Click New to choose one for each paper size you print on.", count=len(printers)
            )
        else:
            message = self.env._("No printers found. Check that the PrintNode computer is on and connected.")
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "message": message,
                "type": "success" if printers else "warning",
                "sticky": not printers,
                "next": {"type": "ir.actions.client", "tag": "reload"},
            },
        }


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
    printer_dpi = fields.Integer(
        "Printer DPI", help="Dots per inch of the printhead, such as 203. Set it with Driver paper to print labels dot for dot."
    )
    driver_paper = fields.Char(
        help="The printer driver's paper name for this size, such as w162h288. Its first number runs across the printhead."
    )
    driver_paper_label = fields.Char(compute="_compute_driver_paper_label", string="Driver paper size")
    _user_size_uniq = models.Constraint("unique(user_id, width, height)", "You already have a printer for this paper size.")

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

    @api.depends("driver_paper")
    def _compute_driver_paper_label(self) -> None:
        for preference in self:
            points = paper_points(preference.driver_paper or "")
            if not points:
                preference.driver_paper_label = False
                continue
            across, along = (f"{length * 25.4 / 72:.1f}" for length in points)
            preference.driver_paper_label = self.env._(
                "%(across)s mm across × %(along)s mm along the feed", across=across, along=along
            )

    @api.constrains("printer_dpi", "driver_paper", "width", "height")
    def _check_printer_settings(self) -> None:
        for preference in self:
            if bool(preference.printer_dpi) != bool(preference.driver_paper):
                raise ValidationError(self.env._("Set both Printer DPI and Driver paper, or neither."))
            if not preference.driver_paper:
                continue
            if preference.printer_dpi < 0:
                raise ValidationError(self.env._("Printer DPI must be a positive number."))
            size = cups_paper_size(preference.driver_paper)
            if size is None:
                raise ValidationError(self.env._("Driver paper must be a driver paper name such as w162h288 or custom_label_4x2in."))
            if (
                max(abs(a - b) for a, b in zip(sorted(size), (preference.width, preference.height), strict=True))
                > PAPER_TOLERANCE_TENTHS_MM
            ):
                raise ValidationError(
                    self.env._("Driver paper %(paper)s is not %(size)s.", paper=preference.driver_paper, size=preference.size_label)
                )

    def _prints_for_driver_paper(self) -> bool:
        self.ensure_one()
        return bool(self.printer_dpi and self.driver_paper)

    def _check_owners(self, user_ids: list[int]) -> None:
        if not self.env.user.has_group("base.group_system") and any(user_id != self.env.uid for user_id in user_ids):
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
        self._check_owners(self.user_id.ids)
        return super().unlink()

    @api.model
    @api.readonly
    def action_my_printers(self) -> dict:
        self.env["printnode.routing"]._check_actor()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("My printers"),
            "res_model": self._name,
            "views": [(False, "list"), (False, "form")],
            "domain": [("user_id", "=", self.env.uid)],
            "context": {"default_user_id": self.env.uid},
        }
