# Urdu Language

This addon registers Urdu (Pakistan) as an inactive language. In **Settings**, choose **Add Languages** and activate **Urdu / اردو**. Staff can then select it in **My Preferences**. Odoo reads Urdu catalogs named `ur.po` from the installed modules.

## Retire the addon when Odoo registers Urdu

On a disposable copy of the target database, check the new Odoo image's Urdu locale code and external ID before upgrading. If it uses `ur_PK`, bind the upstream external ID to the existing Urdu record before loading the new base data. Remove this addon's external ID in the migration before uninstalling the addon so Odoo preserves the record. If upstream uses a different code, migrate saved user and contact language values and other language defaults to the upstream locale before retiring the old record.

Prove the upgrade and uninstall on that copy. Check that Urdu is still active where it was enabled, existing users and contacts keep Urdu, and Preferences and translations work on the new image.
