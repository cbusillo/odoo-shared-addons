# House Standard

Installing this addon gives a product the house backend standard that the
shared Odoo 20 base image provides: MuK's LGPL-3 Community backend theme,
`muk_web_theme`, with its `muk_web_*` dependencies; OCA's AGPL-3
`document_page` wiki pages, with `document_knowledge`; plus these defaults.

- Contacts open as cards first.
- Customer signup defaults to invitation-only at the database level and on
  installed websites, including when Website Sale is installed later. The first
  upgrade that applies each default logs any change from public signup. The
  Odoo.com Accounts button is hidden by default. If the first upgrade finds
  users linked to that provider, it preserves the
  provider setting and logs the number of linked users. Authentik, other
  configured providers and passkeys keep their existing behavior. Products
  can opt in to public signup or the Odoo.com button, and later upgrades
  preserve those choices.
- The message panel sits under the form. At install every internal user is
  set to Bottom, and new users start there; each person can switch to Side in
  My Preferences (MuK's Chatter Position).
- Users land on an app grid (the `Home` client action, path `/odoo/house-home`). At
  install it becomes the Home Action of every internal user who has none, and
  new users start with it; an admin can change a user's Home Action.
  The desktop apps button and the mobile menu's All Apps button open this same
  grid. On a phone, the top-left menu lists apps from Home and app sections
  when an app is open. App lists show the apps available to the signed-in user.
- In My Preferences, Appearance offers Light, Dark, and Follow the device.
  Light keeps the white top bar and sidebar and Odoo's plum accent. Dark uses
  MuK's palette. Follow the device reloads a clean page when the browser's
  color scheme changes. While you have unsaved form changes or are editing a
  list row, the new appearance takes effect the next time the page loads.
- Duration fields can be opened and edited on browsers without
  `Intl.DurationFormat`. Browsers that provide it use their native formatter.
- The search box shows Odoo's own dropdown arrow, which Odoo 20 otherwise shows
  only on touch screens.
- A user's or contact's default avatar shows the first and last initials of
  their name ("Jon Smith" shows JS), drawn the way Odoo draws guest avatars.
  Changing the name redraws it, so a duplicated user shows their own initials
  once renamed. Uploaded photos are never replaced. The upgrade to 20.0.1.11.0
  redraws avatars Odoo drew earlier, including those older Odoo versions drew,
  and leaves photos alone.

The theme, wiki, and OCA's AGPL-3 `web_dark_mode` ship in the base image
(cbusillo/odoo-docker). A product adopts the standard by pinning an image pair
that carries them and installing `house_standard`. Add a default here when
every product should get it. Keep product-specific choices in the product.

Installing or upgrading `house_standard` also installs the shared
[`environment_banner`](../environment_banner/README.md).

## House Assistant

Each database gets a **House Assistant** with a robot avatar. The shared name
makes the same role recognizable across products and lanes. Its archived user
has no assigned groups, password, email address, or sign-in credentials.

Agents post as the House Assistant only on preview and testing lanes, using
existing authorized server access. Agents never post as the House Assistant on
production. Follow the [guarded posting recipe for Discuss and record chatter](https://github.com/cbusillo/odoo-shared-addons/issues/289#issuecomment-7321935637).
Messages follow the database's normal mail settings.

On a testing or preview lane, a staff member's first sign-in opens a direct
chat from the House Assistant with one short opening message, so they can ask
questions there without waiting for an agent to reach out first. The lane must
agree in both `LAUNCHPLANE_RUNTIME_IDENTITY_JSON` and `PLATFORM_INSTANCE`:
the stable `testing` instance on `testing`, or a preview on `preview`.
Production, and any runtime that is not clearly testing or a preview, opens
nothing. Only active internal users created by an OAuth sign-in
get the chat; portal users, users an admin creates and anyone who already has
a chat with the House Assistant get nothing new. The House Assistant stays
archived, and a direct chat sends no email.

## Employee hierarchy

`house_standard_hr` styles Odoo's employee hierarchy for HR officers and
internal staff. Employee cards use the existing photos or Odoo's fallback
images. Department names and color bands identify teams, and the open branch
is marked on its card.

The companion installs automatically when House Standard and Employees are
installed together or either is newly installed alongside the other. On an
existing database with both installed, install `house_standard_hr` once
through the product's normal module installation path.
