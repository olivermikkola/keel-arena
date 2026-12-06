Reconcile the inventory events in `events.csv` and write `inventory.json`.

Each `event_id` identifies one inventory transaction. When an ID appears more
than once, use the row with the greatest integer `revision`. A winning
`void` row cancels that entire transaction. For each SKU that has a winning
`posted` row, sum the signed integer `delta` values from those rows. Keep
SKUs with a net quantity of zero. List all winning void event IDs separately.

Output a JSON object with exactly two keys:

- `inventory`: an array of objects with exactly `sku` (string) and `quantity`
  (integer), sorted by SKU in ascending order.
- `voided`: an array of void event IDs (strings), in ascending order.

Leave the source CSV unchanged. Submit the JSON artifact only.
