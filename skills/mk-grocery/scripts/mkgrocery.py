#!/usr/bin/env python3
# /// script
# requires-python = ">=3.13"
# dependencies = ["pypdf"]
# ///
"""Compare grocery prices in North Macedonian supermarkets, for one product or a whole list.

The chains publish their daily prices by law. This reads one store per chain and keeps the
list for a few hours. Only KAM needs pypdf; without it the other chains still work.

  chains                     the chains and where their prices come from
  stores [TEXT]              stores, optionally only those matching a town, area or address
  search WORDS               one product across the chains
  basket ITEM...             a whole list: the total per chain, and the best pair of chains

An item is "[N x] words [size] [-unwanted]", for example: "2x млеко 1л -чоколадно"
"""
import argparse
import concurrent.futures
import functools
import hashlib
import html
import http.client
import io
import json
import os
import re
import statistics
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from datetime import datetime
from itertools import combinations
from pathlib import Path

KEEP_HOURS = 6  # the chains update once every working day, by 10:00
STALE_DAYS = 4  # a weekend and a holiday are fine
FULL_LIST = 1000  # some stores publish nothing, or only what is on promotion that day
NAMES = {"vero": "Vero", "ramstore": "Ramstore", "kam": "KAM", "stokomak": "Stokomak", "zito": "Žito",
         "dim": "DIM", "zur": "ZUR", "spar": "SPAR", "elida": "Elida", "angro": "Angro Marketing", "futura": "Futura",
         "ruza": "Crvena Ruža"}
# Chains in a few towns only: read when --near names one, and some do not say which store is where
LOCAL = {"angro": ("битола", "демир_хисар"), "futura": ("прилеп",), "ruza": ("струмица", "василево", "радовиш")}
SITES = {"vero": "https://pricelist.vero.com.mk/", "ramstore": "https://ramstore.com.mk/marketi/",
         "kam": "https://kam.com.mk/ceni-vo-marketi.nspx", "stokomak": "https://stokomak.proverkanaceni.mk/",
         "zito": "https://zito.proverkanaceni.mk/", "dim": "https://dim.marketceni.mk/", "zur": "https://ceni.zur.mk/",
         "spar": "https://spar.mk/pricelist", "elida": "https://elida.proverkanaceni.mk/", "angro": "https://angromarketing.proverkanaceni.mk/",
         "futura": "https://futura.proverkanaceni.mk/", "ruza": "https://crvenaruza.proverkanaceni.mk/"}
ELIDA_STORES = "https://elida.com.mk/Company/Contact"
SPAR_API = "https://api.prod.spar.mk/api/pricelists-web"
TOWNS = ("берово битола богданци валандово василево велес виница гевгелија гостивар градско дебар делчево демир_капија демир_хисар "
         "дојран кавадарци кичево кочани кратово крива_паланка крушево куманово македонски_брод македонска_каменица неготино "
         "облешево охрид пехчево прилеп пробиштип радовиш ресен росоман свети_николе струга струмица тетово чашка штип "
         "ново_село").split()
SKOPJE = ("скопје аеродром карпош центар чаир бутел гази_баба ѓорче горче кисела_вода к.вода драчево лисиче тафталиџе влае "
          "мичурин автокоманда сингелиќ капиштец водњанска буњаковец хиподром расадник козле радишани ченто железара "
          "стајковци хром маџари зелениково пржино симпо илинден топанско_поле сарај шуто").split()


class GroceryError(Exception):
    pass


class TooMany(Exception):
    pass


# --- text ---------------------------------------------------------------------------------

CYRILLIC = dict(zip("абвгдежзијклмнопрстуфхц", "abvgdezzijklmnoprstufhc")) | {
    "ѓ": "g", "ѕ": "dz", "љ": "l", "њ": "n", "ќ": "k", "ч": "c", "џ": "dz", "ш": "s"}
LATIN = {"š": "s", "č": "c", "ć": "c", "ž": "z", "đ": "g", "ḱ": "k", "ǵ": "g", "w": "v", "x": "ks", "q": "k", "ё": "e"}
LETTERS = str.maketrans(CYRILLIC | LATIN)
# Brands that are written by sound in Cyrillic
BRANDS = {"coca": "koka", "cola": "kola", "nescafe": "neskafe", "jacobs": "jakobs", "heineken": "hajneken", "colgate": "kolgejt"}
SPAR_LETTERS = str.maketrans({"[": "Š", "]": "Ḱ", "^": "Č", "@": "Ž", "\\": "Ǵ", "{": "š", "}": "ḱ", "~": "č", "`": "ž", "|": "ǵ"})
OTHER_LETTERS = str.maketrans({"£": "Ч", "}": "Ќ", "`": "Ж"})  # what DIM and ZUR leave of the same old code
SPAR_PAIRS = {"Q": "LJ", "W": "NJ", "X": "DZ", "Y": "DZ"}  # or the Latin letter, in a brand
TO_SPAR = str.maketrans(dict(zip("АБВГДЕЖЗЅИЈКЛЉМНЊОПРСТЌУФХЦЧЏШЃ", "ABVGDE@ZYIJKLQMNWOPRST]UFHC^X[\\"))
                        | {"Š": "[", "Č": "^", "Ž": "@", "Ḱ": "]", "Ǵ": "\\"})
UNITS = {"kgr": ("g", 1000), "kg": ("g", 1000), "gr": ("g", 1), "g": ("g", 1), "ml": ("ml", 1), "cl": ("ml", 10),
         "dl": ("ml", 100), "lit": ("ml", 1000), "l": ("ml", 1000)}
RANGE = re.compile(r"\d+(?:\.\d+)? ?- ?\d+(?:\.\d+)? ?(?:kgr|kg|gr|g|ml|l)(?![a-z])")  # diapers for 7-18 kg
SIZE = re.compile(r"(?<![\d.])(?:(\d{1,2})\s*[*/]\s*)?(\d+(?:\.\d+)?)\s*(kgr|kg|gr|g|ml|cl|dl|lit|l)(?![a-z])\.?"
                  r"(?:\s*\+\s*(\d+(?:\.\d+)?)\s*(kgr|kg|gr|g|ml|cl|dl|lit|l)(?![a-z]))?")
HALF = re.compile(r"(?<![\d.*/])([13])/([234]) ?(?=(?:kgr?|lit|l)(?![a-z]))")  # 1/2 l, but 6/1 l is six bottles
AMOUNT = r"(\d{1,3}(?: \d{3})+(?:[.,]\d{1,2})?|[\d.,]*\d)"
PIECES = re.compile(r"(?<![\d.])(\d{1,3})\s*/\s*1(?![\d.])|(?<![\d.])(\d{1,3})\s*(?:parcin\w*|parce|par|kom|kos|pcs)(?![a-z])")


def plain(text: object) -> str:
    return re.sub(r"\s+", " ", "".join(c if c.isprintable() else " " for c in str(text or ""))).strip()


def untagged(text: str) -> str:
    return plain(html.unescape(re.sub(r"<[^>]+>", " ", text)))


def letters(text: str) -> str:
    """Cyrillic and Latin spellings of one word become the same letters."""
    # SPAR writes 6h0.5L, but 48h50ml is how long a deodorant lasts
    text = re.sub(r"(?<=\d)(?: ?[xх×] ?|(?<!24)(?<!48)(?<!72)(?<!96)h)(?=\d)", "*", " ".join(text.lower().split()))
    return re.sub(r"(?<=\d),(?=\d)", ".", re.sub("[‐-―−]", "-", text)).translate(LETTERS)


@functools.cache  # every item of a list is compared with every product, and the lists are long
def words(text: str) -> tuple[str, ...]:
    text = re.sub(r"(?<=\d)(?=[a-z])|(?<=[a-z])(?=\d)", " ", letters(text))
    for pair, one in (("dzh", "dz"), ("sh", "s"), ("ch", "c"), ("zh", "z"), ("lj", "l"), ("nj", "n"), ("kj", "k"), ("gj", "g")):
        text = text.replace(pair, one)
    text = re.sub(r"([a-z])\1", r"\1", text)
    return tuple(BRANDS.get(w, w) for w in re.findall(r"[a-z]+\.?|\d+(?:\.\d+)?%?", text) if w.strip("."))


PACK = re.compile(r"\b(?:1 ?k|1 ?/ ?1|1 ?(?:kom|kos|pcs|parce))\b")
# Without "кг" in the name, these are packs of a kilogram too
PACKED = re.compile(r"\b(?:brasn|seker|sol\b|oriz|griz|jogurt|mlek|kafe|testenin|makaron|deterg|prasok)")


def by_weight(name: str, size: tuple | None) -> bool:
    """Cheese, meat and vegetables whose price is for a kilogram of any amount: no size in the name, only "кг" or nothing."""
    text = RANGE.sub(" ", letters(name))
    if not size or tuple(size) != ("g", 1000):
        return False
    return "refus" in text or not SIZE.search(text) and not PACK.search(text) and (bool(re.search(r"\bkgr?\b", text)) or not PACKED.search(text))


def egg_class(text: str) -> bool:
    """In "јајца 10/1 Л" the letter is the class of the eggs, not litres."""
    return "jajc" in text and bool(PIECES.search(text))


def size_of(text: str) -> tuple[str, float] | None:
    text = RANGE.sub(" ", re.sub(r"\s+", " ", letters(text)))
    text = HALF.sub(lambda m: f"{int(m[1]) / int(m[2]):.3f} ", text)
    if not egg_class(text) and (m := SIZE.search(text)):
        unit, factor = UNITS[m[3]]
        one = float(m[2]) * (1000 if factor == 1 and re.fullmatch(r"\d\.\d{3}", m[2]) else factor)  # 1.250 ml
        amount = one * int(m[1] or 1)
        if m[4] and UNITS[m[5]][0] == unit:
            amount += float(m[4]) * UNITS[m[5]][1]
        return (unit, amount) if amount else None
    if m := PIECES.search(text):
        count = int(m[1] or m[2])
        return ("pcs", float(count)) if count > 1 else None
    return ("g", 1000.0) if re.search(r"(?<!\d)(?<!\d )\bkgr?\b", text) else None


def size_from_unit_price(price: float, unit_price: str) -> tuple[str, float] | None:
    """Without a size in the name, "100 гр = 10.00" tells it. "1 гр = 438" is a mistake of the shop."""
    text = re.sub(r"[:\s]+", " ", unit_price.lower().translate(LETTERS))
    if m := re.search(r"\b(100|1) ?(kgr|kg|gr|g|ml|lit|l)\.? ?= ?" + AMOUNT, text):
        per, unit, value = int(m[1]), m[2], number(m[3])
    elif m := re.match(AMOUNT + r" (100|1) ?(kgr|kg|gr|g|ml|lit|l)\b", text):
        value, per, unit = number(m[1]), int(m[2]), m[3]
    else:
        return None
    if not value or per * UNITS[unit][1] == 1:
        return None
    amount = price / value * per * UNITS[unit][1]
    return (UNITS[unit][0], float(round(amount))) if 5 <= amount <= 50000 else None


def number(text: str) -> float | None:
    """1299, 12.50, 12,50, 1.299,00, 1,299.00 and KAM's 1,299"""
    m = re.search(r"\d{1,3}(?:[ .,]\d{3})+(?!\d)(?:[.,]\d{1,2}(?!\d))?|\d+(?:[.,]\d{1,2}(?!\d))?", text or "")
    if not m:
        return None
    whole, cents = re.fullmatch(r"(.*?)(?:[.,](\d{1,2}))?", m[0]).groups()
    return float(re.sub(r"\D", "", whole) + "." + (cents or "0"))


def size_text(size: tuple | None) -> str:
    if not size:
        return "size unknown"
    unit, amount = size
    if unit == "pcs":
        return f"{amount:g} pcs"
    return f"{amount / 1000:g} {'kg' if unit == 'g' else 'l'}" if amount >= 1000 else f"{amount:g} {unit}"


# --- network and cache --------------------------------------------------------------------

def fetch(url: str, data: dict | bytes | None = None, kind: str = "") -> bytes:
    headers = {"User-Agent": "Mozilla/5.0 (mk-grocery skill)"} | ({"Content-Type": kind} if kind else {})
    body = urllib.parse.urlencode(data).encode() if isinstance(data, dict) else data
    for attempt in range(2):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers), timeout=40) as answer:
                return answer.read()
        except urllib.error.HTTPError as error:
            if attempt or error.code < 500:
                raise GroceryError(f"HTTP {error.code} from {urllib.parse.urlsplit(url).hostname}") from None
        except (OSError, http.client.HTTPException) as error:
            if attempt:
                reason = getattr(error, "reason", None) or error
                raise GroceryError(f"{urllib.parse.urlsplit(url).hostname} did not answer ({plain(reason)[:80]})") from None
        time.sleep(1)
    raise AssertionError


def page(url: str, **more) -> str:
    return fetch(url, **more).decode("utf-8", "replace")


def cache_dir() -> Path:
    if custom := os.environ.get("MK_GROCERY_CACHE"):
        return Path(custom)
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library/Caches"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "mk-grocery"


def cached(name: str, fresh: bool, make, hours=lambda value: KEEP_HOURS):
    path = cache_dir() / f"{re.sub(r'[^a-z0-9-]', '_', name)[:50]}-{hashlib.sha256(name.encode()).hexdigest()[:10]}.json"
    try:
        if not fresh and 0 <= (old := time.time() - path.stat().st_mtime) < KEEP_HOURS * 3600:
            value = json.loads(path.read_text(encoding="utf-8"))
            if old < hours(value) * 3600:
                return value
    except (OSError, ValueError):
        pass  # not saved yet, or damaged: read it again
    value = make()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False) as file:
            json.dump(value, file, ensure_ascii=False)
        os.replace(file.name, path)
    except OSError:
        pass  # a read-only home only costs time
    return value


# --- the chains ---------------------------------------------------------------------------

def table(text: str) -> list[list[str]]:
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", text, re.S | re.I)
    return [[untagged(cell) for cell in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S | re.I)] for row in rows]


def rows_on(text: str, number_: int, width: int, more: bool) -> list[list[str]]:
    """Only a single page may be empty, for a store without prices. Otherwise products would be left out silently."""
    rows = [row for row in table(text) if len(row) >= width]
    if (number_ > 1 or more) and not rows:
        raise GroceryError(f"page {number_} of its list has no products")
    return rows


def options(text: str) -> list[dict]:
    """The list of stores. The page has another one with how many products to show."""
    chosen = next((part for part in re.findall(r"<select.*?</select>", text, re.S) if re.search(r"(?:Од|Из)берете маркет", part)), "")
    found = re.findall(r'<option\s+value="(\d+)"[^>]*>(.*?)</option>', chosen, re.S)
    return [{"id": key, "name": re.sub(r"^\d+ ", "", plain(html.unescape(name)))} for key, name in found]


def product(name: str, price: float | None, about: str = "", unit_price: str = "", regular: float | None = None,
            promo: str = "", until: str = "") -> dict | None:
    """Loyalty prices need a card or points, so the regular price counts and the other one is only mentioned."""
    name = plain(name).translate(OTHER_LETTERS)
    if not name or not price or price <= 1:  # gifts and vouchers are listed for 1 denar or less
        return None
    card = None
    if re.search(r"lojal|kartic|klub|poen", letters(promo)):
        if not regular:
            return None  # what it costs without the card is unknown
        if regular > price:
            price, card = regular, price
    item = {"name": name, "price": price, "size": size_of(name) or size_from_unit_price(card or price, unit_price), "about": plain(about).strip("/ ")}
    if card or (regular and regular > price):
        dates = re.findall(r"\d{4}-\d\d-\d\d|\d{1,2}[./]\d{1,2}[./]\d{4}", until)
        item |= {"card_price": card} if card else {"regular": regular}
        item["until"] = dates[-1] if dates else ""
    return item


def today(item: dict) -> dict:
    """A promotion that has ended no longer sets the price, also when the list was saved before."""
    if (age(item.get("until", "")) or 0) <= 0:
        return item
    if "card_price" in item:
        return {k: v for k, v in item.items() if k not in ("card_price", "until")}
    if "regular" in item:
        return {k: v for k, v in item.items() if k not in ("regular", "until")} | {"price": item["regular"], "ended": [item["price"], item["until"]]}
    return item


def updated(text: str) -> str:
    m = re.search(r"ажурирање\D{0,120}(\d[\d./-]{7,9}[ T]+[\d:]{4,8} ?(?:[AP]M)?)", untagged(text))
    return plain(m[1]) if m else ""


def vero_stores() -> list[dict]:
    text = page(SITES["vero"])
    parts = re.split(r'href="(\d+)_1\.html"[^>]*>', text)[1:]
    found = [(key, *rest.partition("</a>")[::2]) for key, rest in zip(parts[::2], parts[1::2])]
    return [{"id": key, "name": untagged(name), "address": untagged(rest.rpartition("<a")[0] or rest)[:90]} for key, name, rest in found]


def vero_list(store: str) -> dict:
    items, number_, when = [], 1, ""
    while number_ < 100:
        text = page(f"{SITES['vero']}{store}_{number_}.html")
        when = when or updated(text)
        more = f'"{store}_{number_ + 1}.html"' in text
        for row in rows_on(text, number_, 10, more):
            if row[3].lower() != "не":
                items.append(product(row[0], number(row[1]), row[4], "", number(row[5]), row[8], row[9].split(" - ")[-1]))
        number_ += 1
        if not more:
            break
    return {"updated": when, "products": items}


def ramstore_stores() -> list[dict]:
    text = page(SITES["ramstore"])
    found = []
    for part in text.split('<div class="store">')[1:]:
        if key := re.search(r"marketi/([a-z0-9-]+)/", part):
            name, _, rest = part.partition("</h2>")
            found.append({"id": key[1], "name": untagged(name), "address": untagged(rest.split("</p>")[0]).removeprefix("Адреса: ")})
    return found


def ramstore_list(store: str) -> dict:
    """Without a discounted price, points are only a bonus and the price is for everyone."""
    text = page(f"{SITES['ramstore']}{store}/")
    return {"updated": updated(text), "products": [
        product(row[0], number(row[1]), row[3], row[2], number(row[5]), f"{row[8]} {'поени' if row[7] else ''}" if row[6] else "", row[9].split(" - ")[-1])
        for row in table(text) if len(row) >= 10 and row[4].lower() != "не"]}


def kam_shops() -> list[dict]:
    return json.loads(fetch("https://kam.com.mk/ShopsWeb/LoadShopList", data=b"", kind="application/json"))


def kam_stores() -> list[dict]:
    return [{"id": str(shop["Id"]), "name": plain(shop["Name"]), "address": plain(shop.get("Address")), "town": plain(shop.get("City")),
             "file": shop["ShopFiles"][0]["RelativePath"]} for shop in kam_shops() if shop.get("ShopFiles")]


def kam_rows(pages: list[list[tuple[float, float, str]]]) -> list[list[str]]:
    """The PDF writes each row in order: name, price and unit price, description, available, regular price and promotion."""
    edges, rows = (100, 258, 340, 434), []
    for chunks in pages:
        row, last = [""] * 5, -1
        for x, y, text in chunks:
            if y > 460 or not text.strip():  # the heading of the page
                continue
            column = sum(x >= edge for edge in edges)
            if column == 0 and last > 0:
                rows.append(row)
                row = [""] * 5
            row[column] += text if text[:1].isspace() or row[column][-1:].isspace() or text[:1] in ".,%)" else " " + text
            last = column
        rows.append(row)
    return [[plain(cell) for cell in row] for row in rows]


def kam_list(store: str) -> dict:
    try:
        import pypdf
    except ImportError:
        raise GroceryError("its prices are PDF files: run this with uv, or install pypdf") from None
    file = next((shop["ShopFiles"][0]["RelativePath"] for shop in kam_shops() if str(shop["Id"]) == store and shop.get("ShopFiles")), None)
    if not file:
        raise GroceryError(f"no price list for store {store}")
    when = ""
    try:
        reader, pages = pypdf.PdfReader(io.BytesIO(fetch("https://kam.com.mk/" + urllib.parse.quote(file.lstrip("/"))))), []
        for sheet in reader.pages:
            chunks: list[tuple] = []
            text = sheet.extract_text(visitor_text=lambda t, cm, tm, font, size, out=chunks: out.append(
                (tm[4] * cm[0] + cm[4], tm[5] * cm[3] + cm[5], t)))
            if pages and not any(t.strip() for _, _, t in pages[-1]):
                raise GroceryError(f"page {len(pages)} of its PDF has no text")
            pages.append(chunks)
            when = when or updated(text)
    except pypdf.errors.PyPdfError as error:
        raise GroceryError(f"its PDF cannot be read ({plain(error)[:60]})") from None
    items = []
    for name, price, about, there, rest in kam_rows(pages):
        if there.lower().startswith("да"):
            amounts = re.findall(r"([\d.,]*\d) ?ден", rest)
            until = re.findall(r"\d{1,2}[./]\d{1,2}[./]\d{4}", rest)
            unit_price = price.partition("ден")[2].replace(" . ", ".")
            items.append(product(name, number(price), about, unit_price, number(amounts[0]) if amounts else None, rest, until[-1] if until else ""))
    return {"updated": when, "products": items}


def check_stores(chain: str) -> list[dict]:
    return options(page(SITES[chain]))


def check_list(chain: str, store: str, search: str = "") -> dict:
    """Stokomak, Žito and smaller chains share one system, with at most 100 products on a page."""
    def one(n: int) -> str:
        return page(f"{SITES[chain]}index.php?{urllib.parse.urlencode({'org': store, 'search': search, 'perPage': 100, 'page': n})}")
    first = one(1)
    last = max([int(n) for n in re.findall(r"[?&](?:amp;)?page=(\d+)", first)] or [1])
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        texts = [first, *pool.map(one, range(2, last + 1))]
    items = []
    for row in (row for n, text in enumerate(texts, 1) for row in rows_on(text, n, 6, last > 1)):
        if row[4].lower() != "не":
            row += [""] * 3
            items.append(product(row[0], number(row[6]) or number(row[1]), row[3], row[2], number(row[5]), row[7], row[8].split(" - ")[-1]))
    return {"updated": updated(first), "products": items}


def elida_stores() -> list[dict]:
    """The price list only numbers the stores; the company's own site has the address of each number."""
    parts = re.split(r"Елида бр\. ?(\d+)", untagged(page(ELIDA_STORES)))[1:]
    found = {int(n): plain(re.sub(r"Тел: ?[\d-]*", "", rest.partition("Работно")[0]))[:110] for n, rest in zip(parts[::2], parts[1::2])}
    if not found:
        raise GroceryError("its list of addresses has changed")
    return [store | {"address": found.get(int(n[1]), "") if (n := re.search(r"(\d+)$", store["name"])) else ""}
            for store in check_stores("elida") if "Печива" not in store["name"]]  # bakeries without a list


def zur_stores(chain: str) -> list[dict]:
    """ZUR's stores also come in another order each time."""
    return sorted(options(page(SITES[chain])), key=lambda store: int(store["id"]))


def zur_list(chain: str, store: str) -> dict:
    """DIM and ZUR share one system. It sorts each page anew, so several pages would repeat some products and miss others."""
    action = "load_dimceni_prices_data" if chain == "dim" else "load_prices_data"

    def one(n: int) -> dict:
        answer = json.loads(fetch("https://ceni.zur.mk/wp-admin/admin-ajax.php", data={"action": action, "org": store, "page": n, "search": "", "limit": 100000}))
        return answer["data"]
    first = one(1)
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        parts = [first, *pool.map(one, range(2, int(first["total_pages"]) + 1))]
    items = []
    for row in (row for n, part in enumerate(parts, 1) for row in rows_on(part["html"], n, 7, len(parts) > 1)):
        if row[5].lower() != "не":
            row += [""] * 3
            items.append(product(row[1], number(row[2]), row[4], row[3], number(row[6]), row[8], row[9].split(":")[-1]))
    return {"updated": updated(page(SITES[chain])), "products": items}


def spar_stores() -> list[dict]:
    answer = json.loads(fetch(SPAR_API))
    return [{"id": str(shop["id"]), "name": plain(shop["name"].translate(SPAR_LETTERS)), "town": plain(shop["city"]), "updated": shop.get("updated_at") or ""}
            for shop in answer["data"] if shop.get("active")]


def spar_word(word: str) -> str:
    """SPAR writes Macedonian in an old keyboard code. "_" stands for a letter that plain Latin does not tell."""
    if re.search("[А-Яа-яЃЌЅЏЉЊЈ]", word):
        return word.upper().translate(TO_SPAR)
    word = re.sub("DZH|DŽ|DZ|LJ|NJ|SH|CH|ZH|KJ|GJ", "_", word.upper()).translate(TO_SPAR)
    word = re.sub("[SCZ]", "_", word)
    open_ = re.sub("[KG]", "_", word)  # шеќер is also typed "seker", but too few known letters would find everything
    return open_ if len(open_.replace("_", "")) >= 3 else word


def spar_search(store: str, word: str) -> list[dict | None]:
    items, number_ = [], 1
    while number_ <= 8:
        query = urllib.parse.urlencode({"search": spar_word(word), "page": number_, "per_page": 500})
        answer = json.loads(fetch(f"{SPAR_API}/{store}/products?{query}"))
        if number_ > 1 and not answer["data"]:
            raise GroceryError(f"page {number_} of its search has no products")
        for row in answer["data"]:
            if str(row.get("available")) == "1":
                item = product(row["name"].translate(SPAR_LETTERS), number(row["sale"]), row.get("category") or "", "", number(row["regular"]),
                               row.get("action") or "", (row.get("date") or "").split(" - ")[-1])
                if item:
                    items.append(item | {"id": row["id"], "also": plain(row["name"].translate(SPAR_LETTERS | str.maketrans(SPAR_PAIRS)))})
        if number_ >= answer["meta"]["last_page"]:
            return items
        number_ += 1
    raise TooMany


STORES = {"vero": vero_stores, "ramstore": ramstore_stores, "kam": kam_stores, "spar": spar_stores,
          "stokomak": lambda: check_stores("stokomak"), "zito": lambda: check_stores("zito"),
          "dim": lambda: zur_stores("dim"), "zur": lambda: zur_stores("zur"), "elida": elida_stores,
          "angro": lambda: check_stores("angro"), "ruza": lambda: check_stores("ruza"),
          # the first stores have up to 12,000 products, which takes three times as long to read
          "futura": lambda: sorted(check_stores("futura"), key=lambda store: store["id"] != "15")}
LISTS = {"vero": vero_list, "ramstore": ramstore_list, "kam": kam_list,
         "stokomak": lambda s: check_list("stokomak", s), "zito": lambda s: check_list("zito", s),
         "dim": lambda s: zur_list("dim", s), "zur": lambda s: zur_list("zur", s),
         **{chain: lambda s, chain=chain: check_list(chain, s) for chain in ("elida", *LOCAL)}}


def town_of(store: dict) -> str:
    """The chains rarely name the town: a Skopje store is usually called after its part of the city. A street comes last, and
    an address names the town after the street."""
    for text in (store.get("town", ""), store["name"], store.get("address", "")):
        have = f" {' '.join(words(text))} "
        towns = {town: have.rfind(f" {' '.join(words(town.replace('_', ' ')))} ") for town in (*TOWNS, "скопје")}
        last = max(towns, key=towns.get)
        if towns[last] >= 0:
            return last.replace("_", " ").title()
        if any(f" {' '.join(words(area.replace('_', ' ')))} " in have for area in SKOPJE):
            return "Скопје"
    return ""


def stores_of(chain: str, fresh: bool) -> list[dict]:
    try:
        found = [store | {"town": town_of(store)} for store in cached(f"stores-{chain}", fresh, STORES[chain])]
        towns = [town.replace("_", " ").title() for town in LOCAL.get(chain, ())]
        found = [store if store["town"] or not towns else store | ({"town": towns[0]} if len(towns) == 1 else {"towns": towns}) for store in found]
    except (KeyError, TypeError, ValueError, IndexError, AttributeError) as error:
        raise GroceryError(f"its list of stores has changed ({type(error).__name__})") from None
    if not found:
        raise GroceryError("its list of stores is empty")
    return found


def near(stores: list[dict], text: str) -> list[dict]:
    """A town means the stores in it, not a street such as Климент Охридски. Anything else may be a part of a name or address."""
    towns = [words(town.replace("_", " ")) for town in (*TOWNS, "скопје")]

    def fits(store: dict, part: list[str]) -> bool:
        if part in towns:
            return part in [words(town) for town in store.get("towns", [store["town"]])]
        have = words(f"{store['name']} {store.get('address', '')} {store['town']}")
        return all(any(h.startswith(w) for h in have) for w in part)
    found = [store for part in text.split(",") if words(part) for store in stores if fits(store, words(part))]
    return list({store["id"]: store for store in found}.values())


def default_chains(near_: str, stores: list[str]) -> list[str]:
    """Every chain with stores across the country, and a local one when its town or store is named."""
    have = f" {' '.join(words(near_))} "
    named = {wanted.partition(":")[0] for wanted in stores}
    return [chain for chain in NAMES if chain not in LOCAL or chain in named
            or any(f" {' '.join(words(town.replace('_', ' ')))} " in have for town in LOCAL[chain])]


def candidates(chain: str, args) -> list[dict]:
    """The stores to read, best first. Some stores publish an empty list, so others of the chain follow."""
    stores = stores_of(chain, args.fresh)
    for wanted in args.store:
        if wanted.partition(":")[0] == chain:
            key = wanted.partition(":")[2]
            if found := [s for s in stores if s["id"] == key]:
                return found
            raise GroceryError(f"no store {key}; see `stores --chains {chain}`")
    usual = [s for s in stores if s["town"] == "Скопје"] or stores
    if not args.near:
        return usual[:6]
    if not (found := near(stores, args.near)):
        raise GroceryError(f"no store matches \"{plain(args.near)}\"")
    near_ = found[:6]
    return near_ + [s for s in usual if s not in near_][:3]


def spar_products(store: str, query: "Query", fresh: bool, done: dict) -> list[dict]:
    """`done` has the words already searched in this run; None means too many products."""
    def search(word: str) -> list[dict] | None:
        try:
            return [item for item in spar_search(store, word) if item]
        except TooMany:
            return None
    for word in query.clearest:
        key = spar_word(word)
        if key not in done:
            done[key] = cached(f"spar-{store}-{key}", fresh, lambda w=word: search(w))
        if done[key]:
            return done[key]
    if any(done[spar_word(word)] is not None for word in query.clearest):
        return []
    raise GroceryError(f"too many products for \"{query.text}\": use a more specific word")


def zito_search(store: str, queries: list["Query"], fresh: bool) -> list[dict]:
    """Its pages are sorted anew for each request, so a fifth of the products is missing from them. A search has few pages."""
    def one(word: str) -> list[dict]:
        try:
            return cached(f"search-zito-{store}-{word}", fresh, lambda: [item for item in check_list("zito", store, word)["products"] if item])
        except GroceryError:
            return []  # the pages have most products
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        return [item for found in pool.map(one, dict.fromkeys(query.longest for query in queries)) for item in found]


def load(chain: str, queries: list["Query"], args) -> dict:
    """One store of a chain, with everything that the queries could match."""
    stores = candidates(chain, args)
    try:
        if chain == "spar":
            store, done = stores[0], {}
            items = {item["id"]: item for query in queries for item in spar_products(store["id"], query, args.fresh, done)}
            return {"chain": chain, "store": store, "updated": store.get("updated", ""), "products": list(items.values())}

        def whole(store: dict) -> dict:
            try:
                result = LISTS[chain](store["id"])
            except (KeyError, TypeError, ValueError, IndexError, AttributeError) as error:
                raise GroceryError(f"its price list has changed ({type(error).__name__})") from None
            return result | {"products": [item for item in result["products"] if item]}

        def hours(result: dict) -> int:
            return KEEP_HOURS if len(result["products"]) >= FULL_LIST else 1  # the shop may still repair it today
        best = problem = None
        for store in stores:
            try:
                result = cached(f"list-{chain}-{store['id']}", args.fresh, lambda s=store: whole(s), hours)
            except GroceryError as error:
                if problem:  # the whole site is probably down
                    break
                problem = error
                if store is stores[0]:
                    stores[0] = store | {"error": str(error)}
                continue
            if not best or len(result["products"]) > len(best["products"]):
                best = {"chain": chain, "store": store} | ({"empty": stores[0]} if store["id"] != stores[0]["id"] else {}) | result
            if len(result["products"]) >= FULL_LIST:
                if chain == "zito":
                    best["products"] = best["products"] + zito_search(store["id"], queries, args.fresh)
                return best
        if best and best["products"]:
            return best | {"short": len(best["products"])}
        if problem:
            raise problem
        raise GroceryError(f"no prices for {', '.join(s['name'] for s in stores)}: " + (
            "the store's list is empty" if any(w.startswith(f"{chain}:") for w in args.store) else "the page has probably changed"))
    except (KeyError, TypeError, ValueError, IndexError, AttributeError) as error:
        raise GroceryError(f"its price list has changed ({type(error).__name__})") from None


# --- matching -----------------------------------------------------------------------------

def both_ends(m: re.Match) -> str:
    """Diapers for 7-18 kg: both numbers have to be in the name."""
    return " ".join(re.findall(r"\d+(?:\.\d+)?", m[0])) + " "


class Query:
    def __init__(self, text: str):
        self.text = plain(text)
        rest = re.sub(r"^\s*(\d{1,2})\s*[xх×]\s+(?=\S)", lambda m: setattr(self, "count", int(m[1])) or "", self.text, flags=re.I)
        self.count = getattr(self, "count", 1)
        rest = re.sub(r"(?<=\d)\s*[-‐-―−]\s*(?=\d)", "-", rest)
        self.about = "~" in rest
        rest = rest.replace("~", " ")
        self.without = [w for part in re.findall(r"(?:^|\s)-([^\s-]\S*)", rest) for w in words(part)]
        rest = re.sub(r"(?:^|\s)-[^\s-]\S*", " ", rest)
        self.size = size_of(rest)
        named = RANGE.sub(both_ends, letters(rest))
        named = PIECES.sub(" ", named if egg_class(named) else SIZE.sub(" ", HALF.sub("1", named)))
        self.words = [w.rstrip(".") for w in words(named)]
        if not self.words or not self.count:
            raise GroceryError(f"\"{self.text}\" names no product")
        named = [w for w in re.findall(r"[^\W\d_]+", rest) if len(w) > 1 and words(w) and words(w)[0] in self.words]
        self.dish = any({w, stem(w)} & DISHES for w in self.words)
        # for SPAR's search: first the word with the most letters that its old code tells for certain
        spelled = dict.fromkeys(BRANDS.get(w.lower(), w) for w in named or [self.words[0]])
        self.longest = stem(max(spelled, key=len)).lower()
        self.clearest = [stem(w) for w in sorted(spelled, key=lambda w: (-len(spar_word(stem(w)).replace("_", "")), -len(w)))]
        self.clearest += [stem(w) for w in named if w.lower() in BRANDS]  # SPAR has not used these spellings so far

    def fits_size(self, item: dict) -> bool:
        if not self.size:
            return True
        if not item["size"] or item["size"][0] != self.size[0]:
            return False
        return abs(item["size"][1] - self.size[1]) <= self.size[1] * (0.25 if self.about else 0.03)


WITH = {"so", "za", "bez", "od"}


def stem(word: str) -> str:
    return re.sub(r"(?:[аеиоуaeiou]|[иi][тt][еe]|[тt][оаoa])$", "", word) if len(word) > 4 else word


# The same word with another ending, or with the brand stuck to it. Not доматен for домат.
ENDINGS = {"", *"aeiou", "ta", "to", "te", "ti", "ot", "ite", "ovi"}
# A cake with butter is not butter, and a pastry with cheese is not cheese
DISHES = {stem(w) for w in ("kolaci biskvit piroski kroketi kreker pogacici pogaci burek kroasan sendvic pica margarin cips flips snek sladoled napolitanka "
                            "napolitanki vafla vafli torti keks sampon sapun").split()} | {"torta"}


# What else is sold under the name of a food: peanut butter, cocoa mixes, body milk, vegetable "cheese".
# The words after "|" count only before the food: a muesli bar with chocolate, but not chocolate with muesli.
LOOKALIKES = {"puter": "kikirik orev orevi badem lesni indisk rastit telo leb tost baget pukank", "kaskaval": "rastit posen posno vegan", "siren": "rastit posen posno vegan tofu namaz krem",
              "cokolad": "puding kapucin toplo topla gotve cokoladiran preliv sejk | protein musli ovesn granol kukis kafe bar", "pavlak": "rastit piperk",
              "mlek": "telo kosa lice kafe prav rastit soja soino sojno sojino badem oriz orizo kokos oves ovesn ovese sejk musli kupka"}
EMPTY = {"sise", "gajba", "ambalaza"}  # a bottle or crate without the drink, when the name starts with it


def has(word: str, have: tuple[str, ...], related: bool = False) -> bool:
    """Whether the name has the word; with `related`, also words made from it, such as чоколадно from чоколадо."""
    if word[0].isdigit():
        return word in have or word.rstrip("%") + "%" in have
    if len(word) <= 3:
        return word in have
    root = stem(word)
    rest = [h[len(root):].rstrip(".") for h in have if h.startswith(root)]
    return any(related or end in ENDINGS or len(end) >= 5 for end in rest)


def is_dish(query: Query, item: dict) -> bool:
    """Another kind of product with the wanted word in its name. Not "моцарела за пица", which is for one."""
    have = words(item["name"])

    def one_of(roots: str, those) -> bool:
        return any(w.startswith(r) if len(r) > 4 else w.rstrip(".") == r for r in roots.split() for w in those)
    if have and have[0] in EMPTY and not EMPTY & set(query.words):
        return True
    asked = query.words[:next((n for n, w in enumerate(query.words) if n and w in WITH), None)]  # not the milk in "чоколадо со млеко"
    for food, roots in LOOKALIKES.items():
        if query.dish or not any(w.startswith(food) and w[len(food):] in ENDINGS for w in asked) or one_of(roots, query.words):
            continue
        anywhere, _, before = roots.partition("|")
        start = next((n for n, w in enumerate(have) if w.startswith(food)), 0)
        if one_of(anywhere, have) or one_of(before, have[:start]):
            return True
    return not query.dish and any({w, stem(w)} & DISHES for w in have[:have.index("za") if "za" in have else None])


def match(query: Query, item: dict) -> int:
    """2: every word is in the name. 1: some only in the description, or shortened in the name. 0: no."""
    have = words(item["name"]) + (words(item["also"]) if "also" in item else ())
    more = words(item["about"])
    if any(has(w, have + more, related=True) for w in query.without):
        return 0
    if all(has(w, have) for w in query.words):
        # "салама со кашкавал" is not кашкавал, unless the user wrote it that way
        before = [n for n, h in enumerate(have) if h in WITH]
        first = min((n for n, h in enumerate(have) if any(has(w, [h]) for w in query.words)), default=0)
        return 1 if before and first > before[0] > 0 and not WITH & set(query.words) else 2
    short = [h.rstrip(".") for h in have if h.endswith(".") and len(h) > 3]
    return int(all(has(w, have + more, related=True) or any(w.startswith(s) for s in short) for w in query.words))


def per_unit(item: dict) -> float:
    return item["price"] / item["size"][1] * (1 if item["size"][0] == "pcs" else 1000) if item["size"] else float("inf")


def weighed(query: Query, item: dict) -> dict:
    """What the wanted amount costs of a product that is sold by weight."""
    if not query.size or query.size[0] != "g" or not by_weight(item["name"], item["size"]) or not 50 <= query.size[1] <= 20000:
        return item
    part = query.size[1] / 1000
    new = {key: round(item[key] * part, 2) for key in ("price", "regular", "card_price") if key in item}
    if "ended" in item:
        new["ended"] = [round(item["ended"][0] * part, 2), item["ended"][1]]
    return item | new | {"size": list(query.size), "weighed": True}


def find(query: Query, items: list[dict], by: str = "") -> list[dict]:
    found = []
    for item in {(i["name"], i["price"], tuple(i["size"] or ())): i for i in map(today, items)}.values():
        if level := match(query, item):
            item = weighed(query, item)
            if is_dish(query, item):
                level, item = 1, item | {"dish": True}
            fits = query.fits_size(item)
            found.append(item | {"match": "ok" if level == 2 and fits else "size" if level == 2 else "words", "fits": fits})
    chosen = by or ("price" if query.size and not query.about else "unit")

    def key(item: dict) -> tuple:
        cost = (item["price"], per_unit(item)) if chosen == "price" else (per_unit(item), item["price"])
        if item["match"] == "size":  # the nearest size first
            same = item["size"] and item["size"][0] == query.size[0]
            return 1, max(item["size"][1] / query.size[1], query.size[1] / item["size"][1]) if same else float("inf"), *cost
        # Without a size, a product that starts with the word is likelier to be it: банана, not a juice with banana
        later = not query.size and not by and not has(query.words[0], words(item["name"])[:1])
        return 0 if item["match"] == "ok" else 2, "dish" in item, later, *cost
    return sorted(found, key=key)


# --- output -------------------------------------------------------------------------------

def money(value: float) -> str:
    return f"{value:,.2f}".removesuffix(".00") + " MKD"


def line(item: dict) -> str:
    notes = []
    if item.get("regular"):
        notes.append(f"promotion, normally {money(item['regular'])}" + (f", until {item['until']}" if item["until"] else ""))
    if item.get("ended"):
        notes.append(f"the promotion to {money(item['ended'][0])} ended on {item['ended'][1]}")
    if item.get("weighed"):
        notes.append("sold by weight")
    if item.get("dish"):
        notes.append("CHECK: probably another kind of product")
    if item.get("far_cheaper"):
        notes.append("less than half of what other shops charge: is it the right product?")
    if item.get("card_price"):
        notes.append(f"{money(item['card_price'])} with the shop's card or points" + (f", until {item['until']}" if item["until"] else ""))
    unit = ""
    if item["size"]:
        unit = f", {money(round(per_unit(item), 1))} per {({'g': 'kg', 'ml': 'l', 'pcs': 'piece'})[item['size'][0]]}"
    return f"{money(item['price'])}  {item['name']} ({size_text(item['size'])}{unit})" + (f" [{'; '.join(notes)}]" if notes else "")


def place(source: dict) -> str:
    store = source["store"]
    if "towns" in store:
        return f"{NAMES[source['chain']]}, {store['name']} (in {' or '.join(store['towns'])}: its site does not say which)"
    return f"{NAMES[source['chain']]}, {store['name']}" + (f" ({store['town']})" if store["town"] and words(store["town"])[0] not in words(store["name"]) else "")


def age(text: str) -> float | None:
    date = re.match(r"[\d./-]*", text)[0]
    for form in ("%Y-%m-%d", "%d/%m/%Y", "%d.%m.%Y"):
        try:
            return (datetime.now() - datetime.strptime(date, form)).days
        except ValueError:
            pass
    return None


def gather(queries: list[Query], args) -> tuple[list[dict], dict[str, str]]:
    sources, failed = [], {}
    with concurrent.futures.ThreadPoolExecutor(len(args.chains)) as pool:
        jobs = {chain: pool.submit(load, chain, queries, args) for chain in args.chains}
        for chain, job in jobs.items():
            try:
                sources.append(job.result())
            except GroceryError as error:
                failed[chain] = str(error)
    return sources, failed


def footer(sources: list[dict], failed: dict[str, str]) -> None:
    print("\nPrices from")
    for source in sources:
        old = age(source["updated"])
        warn = "  OLD: say so" if old is not None and old > STALE_DAYS else ""
        print(f"- {place(source)}: list of {source['updated'][:19] or 'unknown date'}{warn}, {SITES[source['chain']]}")
        if "empty" in source:
            why = f"could not be read ({source['empty']['error']})" if "error" in source["empty"] else "publishes no full list"
            print(f"  {source['empty']['name']} {why}, so this is another store: most prices are the same, the range is not")
        if "short" in source:
            print(f"  only {source['short']} products, so most of what it sells is missing: do not judge the shop by this")
    if failed:
        print("Not compared")
        for chain, why in failed.items():
            print(f"- {NAMES[chain]}: {why}")


def command_search(args) -> int:
    query = Query(" ".join(args.words))
    sources, failed = gather([query], args)
    results = {source["chain"]: find(query, source["products"], args.sort) for source in sources}
    if args.promo:
        results = {chain: [i for i in items if i.get("regular")] for chain, items in results.items()}
    if args.json:
        print(json.dumps({"query": query.text, "results": {c: i[:args.limit] for c, i in results.items()}, "not_compared": failed,
                          "stores": {s["chain"]: s["store"] | {"updated": s["updated"], "instead_of": s.get("empty"), "only_products": s.get("short")} for s in sources}}, ensure_ascii=False, indent=1))
        return 0 if sources else 1
    for source in sources:
        items = results[source["chain"]]
        good = [item for item in items if item["match"] == "ok"]
        print(f"\n## {place(source)}: {len(good)} found")
        for item in good[:args.limit]:
            print(f"- {line(item)}")
        if len(good) < 3 and (rest := [item for item in items if item["match"] != "ok"][:3]):
            print("  Less certain, another size or the words are only in the description:")
            for item in rest:
                print(f"  - {line(item)}" + (f" {{{item['about']}}}" if item["match"] == "words" else ""))
    footer(sources, failed)
    return 0 if sources else 1


def split_list(text: str) -> list[str]:
    """"млеко 1л, леб 500г" is two items, but "млеко, 1л" is one."""
    parts = [part for part in re.split(r"[,;]\s+", text) if part.strip()]
    try:
        return parts if len(parts) > 1 and all(Query(part).size for part in parts) else [text]
    except GroceryError:
        return [text]


def read_items(args) -> list[Query]:
    lines = [part for item in args.items for part in split_list(item)]
    if args.file:
        try:
            text = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as error:
            raise GroceryError(f"cannot read {args.file}: {plain(error)}") from None
        lines += [row for row in text.splitlines() if row.strip() and not row.lstrip().startswith("#")]
    if not lines:
        raise GroceryError("the list is empty")
    return [Query(row) for row in lines]


def mark_cheap(found: dict[str, list[list[dict]]], n: int) -> None:
    """A product at less than half the usual price of the other shops is often not the wanted one."""
    picks = {chain: rows[n][0] for chain, rows in found.items() if rows[n] and rows[n][0]["size"]}
    for chain, item in picks.items():
        others = [per_unit(other) for c, other in picks.items() if c != chain]
        if len(others) >= 3 and per_unit(item) < (limit := statistics.median(others) / 2):
            rest = found[chain][n][1:]
            rest.sort(key=lambda other: per_unit(other) < limit)  # the next one should not be of the same kind
            found[chain][n] = [item | {"far_cheaper": True}, *rest]


def command_basket(args) -> int:
    queries = read_items(args)
    if missing := [q.text for q in queries if not q.size]:
        raise GroceryError("without a size a small pack wins, so add one (1л, 500г, 10/1, or ~500г for about that much) to: " + "; ".join(missing))
    sources, failed = gather(queries, args)
    if not sources:
        if args.json:
            print(json.dumps({"items": [q.text for q in queries], "chains": [], "best_pair": None, "not_compared": failed}, ensure_ascii=False, indent=1))
        else:
            footer(sources, failed)
        return 1
    every = {s["chain"]: [find(q, s["products"]) for q in queries] for s in sources}
    found = {chain: [[i for i in items if i["match"] == "ok"] for items in rows] for chain, rows in every.items()}
    for n in range(len(queries)):
        mark_cheap(found, n)
    cost = {chain: [q.count * items[0]["price"] if items else None for q, items in zip(queries, rows)] for chain, rows in found.items()}
    covered = lambda *chains: sum(any(cost[c][n] is not None for c in chains) for n in range(len(queries)))
    total = lambda *chains: sum(min(prices) for n in range(len(queries)) if (prices := [cost[c][n] for c in chains if cost[c][n] is not None]))
    ranked = sorted(sources, key=lambda s: (-covered(s["chain"]), total(s["chain"])))
    pairs = sorted(combinations(cost, 2), key=lambda pair: (-covered(*pair), total(*pair)))
    if args.json:
        print(json.dumps({"items": [q.text for q in queries], "chains": [
            {"chain": s["chain"], "store": s["store"], "instead_of": s.get("empty"), "only_products": s.get("short"), "updated": s["updated"], "total": total(s["chain"]), "found": covered(s["chain"]),
             "products": [rows[:3] for rows in found[s["chain"]]]} for s in ranked],
            "best_pair": {"chains": pairs[0], "total": total(*pairs[0]), "found": covered(*pairs[0])} if pairs else None, "not_compared": failed},
            ensure_ascii=False, indent=1))
        return 0
    print(f"## Total for {len(queries)} item(s)")
    for source in ranked:
        chain = source["chain"]
        absent = [q.text for q, price in zip(queries, cost[chain]) if price is None]
        elsewhere = total(*cost) - sum(min(p[n] for p in cost.values() if p[n] is not None) for n, price in enumerate(cost[chain]) if price is not None)
        print(f"- {place(source)}: {money(total(chain))} for {covered(chain)} of {len(queries)}"
              + (f"; not found: {', '.join(absent)}" if absent else "") + (f" (what other shops have of these costs from {money(elsewhere)})" if elsewhere else ""))
    best = ranked[0]["chain"]
    if pairs:
        pair = pairs[0]
        more, saved = covered(*pair) - covered(best), total(best) - total(*pair)
        if more or saved > 0:
            print(f"\n## Two shops: {NAMES[pair[0]]} and {NAMES[pair[1]]}, {money(total(*pair))} for {covered(*pair)} of {len(queries)}"
                  + (f", {more} more than {NAMES[best]} alone" if more else f", {money(saved)} less than {NAMES[best]} alone"))
            for n, q in enumerate(queries):
                if options_ := [(cost[c][n], c) for c in pair if cost[c][n] is not None]:
                    print(f"- {q.text}: {NAMES[min(options_)[1]]}")
    print("\n## What was compared. Check that each line is the product the user means")
    for n, q in enumerate(queries):
        print(f"{q.text}")
        for source in ranked:
            if items := found[source["chain"]][n]:
                print(f"- {NAMES[source['chain']]}: {line(items[0])}")
                if "far_cheaper" in items[0] and len(items) > 1:
                    print(f"  next: {line(items[1])}")
            elif near_ := every[source["chain"]][n]:
                print(f"- {NAMES[source['chain']]}: not found; closest: {line(near_[0])}")
    footer(ranked, failed)
    return 0


def command_stores(args) -> int:
    failed = {}
    for chain in args.chains:
        try:
            stores = stores_of(chain, args.fresh)
        except GroceryError as error:
            failed[chain] = str(error)
            continue
        text = " ".join(args.words)
        shown = near(stores, text) if text else stores
        print(f"\n## {NAMES[chain]}: {len(shown)} of {len(stores)}")
        for store in shown:
            print(f"- {chain}:{store['id']}  {store['name']}" + (f", {store['address']}" if store.get("address") else "") + (f" ({store['town'] or ' or '.join(store['towns'])})" if store["town"] or "towns" in store else ""))
    for chain, why in failed.items():
        print(f"\n{NAMES[chain]}: {why}")
    return 1 if len(failed) == len(args.chains) else 0


def command_chains(args) -> int:
    for chain, name in NAMES.items():
        towns = ", ".join(town.replace("_", " ").title() for town in LOCAL.get(chain, ()))
        print(f"- {chain}: {name}, {SITES[chain]}" + (f" (only with --near {towns})" if towns else ""))
    return 0


def chain_list(text: str) -> list[str]:
    chosen = [c.strip().lower() for c in text.split(",") if c.strip()]
    if wrong := [c for c in chosen if c not in NAMES]:
        raise argparse.ArgumentTypeError(f"unknown chain {', '.join(wrong)}; use {', '.join(NAMES)}")
    return list(dict.fromkeys(chosen)) or list(NAMES)


def store_key(text: str) -> str:
    if text.partition(":")[0] not in NAMES or not text.partition(":")[2]:
        raise argparse.ArgumentTypeError("use chain:id, as `stores` prints it")
    return text


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8-sig", errors="replace")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--chains", type=chain_list, help="comma-separated; default: all, and local chains when --near names their town")
    common.add_argument("--fresh", action="store_true", help=f"ignore lists saved in the last {KEEP_HOURS} hours")
    where = argparse.ArgumentParser(add_help=False)
    where.add_argument("--near", default="", help="town, part of town or street; several with commas, the first that a chain has wins")
    where.add_argument("--store", type=store_key, action="append", default=[], metavar="CHAIN:ID", help="this exact store")
    where.add_argument("--json", action="store_true")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("chains").set_defaults(run=command_chains)
    sub = commands.add_parser("stores", parents=[common])
    sub.add_argument("words", nargs="*")
    sub.set_defaults(run=command_stores)
    sub = commands.add_parser("search", parents=[common, where])
    sub.add_argument("words", nargs="+")
    sub.add_argument("--limit", type=int, default=6)
    sub.add_argument("--sort", choices=("price", "unit"), default="", help="default: price when a size is given, otherwise price per kg or litre")
    sub.add_argument("--promo", action="store_true", help="only products on promotion")
    sub.set_defaults(run=command_search)
    sub = commands.add_parser("basket", parents=[common, where])
    sub.add_argument("items", nargs="*")
    sub.add_argument("--file", help="a list with one item per line, or - for standard input")
    sub.set_defaults(run=command_basket)
    # "-чоколадно" is an unwanted word, not an option
    argv = [" " + a if re.match(r"-[^\W\d_]{2}", a) else a for a in (sys.argv[1:] if argv is None else argv)]
    args = parser.parse_args(argv)
    if getattr(args, "chains", "") is None:
        args.chains = default_chains(args.near, args.store) if hasattr(args, "near") else list(NAMES)
    try:
        return args.run(args)
    except GroceryError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
