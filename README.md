# Shared Addons

## Purpose

- Hold reusable cross-client addons consumed by tenant workspaces.

## Direction and Contributing

The Director's [overall DIRECTION.md](https://github.com/cbusillo/direction/blob/HEAD/DIRECTION.md)
sets priorities, stop boundaries, and how pull requests land; this repository
has no separate direction file. [AGENTS.md](AGENTS.md) routes repository work
and review. Each addon's `AGENTS.md` holds its implementation guidance.

Workspace assembly and local runtime tooling belong to
[odoo-devkit](https://github.com/cbusillo/odoo-devkit). Tenant repositories own
assembled-environment validation and tenant-specific addons;
[Launchplane](https://github.com/cbusillo/launchplane) owns canonical runtime
configuration and release orchestration. Workflow facts and addon guide links
are in [`.github/github.json`](.github/github.json).

## Rules

- Shared addons must not depend on tenant-specific addons.
- Keep tenant-specific addons in tenant repos. Promote code here only when it
  is genuinely reusable across clients.

## Local Python inspections

Run `qualityGate.inspection.command` from [`.github/github.json`](.github/github.json)
with [agent-catalog's `inspect-python`](https://github.com/cbusillo/agent-catalog/blob/main/docs/python-inspection.md)
from this checkout. Record the result. Exit 0 means clean, 1 means findings,
and 2 means UNKNOWN. Resolve the reported cause before counting an UNKNOWN
run as inspection evidence.

The inspector runs `qualityGate.inspection.prepare` in its private copy.
For interactive PyCharm setup, run that prepare command in the exact checkout.
Preparation uses the addon-test workflow's Devkit revision and pinned Odoo
image. Docker Buildx exports the dependency source files without starting Odoo.

## Addon Inventory

- [`house_record_search`](#extend-record-search) finds contacts, products and sales orders from Ctrl+K and the Home app grid.

- [`purchase_vendor_quote`](purchase_vendor_quote/README.md) lets vendors quote prices from the emailed RFQ link on participating tenants.
- `purchase_rfq_privacy` keeps electronic order files and portal sidebar totals off RFQs until confirmation. It uses the quotation report for unconfirmed orders in the portal and auto-installs with Purchase UBL BIS 3. Include it in the release’s add-on installation list if Purchase UBL BIS 3 is already installed.

- [`repair_labor_timer`](repair_labor_timer/README.md) records actual repair time from the repair order.

- [`urdu_language`](urdu_language/README.md) makes Urdu available for activation in Odoo.

- [`website_consent_analytics`](website_consent_analytics/README.md) loads GA4 after native optional-cookie consent on selected websites.

- [`mail_resend_inbound`](mail_resend_inbound/README.md) hands mail received by Resend to Odoo's mail aliases.

- [`website_cover_preload`](website_cover_preload/README.md) starts loading the first native cover photo from the page head.

- [`website_site_editor`](website_site_editor/README.md) lets assigned editors maintain prepared website pages, navigation and site settings.

- [`web_hierarchy_d3`](web_hierarchy_d3/README.md): opt-in interactive chart for Odoo hierarchy views.
- [`account_label_text_safari`](account_label_text_safari/README.md) keeps the product arrow on invoice and order lines working in Safari.
- `authentik_sso_login` supplies the staff login view. Odoo installs this dependency when adding or upgrading Authentik, including on databases with Website already installed.
- `authentik_sso`: Authentik OAuth2/OpenID Connect provider setup and group
  mapping helpers. Configuration methods are reserved for trusted callers.
  A repeat Authentik sign-in keeps other Odoo sessions open. Applying changed
  Authentik group access at sign-in or clearing the OAuth token in Odoo
  revokes those sessions. Authentik validates the token at sign-in, and Odoo
  checks its own session state and access rules on subsequent requests. The
  first Authentik sign-in after this upgrade can end sessions created before
  the upgrade.
  An Authentik sign-in completes only in the browser session that started it.
  Odoo keeps a one-time nonce in that session and accepts the callback only
  when Authentik's userinfo for the token returns the same nonce. A sign-in
  page left open across this upgrade needs one retry.
  Odoo also accepts the callback only with an ID token that this site's
  Authentik application signed with RS256, issued to this site's client ID,
  for the same access token. Set an RSA signing key on the Odoo application's
  provider in Authentik before upgrading: without one, Odoo refuses every
  Authentik sign-in and logs an error naming the application.
  A product's test that drives the callback builds it with
  `SignedAuthentikCallback(provider)` from
  `odoo.addons.authentik_sso.tests.fixtures.id_tokens`:
  send `params(access_token, state)` inside `publishing_keys()`, and keep
  the session's nonce in the userinfo the test returns. The provider's
  `auth_endpoint` must be an Authentik `.../application/o/authorize/` address.
  On an Authentik settings apply, `callback_mode` defaults to `provision` for
  signup and group mapping. Portal requires an explicit group claim mapping
  whose only direct or implied user type is Portal. These accounts use Odoo's
  configured portal template. New accounts with missing or unmatched claims
  follow the staff provisioning rules. Switching between Portal and Internal
  requires an administrator to reconcile Odoo access before sign-in.

  On first staff provisioning, Odoo uses a valid browser timezone when one is
  available. Otherwise, the new user receives the staff template's timezone or
  the timezone of their assigned company.

  Set `callback_mode` to `existing_user` to link a verified email to the login
  or email of one active internal user. First linking trusts the provider to
  verify the current address and the Odoo account's login and email to identify
  its owner. These conditions must hold whenever a new identity links, including
  after an email change. A portal account requires an existing provider and
  subject link and the explicit portal mapping on every sign-in. Use `provision`
  for automatic creation of new portal accounts. Returning users sign in by
  provider and subject. This mode preserves groups for accounts outside the
  exclusive backend role flow. Existing-user callbacks, mapped portal
  provisioning, and exclusive backend provisioning refuse invitation and reset
  tokens. In an addon that depends on
  `authentik_sso`, declare `_authentik_callback_mode = "existing_user"` on
  its `res.users` extension.
  A code declaration takes precedence over the settings block on every lane.
  Without a declaration, an explicit `provision` or a new Authentik settings
  block omitting the selector restores provisioning. A payload without an
  Authentik block leaves the applied configuration in place. Unknown settings
  values fail validation. An unknown declared mode refuses Authentik sign-in.
  [Authentik email verification](https://docs.goauthentik.io/add-secure-apps/providers/oauth2/verify-email-address/)
  Other OAuth providers retain native signup, invitation, and portal-template
  behavior.

  Set `callback_mode` or the product's `_authentik_callback_mode` to
  `provision_once` to create accounts with the same initial groups as
  `provision`. Returning linked accounts keep the groups their administrator
  assigns in Odoo, including accounts created with an exclusive backend role.
  Linked portal users still require an explicit portal mapping at sign-in.
  Start Authentik users with their first Authentik sign-in. Accounts created in
  Odoo need their own Odoo sign-in. Use Odoo's invitation and password reset
  flows directly. Selecting `provision` again resumes group sync on sign-in.
  Exclusive roles replace the account's groups on sign-in in either other mode.

  For a restricted backend role, declare the product's Odoo group and its
  custom implied groups as light groups through Odoo's
  `res.groups._get_light_group_xmlids()`. Declare an active
  `authentik.sso.group.mapping` with `authentik_group` set to the explicit
  Authentik group name, `odoo_groups` set to the product role, and
  `exclusive_internal` set to true (Exclusive Backend Role in the mapping form).
  The role assigns exactly those direct groups plus `base.group_user`.
  Odoo still applies their native implications. `provision` and `existing_user`
  apply the role on each sign-in. `provision_once` applies it at account creation.
  Exclusive mappings take precedence over ordinary staff mappings. Entering the
  role uses Odoo's configured default home action. An empty
  or conflicting exclusive mapping, or one implying Regular User, Portal, or
  Public, refuses sign-in.

  In `existing_user` mode the account must still already exist as an internal
  user. With `provision` or `existing_user`, returning from an exclusive role
  to staff requires an explicit nonempty staff mapping that supplies the new groups.
  Missing and unmatched claims cannot return the account to staff defaults.
  The product owns its menus, model permissions, and record rules for the role.

  Set the database Boolean parameter `authentik_sso.staff_login_only` to true
  to send signed-out staff directly to the configured Authentik provider from
  `/odoo`, backend deep links, `/web`, and scoped app links. After sign-in,
  Odoo returns them to the requested backend destination. Without Website,
  Odoo's anonymous site root also leads to the backend. Staff entry shows an
  error if the provider is disabled or missing its Odoo configuration. Signing out of the backend leaves a
  confirmation and a button to sign in again. Provider callback errors return
  to Odoo's ordinary login form.

  Local administrators sign in with their existing credentials at `/web/login`.
  Direct login, website and portal destinations (including `/my`), invitation
  and reset links, and products using the default false setting retain their
  ordinary Odoo sign-in methods.

  Declare product defaults in the versioned product addon's XML data and list
  that file in its manifest. Odoo applies these native parameter setters on
  module install and update:

  ```xml
  <odoo>
      <function model="ir.config_parameter" name="set_bool" eval="('authentik_sso.staff_login_only', True)"/>
      <function model="ir.config_parameter" name="set_int" eval="('sessions.max_inactivity_seconds', 2592000)"/>
  </odoo>
  ```

  Products using the ordinary form can leave the Boolean unset. To turn it
  off after enabling it, set it to `False` on update. The two settings are
  independent. The integer sets about 30 days of inactivity database-wide,
  including portal accounts. Each browser profile keeps its own persistent
  cookie. Activity that refreshes the session renews the window, so an active
  session can last longer than 30 days. Scheduled cleanup removes stale
  session files by modification time. Where databases share one session
  directory, the shortest inactivity window can expire sessions for all of
  them. An absolute reauthentication interval at the identity provider is a
  separate provider policy.
- [`disable_odoo_online`](disable_odoo_online/README.md): skip the publisher-warranty
  phone-home call on self-hosted Odoo 20 Community.
- [`direct_scanner`](direct_scanner/README.md): off by default; sends scans from a
  USB scanner in HID POS mode straight to Odoo instead of typing them. Product
  addons add their code types and screens.
- `discuss_record_links`: Discuss/Chatter shortcuts for linking to business
  records.
- [`device_history`](device_history/README.md): preserve historical parsed
  device information when raw User-Agent telemetry is unavailable.
- [`environment_banner`](environment_banner/README.md): Client release reviews on Testing
  and a backend warning for non-production environments.
- `ebay_connector_core`: shared eBay identity, OAuth connection, and seller read client.
- `external_ids`: generic external-system identity and URL-link management
  under Settings → Technical in developer mode.
- `hr_employee_name_extended`: structured employee-name fields and formatting.
- [`house_standard`](house_standard/README.md): installs the house backend
  standard from the base image (MuK's Community backend theme and OCA's
  `document_page` wiki) and its
  defaults: contacts as cards, message panel below forms, an app-grid home and
  a choice of Light, Dark, or Follow the device.
- [`house_standard_hr`](house_standard/README.md#employee-hierarchy): styles the
  native employee hierarchy when Employees and House Standard are installed.
- `house_standard_smart_searches`: moves Smart Searches to Settings → Technical
  in developer mode. Odoo auto-installs the bridge when installing the second of
  House Standard and OCA Smart Searches. If a database already has both addons
  when this bridge first becomes available, include it in that release's addon
  installation list.
- [`launchplane_settings`](launchplane_settings/README.md): adapter for applying
  Launchplane-managed instance settings inside Odoo, with a pure installed
  payload projection for verified readers.
- [`launchplane_readonly`](launchplane_readonly/README.md): staff observer
  enforcement and owned read-only QA accounts. Tenant addons supply read access.
- `notification_permission_patch`: browser notification permission observer for
  the Odoo web client.
- [`printnode_direct_print`](printnode_direct_print/README.md): server-side
  personal printers by physical paper size, shared by report actions and save
  hooks, with submission after commit.
- [`project_todo_autosave`](project_todo_autosave/README.md): saves personal To-Do checklist ticks and notes while editing.
- [`product_numbering`](product_numbering/README.md): collision-aware product
  references and optional matching barcodes using OCA Product Sequence.
- [`staff_guides`](staff_guides/README.md) adds a staff training menu and approval workflow for product-owned Knowledge guides.

- `test_support`: shared fixtures, helpers and base cases, including vendor, purchase order, picking and quant factories that build through Odoo's own flows; carrier-factory callers declare `delivery` themselves.
- `transaction_utilities`: transaction and cron runtime-budget helpers.

## Addon CI

This branch targets Community 20 and the qualified image pinned in the workflow.
Existing Odoo 19 consumers retain their exact source pins until their tenant
conversion advances both image and addons. Native `ir.access` policies preserve
the existing groups and operations; the employee-name addon has no owned access
policy. Parameter values use native string accessors so literal boolean strings
and integration credential clearing keep their existing meanings.

Odoo 20's native cross-module HOOT runner selects the owned JS suites for
desktop and mobile; addon-specific Python JS runner bridges are unnecessary.
Browser fixtures use the native disposable filestore, preserving isolation
without forcing database-only binary storage. Shared tours rely on Odoo to close
each tour's own Chromium process and remove its temporary profile.

The Addon tests lane runs the complete owned-addon suite on every PR head,
main push and train branch, with two post-install workers. A separate disposable
database installs House Standard and then Website Sale and checks that public
signup stays closed. See the
[shared addon-CI guide](https://github.com/cbusillo/odoo-devkit/blob/main/docs/tooling/addon-ci.md)
for the runner contract. The focused local and complete CI commands in
[`.github/github.json`](.github/github.json) reuse the `addonOdoo` declaration
through `jq`. The pinned action validates that declaration, then invokes the
runner with its workflow inputs; the CI command describes the full runner
step, rather than executing the action or its separate new-comment style check. For exact CI reproduction, use a
separate devkit checkout at the action revision in the workflow.

Both fail on an Odoo WARNING or ERROR record that
[`.github/odoo-log-ignore.txt`](.github/odoo-log-ignore.txt) does not accept.
A test that logs one on purpose wraps it in Odoo's `mute_logger`; a warning our
code causes is fixed, not added to the file.

Export absolute `ODOO_DEVKIT_REPO`, `ADDON_TEST_OUTPUT` and `ADDON_TEST_ROOT`
paths. Read the community image from the same metadata used by CI.

```sh
export ADDON_TEST_IMAGE="$(jq -er '.qualityGate.test.addonImage' .github/github.json)"
```

Leave `ODOO_SHARED_ADDONS_REPO` unset, or export it as this task worktree's
`$PWD`, so dependencies come from the source under test.

Prepare a fresh selection immediately before each local run, for example:

```sh
mkdir -p "$(dirname "$ADDON_TEST_OUTPUT")"
export ADDON_TEST_ROOT="$(mktemp -d "$(dirname "$ADDON_TEST_OUTPUT")/focused-addons.XXXXXX")"
cp -R authentik_sso "$ADDON_TEST_ROOT/"
```

Copy each selected owned addon into that new directory; do not point the root
at one addon's directory, use host symlinks, or reuse stale copies after editing.
The local support root supplies dependencies from the current worktree. When
selecting `house_standard` locally, also copy the manifest-only
[House Standard test addon](.github/addon-test-support/house_standard_test_dependencies)
into `ADDON_TEST_ROOT`. It installs Audit Log, Passkeys, TOTP, Calendar, and CRM
for the neutralization tests. CI selects the full repository root and installs
the test addon through its support root. [Test rules](AGENTS.md#tests) own
safety-module selection.

## Extend record search

Install `house_record_search` alongside House Standard. It discovers contacts,
products and sales orders from the installed Odoo models. Ordinary result
matching uses each model's `name_search`, including any installed Smart
Searches configuration. Show all opens the kind's normal list, filtered by what
was typed through the search view's `name` field.

A product add-on can depend on `house_record_search` and its own model's
add-on, then extend the search kinds. Each kind has one group of results, with
closed records last. Lower `priority` values put groups first, followed by
stronger matches and lower sequences.

```text
from dataclasses import replace

from odoo import models

from odoo.addons.house_record_search.models import SearchKind


class RecordSearch(models.AbstractModel):
    _inherit = "house.record.search"

    def _search_kinds(self) -> dict[str, SearchKind]:
        kinds = super()._search_kinds()
        kinds["contacts"] = replace(kinds["contacts"], sequence=90)
        kinds["equipment"] = SearchKind(
            "example.equipment",
            self.env._("Equipment"),
            15,
            exact_fields=("name", "reference"),
            number_fields=("reference",),
            detail_fields=("location_id",),
            icon="inventory_2",
        )
        return kinds
```

Use `scope` for a fixed model subset. It applies to search and to the list
opened by Show all, so use a domain the web client can receive. Use
`list_action` for an existing native window action. A kind with a
`list_action` or `extra_matches` opens its list with a removable filter for the
typed text and any serializable match extension. Set `closed_order` to order exact and partial finished
matches by a model field, such as completion date.
Use `title_fields` to choose title segments in display order. Each segment
lists fallback fields, and the normal display name is the fallback for an
empty title. The main text and details use the same read checks. Set
`detail_limit` to include more than the first readable detail.
An `extra_matches(operator, term)` callback can supply another domain in the
searcher's environment, for example for identifiers kept on a related model.
It receives the raw term with either `=ilike` or `ilike`.

Use a `closed` Odoo domain and a translated `closed_label` to include and
mark older records. Set `exact_fields` for literal matches and `number_fields`
for identifiers with a numeric suffix. These fields supplement the model's
normal name search. Set `detail_fields` to an ordered tuple of character or
many-to-one fields. The first readable, nonempty value is shown beside the
name. `icon` takes an Odoo icon name.

For a focused local run, select `house_record_search` and copy
`.github/addon-test-support/house_record_search_test_dependencies` into
`ADDON_TEST_ROOT` to exercise the optional catalog and sales kinds.

## Shared style checks

The lint/format commands in [`.github/github.json`](.github/github.json) use
[the shared Ruff configuration](https://github.com/cbusillo/odoo-devkit/blob/main/docs/tooling/style-checks.md).
`ruff.toml` inherits that configuration; the existing `ODOO_DEVKIT_REPO`
override selects a task checkout. The pinned addon-test action owns CI execution.

## TLS lint

Run the `qualityGate.lint.tls` command in `.github/github.json` before a PR.
The TLS lint workflow runs five Ruff TLS rules and the repository's SSL-context
check on PRs, main and train branches. The local check scans tracked Python for
`check_hostname` assignments to `False` and `verify_mode` assignments to
`CERT_NONE`. Ruff findings fail the job even when a Ruff suppression is present.
Run the regression tests with the workflow's
[Test TLS checker step](.github/workflows/tls-lint.yml).

The shared SSL helper keeps verification enabled unless a site explicitly
disables it. Its single annotated exception records the approved private-path
Fishbowl compatibility decision; call sites need no duplicate comments. New
SSL-context exceptions need an `insecure-tls:` comment with a plain reason at
their choke point and a permanent decision link when applicable. These lint
commands parse source without connecting to a tenant, altering settings or
releasing an addon.

## Translation lint

Run the `qualityGate.lint.translation` command in `.github/github.json` before
a PR. The translation lint workflow runs only pylint-odoo's
`translation-required`, `translation-not-lazy` and `prefer-env-translation`
checks, because the JetBrains Odoo inspections do not check translation. Wrap
user-facing messages in `self.env._(...)` with named placeholders, as the
[shared style](https://github.com/cbusillo/codex-skills/blob/main/skills/references/python-odoo-style.md#strings-errors-and-logging)
says.

## Security reporting

Use the repository's [security policy](https://github.com/cbusillo/odoo-shared-addons/security/policy) to report a vulnerability.

Include the addon and Odoo version. Omit database dumps.

### Supported versions

Security fixes target the current `main` branch. There are no separate
supported release lines.

### Scope

Relevant reports include:

- access or record rules that show or change records for the wrong users;
- flaws in Authentik sign-in or group mapping;
- unsafe links, scripts, or redirects from record-link or external-ID
  features;
- settings being applied without the permission the addon expects; and
- dependency or GitHub Actions supply-chain problems.

Problems in Odoo itself should go to Odoo S.A., and problems in Authentik
should go to the Authentik project.
