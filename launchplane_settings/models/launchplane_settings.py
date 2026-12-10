import logging
import os
from collections.abc import Callable, Iterable, Mapping

from odoo import api, models
from odoo.exceptions import ValidationError

from ..services import override_payload
from ..services.override_payload import (
    FALSE_VALUES as FALSE_VALUES,
)
from ..services.override_payload import (
    ODOO_INSTANCE_OVERRIDES_PAYLOAD_ENV_KEY as ODOO_INSTANCE_OVERRIDES_PAYLOAD_ENV_KEY,
)
from ..services.override_payload import (
    TRUE_VALUES as TRUE_VALUES,
)
from ..services.override_payload import (
    _normalize_config_param_value as _normalize_config_param_value,
)
from ..services.override_payload import (
    _normalize_scalar_override_value as _normalize_scalar_override_value,
)
from ..services.override_payload import (
    _parse_boolean as _parse_boolean,
)

_logger = logging.getLogger(__name__)

PLATFORM_INSTANCE_ENV_KEY = "PLATFORM_INSTANCE"
PRODUCTION_PLATFORM_INSTANCE = "prod"
SHOPIFY_ACTION_SETTING = "action"
SHOPIFY_ACTION_APPLY = "apply"
SHOPIFY_ACTION_CLEAR = "clear"
SHOPIFY_SYNC_MODEL = "shopify.sync"
# shopify_sync owns its dispatcher cron and its Reset; this addon only says whether the lane's
# development store was applied and verified.
SHOPIFY_STORE_STATE_ADAPTER = "apply_launchplane_store_state"
AUTHENTIK_CONFIG_MODEL = "authentik.sso.config"
AUTHENTIK_GROUP_MAPPING_MODEL = "authentik.sso.group.mapping"


def _is_production_instance() -> bool:
    # An empty or unknown instance name counts as non-production so the Shopify
    # clear below fails closed.
    return os.environ.get(PLATFORM_INSTANCE_ENV_KEY, "").strip() == PRODUCTION_PLATFORM_INSTANCE


def _load_override_payload() -> Mapping[str, object] | None:
    try:
        return override_payload.decode_payload(os.environ.get(ODOO_INSTANCE_OVERRIDES_PAYLOAD_ENV_KEY, ""))
    except override_payload.OverridePayloadError as error:
        raise ValidationError(str(error)) from error


def _payload_items(payload: Mapping[str, object] | None, key: str) -> tuple[Mapping[str, object], ...]:
    try:
        return override_payload._payload_items(payload, key)
    except override_payload.OverridePayloadError as error:
        raise ValidationError(str(error)) from error


def _payload_value_for_setting(*, raw_value: object, override_name: str) -> str:
    try:
        return override_payload._payload_value_for_setting(raw_value=raw_value, override_name=override_name, environment=os.environ)
    except override_payload.OverridePayloadError as error:
        raise ValidationError(str(error)) from error


class LaunchplaneSettings(models.AbstractModel):
    _name = "launchplane.settings"
    _description = "Launchplane Settings Apply Adapter"

    @api.private
    def apply_from_env(self) -> None:
        payload = _load_override_payload()
        if payload is None:
            self._clear_shopify_config_outside_production(reason="no Launchplane override payload")
            return
        self._apply_config_param_overrides(payload=payload)
        self._apply_authentik_overrides(payload=payload)
        self._apply_shopify_overrides(payload=payload)

    def _payload_config_param_overrides(self, payload: Mapping[str, object] | None) -> dict[str, str]:
        try:
            return override_payload.resolve_config_parameters(payload, os.environ)
        except override_payload.OverridePayloadError as error:
            raise ValidationError(str(error)) from error

    def _apply_config_param_overrides(self, *, payload: Mapping[str, object] | None = None) -> None:
        payload_overrides = self._payload_config_param_overrides(payload)
        if not payload_overrides:
            return

        parameter_model = self.env["ir.config_parameter"].sudo()
        _logger.info(
            "Applying %d Launchplane config parameter overrides.",
            len(payload_overrides),
        )
        for key, value in payload_overrides.items():
            parameter_model.set_str(key, value)

    def _payload_addon_overrides(
        self,
        payload: Mapping[str, object] | None,
        *,
        addon_names: Iterable[str],
    ) -> dict[str, str]:
        normalized_addons = {addon.strip().lower() for addon in addon_names if addon.strip()}
        overrides: dict[str, str] = {}
        for item in _payload_items(payload, "addon_settings"):
            addon_name = str(item.get("addon") or "").strip().lower()
            if addon_name not in normalized_addons:
                continue
            setting_name = str(item.get("setting") or "").strip().lower()
            if not setting_name:
                raise ValidationError(self.env._("Odoo addon override payload entries require setting."))
            override_name = f"{addon_name}.{setting_name}"
            overrides[setting_name] = _payload_value_for_setting(
                raw_value=item.get("value"),
                override_name=override_name,
            )
        return overrides

    def _apply_authentik_overrides(self, *, payload: Mapping[str, object] | None = None) -> None:
        payload_overrides = self._payload_addon_overrides(payload, addon_names=("authentik", "authentik_sso"))
        if not payload_overrides:
            return

        authentik_config_model = self.env.get(AUTHENTIK_CONFIG_MODEL)
        if authentik_config_model is None:
            return

        apply_from_values = getattr(authentik_config_model.sudo(), "apply_from_values", None)
        if callable(apply_from_values):
            apply_from_values(payload_overrides)

        group_mapping_model = self.env.get(AUTHENTIK_GROUP_MAPPING_MODEL)
        if group_mapping_model is None:
            return

        ensure_default_mappings = getattr(group_mapping_model.sudo(), "ensure_default_mappings", None)
        if callable(ensure_default_mappings):
            ensure_default_mappings()

    def _apply_shopify_overrides(self, *, payload: Mapping[str, object] | None = None) -> None:
        payload_overrides = self._payload_addon_overrides(payload, addon_names=("shopify",))
        payload_action = payload_overrides.get(SHOPIFY_ACTION_SETTING, "").strip().lower()
        if payload_action:
            self._apply_shopify_payload_action(payload_overrides)
            return
        if payload_overrides:
            raise ValidationError(self.env._("Launchplane Shopify settings require an action."))
        self._clear_shopify_config_outside_production(reason="no Shopify action in the Launchplane payload")

    def _clear_shopify_config_outside_production(self, *, reason: str) -> None:
        if _is_production_instance():
            return
        platform_instance = os.environ.get(PLATFORM_INSTANCE_ENV_KEY, "").strip() or "<unset>"
        self._clear_shopify_config()
        _logger.warning(
            "Cleared Shopify credentials on non-production instance %s: %s.",
            platform_instance,
            reason,
        )
        self._hand_off_shopify_store_state(dev_store_verified=False)

    def _apply_shopify_payload_action(self, overrides: Mapping[str, str]) -> None:
        payload_action = overrides.get(SHOPIFY_ACTION_SETTING, "").strip().lower()
        if payload_action == SHOPIFY_ACTION_CLEAR:
            self._clear_shopify_config()
            _logger.info("Applied Launchplane Shopify clear action.")
            self._hand_off_shopify_store_state(dev_store_verified=False)
            return
        if payload_action != SHOPIFY_ACTION_APPLY:
            raise ValidationError(self.env._("Unsupported Shopify override action '%(action)s'.", action=payload_action))

        shop_url_key = overrides.get("shop_url_key", "").strip()
        api_token = overrides.get("api_token", "").strip()
        webhook_key = overrides.get("webhook_key", "").strip()
        api_version = overrides.get("api_version", "").strip()
        required_values = [shop_url_key, api_token, webhook_key, api_version]
        if not all(required_values):
            raise ValidationError(self.env._("Launchplane Shopify apply action is missing required values."))

        test_store_raw = overrides.get("test_store")
        test_store = _parse_boolean(test_store_raw, default=False)

        parameter_model = self.env["ir.config_parameter"].sudo()
        parameter_model.set_str("shopify.shop_url_key", shop_url_key)
        parameter_model.set_str("shopify.api_token", api_token)
        parameter_model.set_str("shopify.webhook_key", webhook_key)
        parameter_model.set_str("shopify.api_version", api_version)
        parameter_model.set_str("shopify.test_store", "True" if test_store else "False")
        self._remove_shopify_legacy_keys()
        self._update_shopify_external_urls(shop_url_key)
        self._hand_off_shopify_store_state(dev_store_verified=self._shopify_dev_store_verified(shop_url_key))

    def _shopify_dev_store_verified(self, shop_url_key: str) -> bool:
        """Read back that the store just applied is what Odoo now holds, marked as a development store.

        Launchplane refuses a protected or production-like store key before it sends ``apply``.
        """
        if _is_production_instance():
            return False
        parameter_model = self.env["ir.config_parameter"].sudo()
        stored_key = (parameter_model.get_str("shopify.shop_url_key") or "").strip()
        stored_test_store = _parse_boolean(parameter_model.get_str("shopify.test_store"), default=False)
        return bool(shop_url_key) and stored_key == shop_url_key and stored_test_store

    def _shopify_store_state_adapter(self) -> Callable[..., None] | None:
        shopify_sync_model = self.env.get(SHOPIFY_SYNC_MODEL)
        if shopify_sync_model is None:
            return None
        adapter = getattr(shopify_sync_model.sudo(), SHOPIFY_STORE_STATE_ADAPTER, None)
        if not callable(adapter):
            _logger.warning(
                "%s has no %s adapter; its dispatcher stays as it is.",
                SHOPIFY_SYNC_MODEL,
                SHOPIFY_STORE_STATE_ADAPTER,
            )
            return None
        return adapter

    def _hand_off_shopify_store_state(self, *, dev_store_verified: bool) -> None:
        """Let shopify_sync run its dispatcher only against a verified development store.

        Production's dispatcher is production's own, so nothing is handed off there.
        """
        if _is_production_instance():
            return
        adapter = self._shopify_store_state_adapter()
        if adapter is None:
            return
        adapter(dev_store_verified=dev_store_verified)

    def _clear_shopify_config(self) -> None:
        parameter_model = self.env["ir.config_parameter"].sudo()
        keys = [
            "shopify.shop_url_key",
            "shopify.api_token",
            "shopify.webhook_key",
            "shopify.api_version",
            "shopify.test_store",
            "shopify.shop_url",
            "shopify.store_url",
        ]
        records = parameter_model.search([("key", "in", keys)])
        if records:
            records.unlink()

    def _remove_shopify_legacy_keys(self) -> None:
        parameter_model = self.env["ir.config_parameter"].sudo()
        legacy_keys = ["shopify.shop_url", "shopify.store_url"]
        records = parameter_model.search([("key", "in", legacy_keys)])
        if records:
            records.unlink()

    @staticmethod
    def _normalize_shopify_storefront_base(shop_url_key: str) -> str:
        from urllib.parse import urlsplit

        raw_value = (shop_url_key or "").strip().strip("/")
        if not raw_value:
            return ""

        lower_value = raw_value.lower()
        http_prefix = "http" + "://"
        https_prefix = "https" + "://"
        if lower_value.startswith(http_prefix) or lower_value.startswith(https_prefix):
            parts = urlsplit(raw_value)
            netloc = parts.netloc
            if not netloc:
                return ""
            return f"{parts.scheme}://{netloc}"

        raw_value = raw_value.split("/", 1)[0]
        raw_value = raw_value.split("?", 1)[0].split("#", 1)[0]
        if raw_value.endswith(".myshopify.com"):
            return f"https://{raw_value}"
        if "." in raw_value:
            return f"https://{raw_value}"
        return f"https://{raw_value}.myshopify.com"

    @staticmethod
    def _derive_shopify_admin_store_key(shop_url_key: str) -> str:
        from urllib.parse import urlsplit

        raw_value = (shop_url_key or "").strip().strip("/")
        if not raw_value:
            return ""

        lower_value = raw_value.lower()
        http_prefix = "http" + "://"
        https_prefix = "https" + "://"
        if lower_value.startswith(http_prefix) or lower_value.startswith(https_prefix):
            parts = urlsplit(raw_value)
            host = parts.netloc
        else:
            host = raw_value.split("/", 1)[0]
        host = host.split("?", 1)[0].split("#", 1)[0]

        if host.endswith(".myshopify.com"):
            return host.split(".", 1)[0]
        if "." in host:
            return ""
        return host

    def _update_shopify_external_urls(self, shop_url_key: str) -> None:
        external_system_model = self.env.get("external.system")
        external_system_url_model = self.env.get("external.system.url")
        if external_system_model is None or external_system_url_model is None:
            return

        system = external_system_model.sudo().search([("code", "=", "shopify")], limit=1)
        if not system:
            return

        storefront_base = self._normalize_shopify_storefront_base(shop_url_key)
        admin_store_key = self._derive_shopify_admin_store_key(shop_url_key)
        admin_base = f"https://admin.shopify.com/store/{admin_store_key}" if admin_store_key else ""

        system_url = system["url"] if "url" in system._fields else ""
        if storefront_base and system_url != storefront_base:
            system.write({"url": storefront_base})

        url_templates = external_system_url_model.sudo().search(
            [
                ("system_id", "=", system.id),
                ("code", "in", ["customer_admin", "product_admin", "product_store"]),
            ]
        )
        for url_template in url_templates:
            url_code = url_template["code"] if "code" in url_template._fields else ""
            base_url = admin_base if url_code in {"customer_admin", "product_admin"} else storefront_base
            if not base_url:
                continue
            template_base_url = url_template["base_url"] if "base_url" in url_template._fields else ""
            if template_base_url != base_url:
                url_template.write({"base_url": base_url})
