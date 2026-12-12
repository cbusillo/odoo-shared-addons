# Direct scanner

Inherit the root repository instructions. Read [README.md](README.md) before
changing the `_find_matches`, `_find_field_record`, `useDirectScan` or
`direct_scanner.screens` contract; products build on all four.

This addon owns the device connection, scan assembly, focus rules and the
question before opening a record. Products own code types, record access and
what each match opens.

- A dropped scan stays dropped. Never queue, replay or complete one later.
- Never send a direct scan to Odoo's `barcode` service or into a focused field.
- Tests use the simulated device in `static/tests/fake_scanner.js`. Match any
  new report layout to the maker's document or a capture from the device.
