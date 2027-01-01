from dataclasses import asdict, dataclass, field
from typing import Self

from odoo import api, fields, models
from odoo.exceptions import AccessError


@dataclass(frozen=True)
class ScanMatch:
    label: str
    action: dict
    related: list["ScanMatch"] = field(default_factory=list)

    @classmethod
    def for_record(cls, label: str, record: models.BaseModel, related: list["ScanMatch"] | None = None) -> Self:
        record.ensure_one()
        return cls(
            label,
            {"type": "ir.actions.act_window", "res_model": record._name, "res_id": record.id, "views": [(False, "form")]},
            related or [],
        )


class DirectScanner(models.AbstractModel):
    _name = "direct.scanner"
    _description = "Direct scanner lookup"

    @api.model
    def _practice_labels(self) -> list[dict[str, str]]:
        return []

    def _check_staff(self) -> None:
        if not self.env.user._is_internal():
            raise AccessError(self.env._("Scanning needs a staff account."))

    @api.model
    def find(self, code: str) -> list[dict]:
        self._check_staff()
        if not isinstance(code, str) or not code.strip():
            return []
        return [asdict(match) for match in self._find_matches(code)]

    # noinspection PyMethodMayBeStatic,PyUnusedLocal
    @api.model
    def _find_matches(self, code: str) -> list[ScanMatch]:
        return []

    @api.model
    def find_for_field(self, res_model: str, code: str, domain: list) -> dict | None:
        self._check_staff()
        record = self._find_field_record(res_model, code)
        if not record:
            return None
        record.ensure_one()
        fits = bool(record.search_count(fields.Domain(domain) & fields.Domain("id", "=", record.id)))
        return {"id": record.id, "display_name": record.display_name, "fits": fits}

    # noinspection PyMethodMayBeStatic,PyUnusedLocal
    @api.model
    def _find_field_record(self, res_model: str, code: str) -> models.BaseModel | None:
        return None

    @api.model
    def record_firmware(self, product_id: int, station: str, reading: dict) -> dict[str, str]:
        self._check_staff()
        if not self.env["ir.config_parameter"].sudo().get_bool("direct_scanner.enabled"):
            return {"status": "unknown"}
        return self.env["direct.scanner.device"]._record_reading(product_id, station, reading)

    @api.model
    def setup_guides(self) -> list[dict]:
        self._check_staff()
        company = self.env.company
        company_models = company.direct_scanner_model_id | company.direct_scanner_other_model_ids.sorted()
        other_models = self.env["direct.scanner.model"].search([("id", "not in", company_models.ids)])
        return [
            {**scanner_model._setup_steps(), "is_company_model": scanner_model in company_models}
            for scanner_model in company_models | other_models
        ]
