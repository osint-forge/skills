# mk-grocery

An agent skill that compares grocery prices in North Macedonian supermarkets, for one product
or a whole shopping list. The instructions for the agent are in [`SKILL.md`](SKILL.md).

Ask in your own words, in English or Macedonian: "where is this shopping list cheapest in
Karpoš?", "каде е најевтино млекото?", "what coffee is on promotion?".

## What it does

- Reads the price lists that the chains publish by law: Vero, Ramstore, KAM, Stokomak, Žito,
  DIM, ZUR, SPAR and Elida, and the local chains Angro Marketing (Bitola, Demir Hisar), Futura
  (Prilep) and Crvena Ruža (Strumica, Vasilevo, Radoviš) when you name one of their towns.
- Finds the stores near you and says which chains have none there.
- Adds up the list per chain, with what is missing, and finds the best pair of shops.
- Compares packs by price per kilogram or litre, and shows promotions with their end date.

It does not know what is on the shelf right now, and it cannot order anything.

## Install

```bash
npx skills add osint-forge/skills --skill mk-grocery
```

Or copy this directory into your agent's skills folder, for example
`~/.claude/skills/mk-grocery`.

## Requirements

- [uv](https://docs.astral.sh/uv/), or Python 3.13+. KAM publishes PDF files, which need `pypdf`:
  `uv run` installs it, otherwise run `python3 -m pip install pypdf`.
- Works on Windows, macOS and Linux.

## Network and files

| Host | Used for |
|---|---|
| `pricelist.vero.com.mk` | Vero |
| `ramstore.com.mk` | Ramstore |
| `kam.com.mk` | KAM |
| `stokomak.proverkanaceni.mk`, `zito.proverkanaceni.mk` | Stokomak, Žito |
| `dim.marketceni.mk`, `ceni.zur.mk` | DIM, ZUR |
| `api.prod.spar.mk` | SPAR |
| `elida.proverkanaceni.mk`, `elida.com.mk` | Elida and the addresses of its stores |
| `angromarketing.proverkanaceni.mk`, `futura.proverkanaceni.mk`, `crvenaruza.proverkanaceni.mk` | Angro Marketing, Futura, Crvena Ruža |

Price lists are kept for six hours (incomplete ones for one hour) in the user's cache folder
(`mk-grocery`), or in the folder that `MK_GROCERY_CACHE` names. Your shopping list stays on
your computer, except that the sites of SPAR and Žito are
searched for one or more words of each item.

## Development

```bash
uv run tests/mk-grocery/test_grocery.py
```
