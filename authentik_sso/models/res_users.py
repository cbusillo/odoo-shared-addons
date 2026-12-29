import hmac
import html
import json
import logging
from typing import Literal
from uuid import uuid4

import requests
from odoo import Command, api, fields, models
from odoo.addons.auth_signup.models.res_users import SignupError
from odoo.exceptions import AccessDenied, UserError
from odoo.http import request
from odoo.tools import SQL, single_email_re

from .authentik_config import (
    AUTHENTIK_CALLBACK_MODE_PARAM,
    AUTHENTIK_CALLBACK_MODES,
    AUTHENTIK_GROUP_CLAIM_PARAM,
    AUTHENTIK_LOGIN_CLAIMS_PARAM,
    AUTHENTIK_NAME_CLAIMS_PARAM,
    AUTHENTIK_NONCE_SESSION_KEY,
    AUTHENTIK_PROVIDER_NAME_PARAM,
    AUTHENTIK_USER_ID_CLAIMS_PARAM,
    DEFAULT_GROUP_CLAIM,
    DEFAULT_LOGIN_CLAIMS,
    DEFAULT_NAME_CLAIMS,
    DEFAULT_PROVIDER_NAME,
    DEFAULT_USER_ID_CLAIMS,
    EXISTING_USER_MODE,
    PROVISION_MODE,
    PROVISION_ONCE_MODE,
)
from .id_token import NoRsaSigningKey, authentik_issuer_prefix, is_authentik_authorize_endpoint, verified_id_token_claims

_logger = logging.getLogger(__name__)

KEY_REQUEST_TIMEOUT_SECONDS = 10

DEFAULT_AUTHENTIK_USER_ID_CLAIMS = tuple(DEFAULT_USER_ID_CLAIMS.split(","))
DEFAULT_AUTHENTIK_LOGIN_CLAIMS = tuple(DEFAULT_LOGIN_CLAIMS.split(","))
DEFAULT_AUTHENTIK_NAME_CLAIMS = tuple(DEFAULT_NAME_CLAIMS.split(","))


def _split_claims(raw_value: str | None, *, default: tuple[str, ...]) -> tuple[str, ...]:
    if raw_value is None:
        return default
    cleaned = tuple(item.strip() for item in raw_value.split(",") if item.strip())
    return cleaned or default


class ResUsers(models.Model):
    _inherit = "res.users"
    _authentik_callback_mode: str | None = None
    authentik_exclusive_internal = fields.Boolean(copy=False, groups="base.group_system")
    authentik_session_key = fields.Char(readonly=True, copy=False, groups=fields.NO_ACCESS)

    def write(self, vals: "odoo.values.res_users") -> Literal[True]:
        result = super().write(vals)
        oauth_identity_fields = {"oauth_access_token", "oauth_provider_id", "oauth_uid"}
        if not oauth_identity_fields.isdisjoint(vals) and "authentik_session_key" not in vals:
            linked_users = self.sudo().filtered("authentik_session_key")
            if linked_users:
                linked_users.authentik_session_key = False
        return result

    @api.model
    def _get_invalidation_fields(self) -> set[str]:
        return super()._get_invalidation_fields() | {"authentik_session_key"}

    def _get_session_token_query_params(self) -> dict[str, SQL]:
        params = super()._get_session_token_query_params()
        credential = SQL.identifier(self._table, "oauth_access_token")
        session_key = SQL.identifier(self._table, "authentik_session_key")
        lasting_credential = SQL(
            """CASE WHEN %(credential)s <> '' AND %(session_key)s <> '' THEN %(session_key)s ELSE %(credential)s END
               AS oauth_access_token""",
            credential=credential,
            session_key=session_key,
        )
        code, values, to_flush = params["select"]._sql_tuple
        params["select"] = SQL(
            code.replace(credential._sql_tuple[0], lasting_credential._sql_tuple[0]), *values, to_flush=to_flush
        )
        return params

    def _authentik_signin_values(self, access_token: str) -> "odoo.values.res_users":
        return {"oauth_access_token": access_token, "authentik_session_key": self.sudo().authentik_session_key or uuid4().hex}

    def _resolve_authentik_template_user(self) -> "odoo.model.res_users":
        template_user = self.env.ref(
            "authentik_sso.authentik_template_user",
            raise_if_not_found=False,
        )
        return template_user.exists() if template_user else self.env["res.users"]

    def _create_user_from_template(self, values: "odoo.values.res_users") -> "odoo.model.res_users":
        if self.env.context.get("authentik_signup_user_type") == "internal":
            template_user = self._resolve_authentik_template_user()
            if template_user:
                if not values.get("login"):
                    raise ValueError(self.env._("Signup: no login given for new user"))
                if not values.get("partner_id") and not values.get("name"):
                    raise ValueError(self.env._("Signup: no name or partner given for new user"))
                if "signature" not in values:
                    signature_name = values.get("name")
                    if signature_name:
                        safe_name = html.escape(str(signature_name))
                        values["signature"] = f"<div>{safe_name}</div>"
                    else:
                        values["signature"] = False
                values["active"] = True
                try:
                    with self.env.cr.savepoint():
                        user = template_user.with_context(no_reset_password=True).copy(values)
                        self.env.flush_all()
                        return user
                except Exception as error:
                    raise SignupError(str(error)) from error
            _logger.warning("Authentik template user not found; falling back to default template user.")
        return super()._create_user_from_template(values)

    @api.model
    def _signup_create_user(self, values: "odoo.values.res_users") -> "odoo.model.res_users":
        signup_user_type = self.env.context.get("authentik_signup_user_type")
        if signup_user_type == "portal":
            email = values.get("email")
            if email and self.with_context(active_test=False).search_count(self._get_email_domain(email), limit=1):
                raise UserError(self.env._("Another user is already registered using this email address."))
        if signup_user_type in ("internal", "portal"):
            user = self._create_user_from_template(values)
            if signup_user_type == "internal" and not values.get("tz") and not (values.get("partner_id") and user.tz):
                template_user = self._resolve_authentik_template_user()
                company = user.company_id
                user.tz = template_user.tz or company.tz or company.new({"country_id": company.country_id.id}).tz
            return user
        return super()._signup_create_user(values)

    def _authentik_setting(self, key: str, *, default: str) -> str:
        value = self.env["ir.config_parameter"].sudo().get_str(key) or ""
        cleaned = value.strip()
        return cleaned or default

    def _authentik_provider_name(self) -> str:
        return self._authentik_setting(AUTHENTIK_PROVIDER_NAME_PARAM, default=DEFAULT_PROVIDER_NAME)

    def _authentik_group_claim(self) -> str:
        return self._authentik_setting(AUTHENTIK_GROUP_CLAIM_PARAM, default=DEFAULT_GROUP_CLAIM)

    def _authentik_user_id_claims(self) -> tuple[str, ...]:
        return _split_claims(
            self._authentik_setting(AUTHENTIK_USER_ID_CLAIMS_PARAM, default=DEFAULT_USER_ID_CLAIMS),
            default=DEFAULT_AUTHENTIK_USER_ID_CLAIMS,
        )

    def _authentik_login_claims(self) -> tuple[str, ...]:
        return _split_claims(
            self._authentik_setting(AUTHENTIK_LOGIN_CLAIMS_PARAM, default=DEFAULT_LOGIN_CLAIMS),
            default=DEFAULT_AUTHENTIK_LOGIN_CLAIMS,
        )

    def _authentik_name_claims(self) -> tuple[str, ...]:
        return _split_claims(
            self._authentik_setting(AUTHENTIK_NAME_CLAIMS_PARAM, default=DEFAULT_NAME_CLAIMS),
            default=DEFAULT_AUTHENTIK_NAME_CLAIMS,
        )

    @staticmethod
    def _claim_to_string(value: object) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned or None
        if isinstance(value, (list, tuple)) and value:
            first = value[0]
            if isinstance(first, str):
                cleaned = first.strip()
                return cleaned or None
        return None

    def _first_claim_value(self, payload: dict[str, object], claims: tuple[str, ...]) -> str | None:
        for claim in claims:
            value = self._claim_to_string(payload.get(claim))
            if value:
                return value
        return None

    def _normalize_authentik_validation(self, validation: dict[str, object]) -> dict[str, object]:
        normalized = dict(validation)
        user_id_value = self._first_claim_value(normalized, self._authentik_user_id_claims())
        if user_id_value:
            normalized.setdefault("user_id", user_id_value)

        login_value = self._first_claim_value(normalized, self._authentik_login_claims())
        if not login_value and user_id_value:
            login_value = user_id_value
        if login_value:
            normalized.setdefault("login", login_value)
            if "@" in login_value and not normalized.get("email"):
                normalized["email"] = login_value

        if not normalized.get("name"):
            given_name = self._claim_to_string(normalized.get("given_name"))
            family_name = self._claim_to_string(normalized.get("family_name"))
            combined_name = " ".join(part for part in (given_name, family_name) if part)
            if combined_name:
                normalized["name"] = combined_name
        if not normalized.get("name"):
            name_value = self._first_claim_value(normalized, self._authentik_name_claims())
            if name_value:
                normalized["name"] = name_value
        if not normalized.get("name") and normalized.get("login"):
            normalized["name"] = normalized["login"]

        return normalized

    def _extract_authentik_groups(self, validation: dict[str, object]) -> set[str]:
        claim_key = self._authentik_group_claim()
        if not claim_key:
            return set()
        raw_groups = validation.get(claim_key)
        if not raw_groups:
            return set()
        if isinstance(raw_groups, str):
            candidates = [raw_groups]
        elif isinstance(raw_groups, (list, tuple, set)):
            candidates = [str(item) for item in raw_groups]
        else:
            return set()
        return {item.strip() for item in candidates if item and item.strip()}

    def _authentik_group_mappings(
        self, validation: dict[str, object]
    ) -> tuple["odoo.model.authentik_sso_group_mapping", "odoo.model.authentik_sso_group_mapping"]:
        mappings = self.env["authentik.sso.group.mapping"].sudo().search([("active", "=", True)])
        group_names = {name.casefold() for name in self._extract_authentik_groups(validation)}
        if not group_names:
            return mappings, mappings.filtered("is_fallback")
        return mappings, mappings.filtered(
            lambda mapping: not mapping.is_fallback and (mapping.authentik_group or "").casefold() in group_names
        )

    def _authentik_portal_groups(self, matching_mappings: "odoo.model.authentik_sso_group_mapping") -> "odoo.model.res_groups":
        groups = matching_mappings.filtered(lambda mapping: not mapping.is_fallback).odoo_groups
        user_types = groups.all_implied_ids & groups._get_user_type_groups()
        if self.env.ref("base.group_portal") not in user_types:
            return groups.browse()
        if len(user_types) != 1:
            raise AccessDenied()
        return groups

    def _authentik_internal_target(self, groups: "odoo.model.res_groups") -> "odoo.model.res_groups":
        if not groups:
            raise AccessDenied()
        internal_group = self.env.ref("base.group_user")
        groups |= internal_group
        if (groups.all_implied_ids & groups._get_user_type_groups()) - internal_group:
            raise AccessDenied()
        return groups

    def _authentik_exclusive_internal_groups(
        self, matching_mappings: "odoo.model.authentik_sso_group_mapping"
    ) -> "odoo.model.res_groups":
        exclusive = matching_mappings.filtered("exclusive_internal")
        if not exclusive:
            return exclusive.odoo_groups
        if len(exclusive) != 1:
            raise AccessDenied()
        groups = self._authentik_internal_target(exclusive.odoo_groups)
        regular_group = self.env.ref("base.group_user_regular", raise_if_not_found=False)
        if regular_group and regular_group in groups.all_implied_ids:
            raise AccessDenied()
        return groups

    def _authentik_exclusive_entry_values(self, groups: "odoo.model.res_groups") -> "odoo.values.res_users":
        return {
            "group_ids": [Command.set(groups.ids)],
            "authentik_exclusive_internal": True,
            "action_id": self.default_get(["action_id"]).get("action_id", False),
        }

    def _write_authentik_exclusive_internal_role(
        self,
        oauth_user: "odoo.model.res_users",
        matching_mappings: "odoo.model.authentik_sso_group_mapping",
        exclusive_groups: "odoo.model.res_groups",
        signin_values: "odoo.values.res_users",
    ) -> bool:
        user = oauth_user.sudo()
        if not exclusive_groups and not user.authentik_exclusive_internal:
            return False
        if not user._is_internal():
            raise AccessDenied()
        groups = exclusive_groups
        if not groups:
            groups = self._authentik_internal_target(matching_mappings.filtered(lambda mapping: not mapping.is_fallback).odoo_groups)
        values = dict(signin_values)
        if exclusive_groups and not user.authentik_exclusive_internal:
            values.update(self._authentik_exclusive_entry_values(groups))
        elif groups != user.group_ids or bool(exclusive_groups) != user.authentik_exclusive_internal:
            values.update(group_ids=[Command.set(groups.ids)], authentik_exclusive_internal=bool(exclusive_groups))
        if "group_ids" in values and groups.all_implied_ids != user.all_group_ids:
            values["authentik_session_key"] = uuid4().hex
        with self.env.cr.savepoint():
            user.write(values)
        return True

    def _sync_authentik_groups(
        self,
        oauth_user: "odoo.model.res_users",
        validation: dict[str, object],
        provider_id: int,
    ) -> bool:
        provider = self.env["auth.oauth.provider"].sudo().browse(provider_id)
        if not provider or not provider.exists():
            return False
        if provider.name != self._authentik_provider_name():
            return False
        mappings, matching_mappings = self._authentik_group_mappings(validation)
        portal_groups = self._authentik_portal_groups(matching_mappings)
        if oauth_user._is_portal() != bool(portal_groups):
            raise AccessDenied()
        if not mappings:
            _logger.warning("Authentik group mapping skipped; no mappings configured.")
            return False

        target_group_ids = set(matching_mappings.odoo_groups.ids)
        if not portal_groups:
            base_user_group = self.env.ref("base.group_user", raise_if_not_found=False)
            if not base_user_group or not base_user_group.exists():
                _logger.warning("Authentik group mapping skipped; base user group not found.")
                return False
            target_group_ids.add(base_user_group.id)

        managed_group_ids = set(mappings.odoo_groups.ids)
        commands = [Command.link(group_id) for group_id in target_group_ids]
        for group_id in managed_group_ids - target_group_ids:
            commands.append(Command.unlink(group_id))

        user = oauth_user.sudo()
        previous_groups = user.all_group_ids
        user.write({"group_ids": commands})
        return user.all_group_ids != previous_groups

    def _find_existing_authentik_user(
        self, provider: int, subject: str, validation: dict[str, object], *, portal: bool
    ) -> "odoo.model.res_users":
        users = self.with_context(active_test=False)
        user_type = self.env.ref("base.group_portal" if portal else "base.group_user")
        linked = users.search([("oauth_provider_id", "=", provider), ("oauth_uid", "=", subject)])
        if linked:
            if not linked.active or user_type not in linked.all_group_ids:
                raise AccessDenied()
            return linked
        if portal:
            raise AccessDenied()

        email = validation.get("email")
        if (
            validation.get("email_verified") is not True
            or not isinstance(email, str)
            or not single_email_re.fullmatch(email.strip())
        ):
            raise AccessDenied()
        address = email.strip().casefold()
        candidates = users.search([("active", "=", True), ("share", "=", False)]).filtered(
            lambda user: address in ((user.login or "").casefold(), (user.email or "").casefold())
        )
        if len(candidates) != 1 or candidates.oauth_uid or candidates.oauth_provider_id:
            raise AccessDenied()
        return candidates

    @api.model
    def auth_oauth(self, provider: int, params: dict[str, str]) -> tuple[str, str, str]:
        provider_record = self.env["auth.oauth.provider"].sudo().browse(provider)
        if provider_record.exists() and (
            provider_record.name == self._authentik_provider_name()
            or is_authentik_authorize_endpoint(provider_record.auth_endpoint or "")
        ):
            self._require_id_token_for_this_site(provider_record, params)
        return super().auth_oauth(provider, params)

    def _require_id_token_for_this_site(self, provider: "odoo.model.auth_oauth_provider", params: dict[str, str]) -> None:
        try:
            verified_id_token_claims(
                params.get("id_token"),
                params.get("access_token"),
                client_id=provider.client_id or "",
                issuer_prefix=authentik_issuer_prefix(provider.auth_endpoint or ""),
                published_keys=self._authentik_published_keys,
            )
        except NoRsaSigningKey as missing:
            _logger.error(
                "Authentik sign-in refused: application %s publishes no RSA signing key. "
                "Select an RSA signing key on its Authentik provider.",
                missing,
            )
            raise AccessDenied() from None
        except (ValueError, requests.RequestException) as refusal:
            _logger.warning("Authentik sign-in refused: %s.", refusal)
            raise AccessDenied() from None

    @staticmethod
    def _authentik_published_keys(url: str) -> object:
        response = requests.get(url, timeout=KEY_REQUEST_TIMEOUT_SECONDS)
        response.raise_for_status()
        return response.json()

    @api.model
    def _auth_oauth_validate(self, provider: int, access_token: str) -> dict[str, object]:
        provider_record = self.env["auth.oauth.provider"].sudo().browse(provider)
        if not provider_record.exists() or provider_record.name != self._authentik_provider_name():
            return super()._auth_oauth_validate(provider, access_token)
        # noinspection PyUnresolvedReferences
        session = request.session if request else {}
        expected_nonce = session.get(AUTHENTIK_NONCE_SESSION_KEY)
        if not isinstance(expected_nonce, str) or not expected_nonce:
            raise AccessDenied()
        validation = super()._auth_oauth_validate(provider, access_token)
        if not self._token_came_from_this_sign_in(validation, expected_nonce):
            raise AccessDenied()
        del session[AUTHENTIK_NONCE_SESSION_KEY]
        return validation

    @staticmethod
    def _token_came_from_this_sign_in(validation: dict[str, object], expected_nonce: str) -> bool:
        returned_nonce = validation.get("nonce")
        return isinstance(returned_nonce, str) and hmac.compare_digest(expected_nonce.encode(), returned_nonce.encode())

    @api.model
    def _auth_oauth_signin(
        self,
        provider: int,
        validation: dict[str, object],
        params: dict[str, str],
    ) -> str | None:
        provider_record = self.env["auth.oauth.provider"].sudo().browse(provider)
        is_authentik_provider = bool(provider_record.exists()) and provider_record.name == self._authentik_provider_name()
        normalized_validation = self._normalize_authentik_validation(validation) if is_authentik_provider else validation

        oauth_uid = normalized_validation.get("user_id")
        if not oauth_uid:
            _logger.warning(
                "OAuth validation missing user_id claim. Keys=%s",
                ", ".join(sorted(normalized_validation.keys())),
            )
            raise AccessDenied()
        portal_groups = self.env["res.groups"]
        exclusive_groups = self.env["res.groups"]
        matching_mappings = self.env["authentik.sso.group.mapping"]
        mode = None
        if is_authentik_provider:
            mode = self._authentik_callback_mode
            if mode is None:
                mode = self.env["ir.config_parameter"].sudo().get_str(AUTHENTIK_CALLBACK_MODE_PARAM, PROVISION_MODE)
            if mode not in AUTHENTIK_CALLBACK_MODES:
                raise AccessDenied()
            _, matching_mappings = self._authentik_group_mappings(normalized_validation)
            portal_groups = self._authentik_portal_groups(matching_mappings)
            exclusive_groups = self._authentik_exclusive_internal_groups(matching_mappings)
            if portal_groups and exclusive_groups:
                raise AccessDenied()
            if mode != PROVISION_MODE or portal_groups or exclusive_groups:
                if (
                    not provider_record.enabled
                    or json.loads(params["state"]).get("t")
                    or not isinstance(oauth_uid, str)
                    or not oauth_uid.strip()
                ):
                    raise AccessDenied()
                if mode == EXISTING_USER_MODE:
                    oauth_user = self._find_existing_authentik_user(provider, oauth_uid, validation, portal=bool(portal_groups))
                    signin_values = oauth_user._authentik_signin_values(params["access_token"])
                    if not oauth_user.oauth_uid:
                        signin_values.update(oauth_provider_id=provider, oauth_uid=oauth_uid)
                    if not self._write_authentik_exclusive_internal_role(
                        oauth_user, matching_mappings, exclusive_groups, signin_values
                    ):
                        oauth_user.write(signin_values)
                    return oauth_user.login

        oauth_uid = str(oauth_uid)
        oauth_user = self.search([("oauth_uid", "=", oauth_uid), ("oauth_provider_id", "=", provider)])
        if oauth_user:
            oauth_user.ensure_one()
            signin_values = {"oauth_access_token": params["access_token"]}
            if is_authentik_provider:
                signin_values = oauth_user._authentik_signin_values(params["access_token"])
            if mode == PROVISION_ONCE_MODE:
                if not (oauth_user._is_portal() if portal_groups else oauth_user._is_internal()):
                    raise AccessDenied
                oauth_user.write(signin_values)
                return oauth_user.login
            if not is_authentik_provider or not self._write_authentik_exclusive_internal_role(
                oauth_user, matching_mappings, exclusive_groups, signin_values
            ):
                if self._sync_authentik_groups(oauth_user, normalized_validation, provider):
                    signin_values["authentik_session_key"] = uuid4().hex
                oauth_user.write(signin_values)
            return oauth_user.login
        if self.env.context.get("no_user_creation"):
            return None

        token = json.loads(params["state"]).get("t")
        values = self._generate_signup_values(provider, normalized_validation, params)
        if is_authentik_provider:
            values["authentik_session_key"] = uuid4().hex
        if exclusive_groups:
            values.update(self._authentik_exclusive_entry_values(exclusive_groups))
        elif portal_groups:
            values["group_ids"] = [Command.set(portal_groups.ids)]
        signup_user_type = ("portal" if portal_groups else "internal") if is_authentik_provider else None
        try:
            with self.env.cr.savepoint():
                login, _ = self.with_context(authentik_signup_user_type=signup_user_type).signup(values, token)
                created_user = self.search([("login", "=", login)], limit=1)
                if exclusive_groups:
                    if not created_user or created_user.group_ids != exclusive_groups:
                        raise AccessDenied()
                elif created_user:
                    self._sync_authentik_groups(created_user, normalized_validation, provider)
                return login
        except (SignupError, UserError) as error:
            _logger.warning(
                "OAuth signup failed for provider %s. Validation keys=%s",
                provider,
                ", ".join(sorted(normalized_validation.keys())),
            )
            raise AccessDenied() from error
