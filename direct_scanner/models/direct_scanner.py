from dataclasses import asdict, dataclass

from odoo import api, models
from odoo.exceptions import AccessError


@dataclass(frozen=True)
class ScanMatch:
    label: str
    action: dict


class DirectScanner(models.AbstractModel):
    _name = "direct.scanner"
    _description = "Direct scanner lookup"

    @api.model
    def find(self, code: str) -> list[dict]:
        if not self.env.user._is_internal():
            raise AccessError(self.env._("Scanning needs a staff account."))
        if not isinstance(code, str) or not code.strip():
            return []
        return [asdict(match) for match in self._find_matches(code.strip())]

    # noinspection PyMethodMayBeStatic,PyUnusedLocal
    @api.model
    def _find_matches(self, code: str) -> list[ScanMatch]:
        return []
