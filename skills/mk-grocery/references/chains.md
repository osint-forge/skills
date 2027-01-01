# The chains

Checked on 2027-01-01. Retailers in North Macedonia with more than ten employees publish the
prices of every store on their website and update them each working day by 10:00.

| Chain | Stores | How it publishes | Traps |
|---|---|---|---|
| Vero | 17 | HTML pages `<store>_<n>.html`, 500 products each | "ден/парче" in the unit column is often a price per litre, so it is ignored |
| Ramstore | 36 | one page of about 6 MB per store | "ЛОЈАЛНОСТ" prices need card points: the regular price is used |
| KAM | 85 | one PDF per store, found with a POST to `/ShopsWeb/LoadShopList` | "1 гр = 438.00" is a mistake of the shop; `1,140` is 1140 MKD |
| Stokomak, Žito | 81, 95 | `proverkanaceni.mk`, 100 products per page | many products have no size in the name; Žito sorts its pages anew for each request, so they miss a fifth of the products and its search is used too |
| Elida | 41 | `proverkanaceni.mk` | stores are only numbered; `elida.com.mk` has the addresses, mostly Kumanovo, also Skopje, Štip and Sveti Nikole |
| Angro Marketing | 16 | `proverkanaceni.mk` | Bitola and Demir Hisar |
| Futura, Crvena Ruža | 27, 14 | `proverkanaceni.mk` | stores are only numbered, without addresses: Prilep; Strumica, Vasilevo and Radoviš. Several lists are empty. Futura starts from store 15, because its largest lists take about 45 seconds |
| DIM, ZUR | 27, 21 | `admin-ajax.php` of `ceni.zur.mk`, the whole list at once (its pages are sorted anew each time) | some letters are broken: `}` is Ќ, `` ` `` is Ж, `£` is Ч |
| SPAR | 60 | JSON API `api.prod.spar.mk` with search | most of the 75,000 rows are `available: 0`; names use an old keyboard code where `[` is Š, `^` is Č, `@` is Ž, `Q` is Lj and `W` is Nj |

Gifts and vouchers listed for 1 MKD or less are ignored. The whole list of a store is read once and kept for six hours (one hour when incomplete), so a second question does not
load the sites again. SPAR is searched word by word, because its list is too long to read.

The same product cost the same in two or more stores of a chain in at least 99% of cases, except
in ZUR (95%), Angro Marketing (96%), Futura (96%) and Crvena Ruža (89%). The range differs much more, so the script compares one store per chain. Some
stores, such as Ramstore in Štip and Strumica, publish an empty list, and on 2027-01-01 14 of Vero's 17 stores listed
only what was on promotion. So a list under 1000 products is not trusted: another store of the
chain is read, and the output says so.

## Left out

- **Kipper**: its `robots.txt` refuses AI crawlers.
- **Tinex**: its price site `ceni.tinex.mk` did not answer.
- **Reptil**: its price page forbids downloading and using the lists without consent.
- **KIT-GO**, **ALDA**: no price list found on their sites.
- **Tamaro** (Ohrid) and **Misa** (Struga) are on `proverkanaceni.mk` too, but their prices differ
  between stores (86% and 68% the same), so one store does not stand for the chain.

## Adding a chain

Write a function that returns its stores and one that returns `{"updated", "products"}`, add
both to `STORES` and `LISTS`, and its name and page to `NAMES` and `SITES`. A chain with stores
in a few towns only also goes into `LOCAL`; on `proverkanaceni.mk` that is all it needs besides the name and page. Build every row with
`product()`, which handles sizes, promotions and card prices. Read `robots.txt` first, and do
not work around a block.
