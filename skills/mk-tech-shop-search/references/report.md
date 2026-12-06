# The HTML report

Read when a comparison or shortlist needs the HTML report. The order and principles in
`SKILL.md` ("Output") apply; this covers the template.

Start from `assets/report_template.html`: one accent colour, a system font
stack, light and dark via `prefers-color-scheme`.

- **Structure:** follow the order in `SKILL.md` ("Principles for both"). `.pick` cards for the
  recommendations, each opening with the product, offer and price; the
  "best if…" condition follows in the card's subdued `.when` line. Then a
  comparison table with a notes column, the caveats, and finally the
  remaining qualifying options. Drop or adapt any part that doesn't serve
  the query.
- **Columns:** adapt them to the product type, showing the specs that drive
  the decision.
- **Patterns:** keep the visual language. Tables compare products down
  columns; the `kv` list holds facts about one thing. If you're writing CSS
  to undo the template, you picked the wrong pattern. No gradients, shadows,
  animation or icons; right-align numbers with tabular figures.
