# Environment Banner

The Odoo backend shows “This is not production. Data you enter here can be
lost.” on testing, previews, local development and any other non-production
lane. While it is visible, it takes the place of Odoo's neutralized database
warning. The Odoo warning still appears on pages without the backend banner,
including sign-in.

The addon reads the Odoo process's `PLATFORM_INSTANCE`. Launchplane sets it
for deployed lanes, and Odoo Devkit sets it for local runtimes. Only `prod`
hides the banner and keeps Odoo's original menu bar and tab title. Testing
has a red menu bar. Previews and other non-production lanes have an orange
one. The lane name comes first in the tab title, for example “TESTING - Apps.”
A missing or blank lane uses “NON-PRODUCTION.”

Existing `environment_banner.enabled` and
`environment_banner.production_hostnames` database parameters have no effect.

The backend installable app uses the database's main company name. On `prod`,
a custom raster company logo appears in the PWA manifest and Safari touch
icon. The logo is centered on a white square, and its visible part fills the
maskable safe area. Empty space around the logo doesn't shrink it. An absent or
default logo keeps the icon from Odoo or from the product's own add-on. Other lanes use Odoo
artwork and add the lane to the app name. A missing lane reads
“Non-production.”

Installed apps may refresh their branding on the browser's schedule.
Uninstall and reinstall the app to pick up the new branding immediately.

## Client release reviews

On the exact `testing` lane, Launchplane can send a Client to
`/environment_banner/review#pass=<pass>&to=<path>`. The arrival page works
before sign-in. It stores the pass in this browser, clears the fragment, and
continues to a same-origin destination or `/odoo`. The route returns 404 in
other lanes.

Set `LAUNCHPLANE_ORIGIN` on Testing to the Launchplane HTTPS origin, such as
`https://launchplane.example.com`. With a pass, the Odoo backend reads
`/client-bar` there using the Authorization header and no cookies. It checks
when the tab regains focus and polls while a release is going live or waiting
for another backup. If the release missed its window, the bar says the old
version is still running. An unfamiliar stage shows only Launchplane's status
text, even when the response includes a timestamp, changes, or action links.
A missing message or a temporary failure hides the bar and keeps the pass for
a later check. An ended review clears the pass.

The first change list for a review opens automatically. Closing a finished
release keeps it closed in that browser. Accept and Reject save the open form
as Odoo does, then take the same tab to their own Launchplane address with the
current path, so Launchplane can bring the Client back. A form that can't be
saved keeps the Client on the page. Both buttons appear only when the release
is ready and both addresses are on the configured Launchplane origin. The
Client signs in and makes the decision in Launchplane. After a Reject, the bar
says thanks until the Client leaves that page.
