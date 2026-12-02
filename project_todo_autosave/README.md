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
your draft in the open tab and warns you again on later edits until you
reload. Copy your draft before reloading. A direct update to the Description
alerts anyone with that card open. The card’s Version History holds earlier
saves up to Odoo’s usual retention limit.
When you close a tab with a pending edit, Odoo attempts an urgent save
and the browser asks whether to leave. Stay to verify the save or copy
your edits. The urgent save cannot confirm that the server accepted them.

If Odoo highlights a field that needs attention, correct it and use Save to
resume autosave.

An automated read-modify-write should read `description` and
`html_field_history_metadata` together, then send the latest Description
`revision_id` as `todo_description_revision` in the write context. Use `0`
when there is no Description history. If the revision has changed, read
the card again before applying the update. Keep the editor context flag
reserved for the To-Do form.
