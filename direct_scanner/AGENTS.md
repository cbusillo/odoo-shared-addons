# Direct scanner

Inherit the root repository instructions. Read [README.md](README.md) before
changing the `_find_matches`, `_find_field_record`, `useDirectScan`,
`withDirectScans` or `withScanFill` contract; products build on all five.

This addon owns the device connection, scan assembly, focus rules and the
question before opening a record. Products own code types, record access and
what each match opens.

- A refused or interrupted scan stays refused. Never replay or complete one
  later. Accepted scans run one at a time, in arrival order, on the screen they
  arrived on. A held scan runs only when staff choose it.
- Never send a direct scan to Odoo's `barcode` service or into a focused field.
- Patch no Odoo component, controller, field or service. A screen or field
  takes scans only when a product's view `js_class` or field `widget` opts in.
- Tests use the simulated device in `static/tests/fake_scanner.js`. Match any
  new report layout to the maker's document or a capture from the device.
