# Pricing and stock semantics, per shop

Read when you rely on a shop's price, struck-through price, member price, stock flag or
delivery time for a recommendation. `SKILL.md` summarises the traps; this is the detail.

## Prices

`price_mkd` is what an ordinary online buyer pays today, VAT included, before delivery
fees and without any membership. `regular_price_mkd` is the struck-through figure, when a
shop shows one. Fees and card costs as of 2026-12-06:

| shop | `price_mkd` is | a struck-through price means | also watch |
|---|---|---|---|
| Setec | the club / web price every online buyer pays | "Редовна цена", shown on almost everything; not a deal signal by itself | delivery fee shown only at checkout |
| Neptun | the price without the loyalty card | nothing; Neptun strikes nothing through | `member_price_mkd` = haPPy card price, often much lower; the card is a one-off 150 MKD online (299 in store) |
| Tehnomarket | the "ONLINE" price where shown (7% below "SMART"), else "SMART": what the anonymous cart charges | an anchor price on most products | delivery 199 MKD; `smart_price_mkd` keeps the SMART price |
| Anhoch | the selling price | rare, genuine markdowns | delivery 230 MKD up to 5,000, 179 MKD above; pickup free |
| Neksio | "Цена со ДДВ" | rare, genuine temporary markdowns | |
| DDStore | the final price | a named, genuine promotion | `price_mkd` null = "ask for price"; one page can bundle several supplier offers (`detail` lists them); delivery 224 MKD, free from 6,000 |
| Hivetec | the current price | a permanent list price on nearly all products | free delivery over 4,500 MKD |
| Gjirafa50 / ZirafaMall | the displayed price | shown on most products; not a deal signal | prices can move during the day |
| Setra | the current price | (unused) | delivery from 150 MKD |
| Ananas | the price the listing's seller charges | a seller-set reference | `shipping_mkd` per listing for non-member buyers |

## Stock and delivery

Shop terms and thresholds as of 2026-12-06:

| shop | `in_stock` true means | how much / where | when |
|---|---|---|---|
| Setec | units > 0 somewhere (1–3 units = an order request Setec confirms by phone) | exact units; per-store units in `detail`, often just 1 | warehouse-only stock = order online, no pickup |
| Neptun | listings only contain orderable items; in `detail`, orderable online or held by a store | per-store yes/no in `detail` | up to 7 working days (300 MKD) or store pickup |
| Tehnomarket | orderable online | per-store yes/no for every location, in every listing | 2–7 working days, or store pickup |
| Anhoch | the online flag, which can flip within minutes | quantity capped at 10; per-store yes/no in `detail`; "Главен магацин" = warehouse, not a store | pickup in any store free |
| Neksio | quantity > 0 | exact quantity, one web figure | up to 72 h (working days) after confirmation; no online checkout, orders go by inquiry form or phone |
| DDStore | "1-3 дена" (at the distributor), "Во ДДСтор магацин" (own warehouse, same day) and a few low-stock labels. `null` = "Прашај за залиха" (unconfirmed). `false` includes "По нарачка" / "На барање" (multi-week supplier order) | no quantities | "1-3 дена" ≈ 2–8 working days door to door (distributor, then courier); every order is confirmed before payment |
| Hivetec | the in-stock flag; out-of-stock items stay listed | no quantities | 72 h after confirmation |
| Gjirafa50 / ZirafaMall | **orderable, not local stock** | local stock only with the "48h" badge (`--filter local-stock`) | supplier orders typically take 3–4+ weeks; `detail` gives the quote |
| Setra | the in-stock flag; `null` = backorder | no quantities | up to 4 working days |
| Ananas | seller-reported units > 0 (200 is a placeholder default on the own shop) | no per-store data | typically 3–6 days |
