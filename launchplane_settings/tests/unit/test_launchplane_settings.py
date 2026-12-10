import base64
import json
import os
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

from odoo.exceptions import ValidationError
from odoo.tools import mute_logger

from ...models.launchplane_settings import (
    ODOO_INSTANCE_OVERRIDES_PAYLOAD_ENV_KEY,
    PLATFORM_INSTANCE_ENV_KEY,
    PRODUCTION_PLATFORM_INSTANCE,
    _normalize_config_param_value,
    _parse_boolean,
)
from ..common_imports import common
from ..fixtures.base import UnitTestCase


@contextmanager
def _set_env(values: Mapping[str, str | None]) -> Iterator[None]:
    previous = {key: os.environ.get(key) for key in values}
    for key, value in values.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    try:
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


@common.tagged(*common.UNIT_TAGS)
class TestLaunchplaneSettings(UnitTestCase):
    @staticmethod
    def _payload_env(payload: Mapping[str, object]) -> dict[str, str]:
        encoded = base64.b64encode(json.dumps(payload, sort_keys=True).encode("utf-8")).decode("ascii")
        return {ODOO_INSTANCE_OVERRIDES_PAYLOAD_ENV_KEY: encoded}

    def _set_production_shopify_credentials(self) -> None:
        self.ConfigParameter.set_str("shopify.shop_url_key", "live-store")
        self.ConfigParameter.set_str("shopify.api_token", "live-token")
        self.ConfigParameter.set_str("shopify.webhook_key", "live-hook")

    def _assert_shopify_credentials_cleared(self) -> None:
        self.assertFalse(self.ConfigParameter.get_str("shopify.shop_url_key"))
        self.assertFalse(self.ConfigParameter.get_str("shopify.api_token"))
        self.assertFalse(self.ConfigParameter.get_str("shopify.webhook_key"))

    def _assert_production_shopify_credentials_kept(self) -> None:
        self.assertEqual(self.ConfigParameter.get_str("shopify.shop_url_key"), "live-store")
        self.assertEqual(self.ConfigParameter.get_str("shopify.api_token"), "live-token")
        self.assertEqual(self.ConfigParameter.get_str("shopify.webhook_key"), "live-hook")

    def test_normalize_config_param_value(self) -> None:
        self.assertEqual(_normalize_config_param_value(" true "), "True")
        self.assertEqual(_normalize_config_param_value("false"), "False")
        self.assertEqual(_normalize_config_param_value(" 123 "), "123")

    def test_normalize_config_param_value_preserves_json_like_values(self) -> None:
        self.assertEqual(_normalize_config_param_value("[1, 2]"), "[1, 2]")
        self.assertEqual(_normalize_config_param_value('{"mode": "test"}'), '{"mode": "test"}')
        self.assertEqual(_normalize_config_param_value("{not json}"), "{not json}")

    def test_parse_boolean(self) -> None:
        self.assertTrue(_parse_boolean(None, default=True))
        self.assertFalse(_parse_boolean(None, default=False))
        self.assertTrue(_parse_boolean("yes", default=False))
        self.assertFalse(_parse_boolean("0", default=True))

    def test_parse_boolean_uses_default_for_unknown_values(self) -> None:
        self.assertTrue(_parse_boolean("maybe", default=True))
        self.assertFalse(_parse_boolean("maybe", default=False))

    @mute_logger("odoo.addons.launchplane_settings.models.launchplane_settings")
    def test_apply_config_param_overrides_from_payload(self) -> None:
        payload = {
            "schema_version": 1,
            "config_parameters": [
                {
                    "key": "test.value",
                    "value": {
                        "source": "literal",
                        "value": False,
                    },
                }
            ],
            "addon_settings": [],
        }

        with _set_env(self._payload_env(payload)):
            self.Settings.apply_from_env()

        self.assertEqual(self.ConfigParameter.get_str("test.value"), "False")

    def test_apply_shopify_overrides_from_payload_secret_binding_env(self) -> None:
        payload = {
            "schema_version": 1,
            "config_parameters": [],
            "addon_settings": [
                {
                    "addon": "shopify",
                    "setting": "action",
                    "value": {"source": "literal", "value": "apply"},
                },
                {
                    "addon": "shopify",
                    "setting": "shop_url_key",
                    "value": {"source": "literal", "value": "typed-store"},
                },
                {
                    "addon": "shopify",
                    "setting": "api_token",
                    "value": {
                        "source": "secret_binding",
                        "secret_binding_id": "binding-shopify-token",
                        "environment_variable": "SHOPIFY_TOKEN_FROM_SECRET",
                    },
                },
                {
                    "addon": "shopify",
                    "setting": "webhook_key",
                    "value": {"source": "literal", "value": "hook"},
                },
                {
                    "addon": "shopify",
                    "setting": "api_version",
                    "value": {"source": "literal", "value": "2025-01"},
                },
                {
                    "addon": "shopify",
                    "setting": "test_store",
                    "value": {"source": "literal", "value": True},
                },
            ],
        }

        with _set_env(
            {
                **self._payload_env(payload),
                "SHOPIFY_TOKEN_FROM_SECRET": "token-from-secret",
            }
        ):
            self.Settings.apply_from_env()

        self.assertEqual(self.ConfigParameter.get_str("shopify.shop_url_key"), "typed-store")
        self.assertEqual(self.ConfigParameter.get_str("shopify.api_token"), "token-from-secret")
        self.assertEqual(self.ConfigParameter.get_str("shopify.webhook_key"), "hook")
        self.assertEqual(self.ConfigParameter.get_str("shopify.api_version"), "2025-01")
        self.assertEqual(self.ConfigParameter.get_str("shopify.test_store"), "True")

    def test_payload_shopify_settings_without_action_are_rejected(self) -> None:
        self.ConfigParameter.set_str("shopify.shop_url_key", "existing-store")
        payload = {
            "schema_version": 1,
            "config_parameters": [],
            "addon_settings": [
                {
                    "addon": "shopify",
                    "setting": "shop_url_key",
                    "value": {"source": "literal", "value": "other-store"},
                },
            ],
        }

        with _set_env(self._payload_env(payload)), self.assertRaises(ValidationError):
            self.Settings.apply_from_env()
        self.assertEqual(self.ConfigParameter.get_str("shopify.shop_url_key"), "existing-store")

    def test_apply_shopify_clear_action_from_payload(self) -> None:
        self.ConfigParameter.set_str("shopify.shop_url_key", "store")
        self.ConfigParameter.set_str("shopify.api_token", "token")
        self.ConfigParameter.set_str("shopify.webhook_key", "hook")
        self.ConfigParameter.set_str("shopify.api_version", "2025-01")

        payload = {
            "schema_version": 1,
            "config_parameters": [],
            "addon_settings": [
                {
                    "addon": "shopify",
                    "setting": "action",
                    "value": {"source": "literal", "value": "clear"},
                },
            ],
        }

        with _set_env(self._payload_env(payload)):
            self.Settings.apply_from_env()

        self.assertFalse(self.ConfigParameter.get_str("shopify.shop_url_key"))
        self.assertFalse(self.ConfigParameter.get_str("shopify.api_token"))
        self.assertFalse(self.ConfigParameter.get_str("shopify.webhook_key"))
        self.assertFalse(self.ConfigParameter.get_str("shopify.api_version"))

    def test_apply_from_env_rejects_invalid_payload(self) -> None:
        with _set_env({ODOO_INSTANCE_OVERRIDES_PAYLOAD_ENV_KEY: "not-base64"}), self.assertRaises(ValidationError):
            self.Settings.apply_from_env()

    @mute_logger("odoo.addons.launchplane_settings.models.launchplane_settings")
    def test_non_production_without_payload_clears_shopify_credentials(self) -> None:
        for platform_instance in ("testing", "", None):
            with self.subTest(platform_instance=platform_instance):
                self._set_production_shopify_credentials()
                with _set_env(
                    {
                        ODOO_INSTANCE_OVERRIDES_PAYLOAD_ENV_KEY: None,
                        PLATFORM_INSTANCE_ENV_KEY: platform_instance,
                    }
                ):
                    self.Settings.apply_from_env()

                self._assert_shopify_credentials_cleared()

    @mute_logger("odoo.addons.launchplane_settings.models.launchplane_settings")
    def test_non_production_payload_without_shopify_clears_shopify_credentials(self) -> None:
        self._set_production_shopify_credentials()
        payload = {
            "schema_version": 1,
            "config_parameters": [
                {"key": "test.value", "value": {"source": "literal", "value": "kept"}},
            ],
            "addon_settings": [],
        }

        with _set_env({**self._payload_env(payload), PLATFORM_INSTANCE_ENV_KEY: "testing"}):
            self.Settings.apply_from_env()

        self._assert_shopify_credentials_cleared()
        self.assertEqual(self.ConfigParameter.get_str("test.value"), "kept")

    def test_non_production_explicit_shopify_apply_is_kept(self) -> None:
        self._set_production_shopify_credentials()
        payload = {
            "schema_version": 1,
            "config_parameters": [],
            "addon_settings": [
                {"addon": "shopify", "setting": setting, "value": {"source": "literal", "value": value}}
                for setting, value in (
                    ("action", "apply"),
                    ("shop_url_key", "dev-store"),
                    ("api_token", "dev-token"),
                    ("webhook_key", "dev-hook"),
                    ("api_version", "2025-01"),
                    ("test_store", True),
                )
            ],
        }

        with _set_env({**self._payload_env(payload), PLATFORM_INSTANCE_ENV_KEY: "testing"}):
            self.Settings.apply_from_env()

        self.assertEqual(self.ConfigParameter.get_str("shopify.shop_url_key"), "dev-store")
        self.assertEqual(self.ConfigParameter.get_str("shopify.api_token"), "dev-token")
        self.assertEqual(self.ConfigParameter.get_str("shopify.webhook_key"), "dev-hook")

    def test_production_without_shopify_action_keeps_shopify_credentials(self) -> None:
        payload_without_shopify = {"schema_version": 1, "config_parameters": [], "addon_settings": []}
        for payload_env in (
            {ODOO_INSTANCE_OVERRIDES_PAYLOAD_ENV_KEY: None},
            self._payload_env(payload_without_shopify),
        ):
            with self.subTest(payload_present=payload_env[ODOO_INSTANCE_OVERRIDES_PAYLOAD_ENV_KEY] is not None):
                self._set_production_shopify_credentials()
                with _set_env({**payload_env, PLATFORM_INSTANCE_ENV_KEY: PRODUCTION_PLATFORM_INSTANCE}):
                    self.Settings.apply_from_env()

                self._assert_production_shopify_credentials_kept()

    @staticmethod
    def _shopify_apply_payload(*, shop_url_key: str = "dev-store", test_store: bool | None = True) -> dict[str, object]:
        settings: list[tuple[str, object]] = [
            ("action", "apply"),
            ("shop_url_key", shop_url_key),
            ("api_token", "dev-token"),
            ("webhook_key", "dev-hook"),
            ("api_version", "2025-01"),
        ]
        if test_store is not None:
            settings.append(("test_store", test_store))
        return {
            "schema_version": 1,
            "config_parameters": [],
            "addon_settings": [
                {"addon": "shopify", "setting": setting, "value": {"source": "literal", "value": value}}
                for setting, value in settings
            ],
        }

    @staticmethod
    def _shopify_clear_payload() -> dict[str, object]:
        return {
            "schema_version": 1,
            "config_parameters": [],
            "addon_settings": [{"addon": "shopify", "setting": "action", "value": {"source": "literal", "value": "clear"}}],
        }

    @contextmanager
    def _recorded_store_state(self) -> Iterator[MagicMock]:
        adapter = MagicMock()
        with patch.object(type(self.Settings), "_shopify_store_state_adapter", return_value=adapter):
            yield adapter

    def _handed_off_state(self, payload: Mapping[str, object] | None, platform_instance: str) -> MagicMock:
        payload_env = self._payload_env(payload) if payload is not None else {ODOO_INSTANCE_OVERRIDES_PAYLOAD_ENV_KEY: None}
        with (
            self._recorded_store_state() as adapter,
            _set_env({**payload_env, PLATFORM_INSTANCE_ENV_KEY: platform_instance}),
        ):
            self.Settings.apply_from_env()
        return adapter

    def test_verified_development_store_is_handed_to_shopify_sync_as_verified(self) -> None:
        self._set_production_shopify_credentials()

        adapter = self._handed_off_state(self._shopify_apply_payload(), "testing")

        adapter.assert_called_once_with(dev_store_verified=True)
        self.assertEqual(self.ConfigParameter.get_str("shopify.shop_url_key"), "dev-store")

    def test_store_without_test_store_is_not_a_verified_development_store(self) -> None:
        for test_store in (False, None):
            with self.subTest(test_store=test_store):
                adapter = self._handed_off_state(self._shopify_apply_payload(test_store=test_store), "testing")

                adapter.assert_called_once_with(dev_store_verified=False)

    def test_read_back_that_does_not_match_the_applied_store_is_not_verified(self) -> None:
        self.ConfigParameter.set_str("shopify.test_store", "True")
        self.ConfigParameter.set_str("shopify.shop_url_key", "some-other-store")

        with _set_env({PLATFORM_INSTANCE_ENV_KEY: "testing"}):
            self.assertFalse(self.Settings._shopify_dev_store_verified("dev-store"))
            self.assertFalse(self.Settings._shopify_dev_store_verified(""))
            self.assertTrue(self.Settings._shopify_dev_store_verified("some-other-store"))

    @mute_logger("odoo.addons.launchplane_settings.models.launchplane_settings")
    def test_clear_or_missing_shopify_settings_hand_off_an_unverified_store(self) -> None:
        payload_without_shopify = {"schema_version": 1, "config_parameters": [], "addon_settings": []}
        for label, payload in (
            ("clear action", self._shopify_clear_payload()),
            ("no Shopify action", payload_without_shopify),
            ("no payload", None),
        ):
            for platform_instance in ("testing", ""):
                with self.subTest(case=label, platform_instance=platform_instance):
                    self._set_production_shopify_credentials()

                    adapter = self._handed_off_state(payload, platform_instance)

                    adapter.assert_called_once_with(dev_store_verified=False)
                    self._assert_shopify_credentials_cleared()

    def test_production_dispatcher_is_never_handed_off(self) -> None:
        for label, payload in (
            ("apply", self._shopify_apply_payload(shop_url_key="live-store", test_store=False)),
            ("clear action", self._shopify_clear_payload()),
            ("no payload", None),
        ):
            with self.subTest(case=label):
                adapter = self._handed_off_state(payload, PRODUCTION_PLATFORM_INSTANCE)

                adapter.assert_not_called()

    def test_missing_shopify_sync_adapter_is_a_no_op(self) -> None:
        with (
            patch.object(type(self.Settings), "_shopify_store_state_adapter", return_value=None),
            _set_env({**self._payload_env(self._shopify_apply_payload()), PLATFORM_INSTANCE_ENV_KEY: "testing"}),
        ):
            self.Settings.apply_from_env()

        self.assertEqual(self.ConfigParameter.get_str("shopify.test_store"), "True")

    @mute_logger("odoo.addons.launchplane_settings.models.launchplane_settings")
    def test_authentik_callback_mode_apply_and_clear(self) -> None:
        if self.env.get("authentik.sso.config") is None:
            self.skipTest("Install authentik_sso to exercise its adapter.")

        def apply(settings: dict[str, str]) -> None:
            payload = {
                "addon_settings": [
                    {"addon": "authentik_sso", "setting": key, "value": {"source": "literal", "value": value}}
                    for key, value in settings.items()
                ]
            }
            with _set_env(self._payload_env(payload)):
                self.Settings.apply_from_env()

        provider = {"base_url": "https://auth.example.test", "client_id": "fixture-only"}
        parameter_name = "authentik_sso.callback_mode"
        apply(provider)
        self.assertEqual(self.ConfigParameter.get_str(parameter_name), "provision")
        for reset in ({"callback_mode": "provision"}, {}):
            apply({**provider, "callback_mode": "existing_user"})
            apply({})
            self.assertEqual(self.ConfigParameter.get_str(parameter_name), "existing_user")
            with self.assertRaises(ValidationError):
                apply({**provider, "callback_mode": "unknown"})
            self.assertEqual(self.ConfigParameter.get_str(parameter_name), "existing_user")
            apply({**provider, **reset})
            self.assertEqual(self.ConfigParameter.get_str(parameter_name), "provision")
