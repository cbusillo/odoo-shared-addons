# Environment Banner

The Odoo backend shows “This is not production. Data you enter here can be
lost.” on testing, previews, local development and any other non-production
lane.

The addon reads the Odoo process's `PLATFORM_INSTANCE`. Launchplane sets it
for deployed lanes, and Odoo Devkit sets it for local runtimes. Only `prod`
hides the banner. A missing, blank or unrecognized value shows it.

Existing `environment_banner.enabled` and
`environment_banner.production_hostnames` database parameters have no effect.

The backend installable app uses the database's main company name. On `prod`,
a custom raster company logo appears in the PWA manifest and Safari touch
icon. The logo is centered on a white square and fits inside the maskable
safe area. An absent or default logo uses Odoo artwork. Other lanes use Odoo
artwork and add the lane to the app name. A missing lane reads
“Non-production.”

Installed apps may refresh their branding on the browser's schedule.
Uninstall and reinstall the app to pick up the new branding immediately.
