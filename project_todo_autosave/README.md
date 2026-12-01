# To-Do Description Autosave

Install this addon with Odoo 20 Community's To-Do app. Odoo auto-installs it
alongside To-Do when both addons are available during installation. On an
existing database, update the app list and install `project_todo_autosave`.

Open an existing personal card from To-Do. Odoo saves its Description after
a short pause while the editor stays focused, including checklist ticks
and typed notes. During continuous typing it saves periodically. The save
uses the native collaborative editor, and editors whose changes have
already been shared can keep saving. Changes to other fields on the same
form are included.

If a newer edit to the Description conflicts with your edits, Odoo leaves
your draft in the open tab and warns you to copy it before reloading. A
direct update to the Description alerts anyone with that card open. The
card’s Version History holds earlier saves up to Odoo’s usual retention limit.
If a save is still pending when you close the tab, the browser asks whether
to leave. Stay in the tab to let Odoo finish saving or to copy your edits.
Choosing to leave can discard the unconfirmed changes on the form.

If Odoo highlights a field that needs attention, correct it and use Save to
resume autosave.
