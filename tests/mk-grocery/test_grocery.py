#!/usr/bin/env python3
# /// script
# requires-python = ">=3.13"
# ///
"""Offline tests: every site is a fake. Run: python3 -B tests/mk-grocery/test_grocery.py"""
import argparse
import contextlib
import importlib.util
import io
import json
import os
import re
import sys
import tempfile
import urllib.parse
from datetime import datetime, timedelta
from pathlib import Path

sys.dont_write_bytecode = True
for stream in (sys.stdout, sys.stderr):
    stream.reconfigure(encoding="utf-8", errors="replace")
ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("mkgrocery", ROOT / "skills/mk-grocery/scripts/mkgrocery.py")
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)
REAL_FETCH = g.fetch
g.FULL_LIST = 200  # the fake lists are short
fails = 0


def check(name, good, info=""):
    global fails
    print(("ok   " if good else "FAIL ") + name + ("" if good else f"  [{str(info)[:700]}]"))
    fails += not good


def refused(make):
    try:
        make()
    except g.GroceryError as error:
        return str(error)
    return ""


DAY = datetime.now()
SOON, PAST = (DAY + timedelta(days=5)).strftime("%d/%m/%Y"), (DAY - timedelta(days=2)).strftime("%d/%m/%Y")
STAMP = DAY.strftime("%d/%m/%Y 8:02")
FILL = [(f"ПРОИЗВОД {n}", "10") for n in range(300)]
asked = []


def vero_row(name, price, regular="", promo="", until="", there="Да"):
    return (f'<tr><td>{name}</td><td style="x">{price}</td><td>945 ден/парче</td><td>{there}</td><td>ХРАНА</td><td>{regular or price}</td>'
            f"<td>{price}</td><td>9 %</td><td>{promo}</td><td>{until}</td></tr>")


def fake_fetch(url, data=None, kind=""):
    asked.append(url)
    parts = urllib.parse.urlsplit(url)
    query = dict(urllib.parse.parse_qsl(parts.query))
    if parts.hostname == "pricelist.vero.com.mk":
        if parts.path == "/":
            text = ('<a href="89_1.html"><H1>ВЕРО 1</H1></a> Бул. Јане Сандански бр.111 &#8211; Аеродром '
                    '<a href="94_1.html"><H1>ВЕРО 3</H1></a> Ул. Видое бр.7 – Тетово')
        elif parts.path.endswith("_1.html"):
            text = f'Последно ажурирање: {STAMP}<a href="89_2.html"><a href="94_2.html"><table>' + "".join(vero_row(*row) for row in FILL) + "</table>"
        else:
            text = "<table>" + "".join([
                vero_row("МЛЕКО АЛПИ 1Л", 62), vero_row("МЛЕКО БИТОЛСКО 1Л", 60, 76, "Акциска цена", f"23/12/2026 - {SOON}"),
                vero_row("МЛЕКО НЕМА 1Л", 5, there="Не"), vero_row("ЧОКОЛАДНО МЛЕКО 1Л", 40), vero_row("ЛЕБ БЕЛ 500ГР", 30, 35, "Акциска цена", f"01/01/2026 - {PAST}"),
                vero_row("ПИРОШКИ СО КАШКАВАЛ 400ГР", 99), vero_row("КАШКАВАЛ ТРНИЦА 400ГР", 250)]) + "</table>"
        return text.encode()
    if parts.hostname == "ramstore.com.mk":
        if parts.path == "/marketi/":
            return ('<div class="store"> <h2>РАМСТОРE ВАРДАР </h2><p><strong>Адреса:</strong> Центар, Скопје</p>'
                    "<button onclick=\"location.href='https://ramstore.com.mk/marketi/ramstore-vardar/';\">"
                    '<div class="store"> <h2>РАМСТОРE ШТИП </h2><p><strong>Адреса:</strong> Штип</p>'
                    "<button onclick=\"location.href='https://ramstore.com.mk/marketi/ramstore-shtip/';\">").encode()
        if "shtip" in parts.path:
            return "<table><tbody>No records found.</tbody></table>".encode()
        rows = [("МЛЕКО КОРАБ 1Л", "49.00", "", "", ""), ("ВИНО БЕЛО 0.75Л", "199.00", "289.00", "50", "ЛОЈАЛНОСТ"), ("ДОРИНА 95Г", "95.00", "", "20", "ЛОЈАЛНОСТ"), *[(n, p, "", "", "") for n, p in FILL]]
        return ("<td>x</td>" + "".join(f"<tr><td>{n}</td><td>{p}</td><td><span>100 МЛ: =5ДЕН</span></td><td>МЛЕКО</td><td>ДА</td><td>{r}</td><td>{p if r else ''}</td>"
                                       f"<td>{c}</td><td>{t}</td><td></td></tr>" for n, p, r, c, t in rows)).encode()
    if parts.hostname == "elida.com.mk":
        return "Елида бр. 01 (спроти Болница) Тел: 031-1 ул. 11 октомври Куманово, 1300 Работно време Елида бр. 18 (Лисиче) ул. Велес 3 Скопје, 1000 Работно време".encode()
    if parts.hostname.endswith(".proverkanaceni.mk"):
        if not query and "stokomak" not in parts.hostname:
            names = {"elida": ("Продавница 1", "Елида Печива", "Продавница 18"), "angromarketing": ("Маркет Пежо, Битола", "Маркет АТ Пазар")}
            return '<select><option value="">Одберете маркет</option>{}</select>'.format("".join(
                f'<option value="{n}">{name}</option>' for n, name in enumerate(names.get(parts.hostname.split(".")[0], ("Продавница 1", "Продавница 2")), 5))).encode()
        if not query:
            return ('<select name="org"><option value="">Одберете маркет</option><option value="2"  >\n 2 КУМАНОВО 2 </option><option value="3">КАРПОШ 2</option></select>'
                    '<select name="perPage"><option value="100">100 / страница</option></select>').encode()
        if query.get("search"):
            return b"" if query["search"] != "путер" else "<tr><td>ПУТЕР 250ГР</td><td>189 ден.</td><td></td><td></td><td>Да</td><td></td></tr>".encode()
        rows = [("КАШКАВАЛ рефус", "400 ден.", "1КГР = 400.00 ден."), ("МЛЕКО 1л.", "45 ден.", "")] if query["page"] == "3" else [(n + query["page"], p + " ден.", "") for n, p in FILL[:100]]
        return ('<a href="?page=2&perPage=100"><a href="?page=3&perPage=100">' + "".join(
            f"<tr><td>{n}</td><td>{p}</td><td>{u}</td><td>ОПИС</td><td>Да</td><td>{p}</td></tr>" for n, p, u in rows)).encode()
    if parts.hostname == "ceni.zur.mk" and data:
        assert data["limit"] >= 100000, "pages of this site repeat products"
        rows = [("`ИТО ШЕ}ЕР 1КГ", "55.00", "60.00")] + [(n, p, p) for n, p in FILL]
        body = "".join(f"<tr><td>1</td><td>{n}</td><td>{p}</td><td></td><td>/</td><td>Да</td><td>{r}</td><td></td><td>Промоција</td><td>Важи до:<br>06.01.2099</td></tr>" for n, p, r in rows)
        return json.dumps({"success": True, "data": {"html": body, "total_pages": 1}}).encode()
    if parts.hostname in ("ceni.zur.mk", "dim.marketceni.mk"):
        return '<select><option disabled>Изберете маркет</option><option value="18">КИСЕЛА ВОДА</option><option value="17">СТАЈКОВЦИ</option></select>ажурирање:</strong> 2026-12-31 10:00:04'.encode()
    if parts.hostname == "api.prod.spar.mk":
        if not query:
            return json.dumps({"data": [{"id": 1, "name": "SPAR M.1 [tip", "city": "Stip", "active": True, "updated_at": DAY.isoformat()}]}).encode()
        row = {"id": 0, "category": "", "unit": "1", "regular": "70", "action": "", "date": "-"}
        goods = [("^OKOLADNO MLEKO 1L", "50", "1"), ("MLEKO 1L DUKAT", "70", "1"), ("MLEKO 1L NEMA", "9", "0"), ("SIREWE 1KG", "300", "1"), ("TWIX 50G", "30", "1"), ("[E]ER 1KG", "46", "1")]
        pattern = re.escape(query["search"]).replace("_", ".")
        return json.dumps({"data": [row | {"id": n, "name": name, "sale": sale, "available": there} for n, (name, sale, there) in enumerate(goods)
                                    if re.search(pattern, name)], "meta": {"last_page": 1}}).encode()
    raise g.GroceryError(f"HTTP 503 from {parts.hostname}")


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = g.main(list(argv))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue() + err.getvalue()


def test_quality():
    def item(name, price, unit_price="", **more):
        return g.product(name, price, unit_price=unit_price, **more)

    def best(text, *items):
        return [(i["name"], i["price"]) for i in g.find(g.Query(text), list(items)) if i["match"] == "ok"]
    mince = item("МЕЛЕНО МЕСО СВЕЖО кгр", 389)
    check("a part of a kilogram", best("мелено месо 500г", mince) == [("МЕЛЕНО МЕСО СВЕЖО кгр", 194.5)], best("мелено месо 500г", mince))
    check("and several", best("компири 3кг", item("КОМПИР БЕЛ /КГР", 41)) == [("КОМПИР БЕЛ /КГР", 123)] and best("компири 3кг", item("КОМПИР 1КГР. РЕФУС", 41)) != [])
    check("the unit price tells it too", best("кашкавал 400г", item("КАШКАВАЛ МЕШАН ШТЕКА", 440, "1 кг = 440.00")) == [("КАШКАВАЛ МЕШАН ШТЕКА", 176)])
    check("a closed pack is not cut", not best("брашно 500г", item("БРАШНО Т-400 1КГ", 30)) and not best("пелени 7-18кг 60/1", item("ПЕЛЕНИ 7-18КГ 50/1", 30)))
    check("nor one that only the unit price tells", not best("брашно 500г", item("БРАШНО Т-400", 40, "1 кг = 40.00")) and not best("шеќер 500г", item("ШЕЌЕР КРИСТАЛ 1/1", 40, "1 кг = 40.00"), *(item(f"ШЕЌЕР КРИСТАЛ КГ {pack}", 50, "1 кг = 50.00") for pack in ("1/1", "1 / 1", "1 КОМ"))))
    shown = g.line(g.find(g.Query("мелено месо 500г"), [item("МЕЛЕНО МЕСО кгр", 389, regular=450, until=SOON)])[0])
    check("it is said", "194.50 MKD" in shown and "389 MKD per kg" in shown and "sold by weight" in shown and "normally 225 MKD" in shown, shown)
    check("a tomato is not ketchup", best("домати 1кг", item("КЕЧАП ДОМАТЕН 1кг", 69), item("ДОМАТ РОЗЕВ 1КГР.", 149)) == [("ДОМАТ РОЗЕВ 1КГР.", 149)])
    check("endings still match", all(best(q, item(n, 50)) for q, n in (("банани 1кг", "БАНАНА 1КГ"), ("сирење кравјо 1кг", "СИРЕЊЕ КРАВЈИ КГ"), ("јајца 10/1", "ЈАЈЦАКАМКО Л 10/1"), ("филе 1кг", "ПИЛЕШКИ ФИЛЕТИ 1КГ"))))
    check("leaving out also takes related words", not best("млеко 1л -чоколадо", item("МЛЕКО ЧОКОЛАДНО 1Л", 40)))
    butter = best("путер 250г", item("КОЛАЧИ ВИЕНА ПУТЕР 250ГР", 49), item("ТОРТИ СО ПУТЕР 250Г", 40), item("ПУТЕР БИМИЛК 250Г", 190))
    check("cookies with butter do not count as butter", butter == [("ПУТЕР БИМИЛК 250Г", 190)], butter)
    check("cheese for a pizza is cheese", best("кашкавал 400г", item("КАШКАВАЛ ЗА ПИЦА 400Г", 150)) == [("КАШКАВАЛ ЗА ПИЦА 400Г", 150)])
    check("a comma separates whole items only", [g.split_list(t) for t in ("млеко 1л, леб 500г", "млеко, 1л", "млеко 1л, -чоколадно", "млеко 3,2% 1л")]
          == [["млеко 1л", "леб 500г"], ["млеко, 1л"], ["млеко 1л, -чоколадно"], ["млеко 3,2% 1л"]])
    check("and are marked when nothing else is there", "CHECK" in g.line(g.find(g.Query("путер 250г"), [item("КОЛАЧИ ПУТЕР 250ГР", 49)])[0])
          and "CHECK" not in g.line(g.find(g.Query("колачи путер 250г"), [item("КОЛАЧИ ПУТЕР 250ГР", 49)])[0]))
    check("a brand in both alphabets", best("coca cola 2л", item("КОКА КОЛА 2Л", 92)) and best("кока кола 2л", item("COCA COLA 2L", 92)))
    check("SPAR is asked for the clearest word first", g.Query("coca cola zero 1.5l").clearest == ["koka", "kola", "zero", "coca", "cola"], g.Query("coca cola zero 1.5l").clearest)
    search, tried = g.spar_search, []

    def crowded(store, word):
        tried.append(word)
        if word != "zero":
            raise g.TooMany
        return [item("KOKA KOLA ZERO 1.5L", 70) | {"id": 1}]
    g.spar_search = crowded
    code, out = run("search", "coca cola zero 1.5l", "--chains", "spar", "--fresh")
    check("and for the next one when there are too many", code == 0 and tried == ["koka", "kola", "zero"] and "KOKA KOLA ZERO" in out, (tried, out))
    tried.clear()
    check("or it says so, and asks for each word once", "too many" in run("basket", "coca cola 1l", "coca cola 2l", "--chains", "spar", "--fresh")[1] and tried == ["koka", "kola", "coca"], tried)
    tried.clear()
    run("search", "coca cola", "--chains", "spar")
    check("too many is remembered", not tried, tried)
    shelf = {"kola": [item("KOKA KOLA 1L", 60) | {"id": 1}]}
    g.spar_search = lambda store, word: tried.append(word) or shelf.get(word, [])
    code, out = run("basket", "coca cola 1l", "KOLA 1L", "kola 1l", "--chains", "spar", "--fresh")
    check("nothing found: the next word is asked, and each only once", code == 0 and "for 3 of 3" in out and tried == ["koka", "kola"], (tried, out))
    tried.clear()
    run("search", "heineken", "--chains", "spar", "--fresh")
    check("the other spelling is asked last", tried == ["hajneken", "heineken"], tried)
    g.spar_search = search


def test_lookalikes():
    def best(text, *names):
        return [i["name"] for i in g.find(g.Query(text), [g.product(name, 50 + n) for n, name in enumerate(names)]) if i["match"] == "ok"]
    for text, wrong, right in (
            ("путер 250г", "ПУТЕР? ОД КИКИРИКИ НУТИНИ 250ГР.", "ПУТЕР БИМИЛК 250Г"), ("пиво 0.5л", "ШИШЕ ПИВО 0.33/0.5 Л", "ПИВО СКОПСКО 0.5Л ШИШЕ"),
            ("чоколадо 100г", "ТОПЛО ЧОКОЛАДО 100гр ЧОКОМИЛ", "ЧОКОЛАДО БАРОН СО МЛЕКО 100Г"), ("чоколадо 100г", "PUDING ČOKOLADO 100GR", "ČOKOLADO MILKA 100GR"),
            ("чоколадо 100г", "СУВО ГРОЗЈЕ ЧОКОЛАДИРАНО 100ГР", "ЧОКОЛАДО 100Г"), ("чоколадо 100г", "ČOKOLADO ZA GOTVEWE 100GR", "ЧОКОЛАДО 100Г"),
            ("кашкавал 400г", "ВИОФАСТ КАШКАВАЛ 100% ПОСЕН 400Г", "КАШКАВАЛ 400Г"), ("кашкавал 400г", "ИРКО РАСТИТЕЛЕН КАШКАВАЛ 400Г", "КАШКАВАЛ КРАВЈИ 400Г"), ("млеко 400мл", "НИВЕА МЛЕКО ЗА ТЕЛО 400МЛ", "МЛЕКО 400МЛ"),
            ("чоколадо 50г", "ПРОТЕИН БАР ЧОКОЛАДО 50ГР", "РОШЕН ЧОКОЛАДО БАР ДАРК 50ГР"), ("чоколадо 100г", "МУСЛИ ЧОКОЛАДО 100Г", "ЧОКОЛАДО МЕРСИ КАФЕ КРЕМ 100ГР"),
            ("млеко 1л", "МЛЕКО ПЛАНТИНО ОД СОЈА, КЛАСИК 1Л", "МЛЕКО 1Л"), ("млеко 1л", "РС МЛЕКО ОД ОРИЗ 1Л", "МЛЕКО 1Л"), ("млеко 1л", "МЛЕКО ОД БАДЕМ 1Л", "МЛЕКО 1Л"), ("млеко 1л", "МЛЕКО ОД ОВЕС 1Л", "МЛЕКО 1Л"),
            ("сирење 200г", "ВИОФАСТ ПОСНО БЕЛО СИРЕЊЕ 200ГР", "БЕЛО СИРЕЊЕ 200ГР"), ("путер 250г", "ПУТЕР ОД ЛЕШНИЦИ 250Г", "ПУТЕР 250Г"), ("туна 160г", "КРЕКЕР ТУНА 160Г", "ТУНА ВО РАСТИТЕЛНО МАСЛО 160ГР")):
        check(f"{wrong} is not {text}", best(text, wrong, right) == [right], best(text, wrong, right))
    check("unless it is asked for", best("путер од кикирики 250г", "ПУТЕР ОД КИКИРИКИ 250Г") and best("топло чоколадо 100г", "ТОПЛО ЧОКОЛАДО 100Г")
          and best("бисквити чоколадо 155г", "ОВЕСНИ БИСКВИТИ СО ТЕМНО ЧОКОЛАДО 155ГР") and best("соја млеко 1л", "МЛЕКО ОД СОЈА 1Л")
          and best("чоколадо со млеко 100г", "ЧОКОЛАДО СО МЛЕКО И БАДЕМИ 100Г") and best("млеко од овес 1л", "МЛЕКО ОД ОВЕС 1Л")
          and best("путер од ореви 250г", "ПУТЕР ОД ОРЕВ 250Г") and best("чоколадно млеко 250мл", "ПРОТЕИНСКО ЧОКОЛАДНО МЛЕКО 250МЛ") and best("шише 0.5л", "ШИШЕ 0.5Л") and best("млеко за тело 400мл", "МЛЕКО ЗА ТЕЛО 400МЛ"))

    def row(*prices):
        return [[g.product(f"ПИВО {p} 0.5Л", p) for p in prices]]
    found = {"vero": row(10, 12, 40), "kam": row(40), "spar": row(38), "dim": row(30)}
    g.mark_cheap(found, 0)
    check("a far lower price is marked, with a usual one next", [i["price"] for i in found["vero"][0]] == [10, 40, 12] and "less than half" in g.line(found["vero"][0][0]), found["vero"])
    check("a good price is not", not any("far_cheaper" in found[c][0][0] for c in ("kam", "spar", "dim")))
    few = {"vero": row(10), "kam": row(40), "spar": row(38)}
    g.mark_cheap(few, 0)
    check("two other shops are too few to tell", "far_cheaper" not in few["vero"][0][0])


def test_short_lists():
    whole, sizes = g.LISTS["vero"], {"89": 5, "94": 250}
    g.LISTS["vero"] = lambda store: read.append(store) or {"updated": "", "products": [g.product(f"МЛЕКО {n} 1Л", 50 + n) for n in range(sizes[store])]}
    read = []
    code, out = run("search", "млеко 1л", "--chains", "vero", "--near", "Аеродром, Тетово", "--store", "vero:89", "--fresh")
    check("a short list is said", code == 0 and "only 5 products, so most of what it sells is missing" in out, out)
    code, out = run("search", "млеко 1л", "--chains", "vero", "--near", "Аеродром, Тетово", "--fresh")
    check("a full list of another store is better", "Vero, ВЕРО 3" in out and "ВЕРО 1 publishes no full list" in out and "only" not in out, out)
    read.clear()
    run("search", "млеко 1л", "--chains", "vero", "--near", "Аеродром, Тетово")
    check("a short list is remembered too", not read, read)
    out = run("search", "млеко 1л", "--chains", "vero", "--store", "vero:89", "--json")[1]
    check("JSON says it too", json.loads(out)["stores"]["vero"]["only_products"] == 5
          and json.loads(run("basket", "млеко 1л", "--chains", "vero", "--store", "vero:89", "--json")[1])["chains"][0]["only_products"] == 5, out)
    stores_of, g.stores_of = g.stores_of, lambda chain, fresh: [{"id": str(n), "name": f"ВЕРО {n}", "town": "Скопје" if n < 20 else "Тетово"} for n in range(25)]
    ids = [s["id"] for s in g.candidates("vero", argparse.Namespace(store=[], near="Тетово", fresh=False))]
    check("every store in the town comes before another town", ids == ["20", "21", "22", "23", "24", "0", "1", "2"], ids)
    g.stores_of = stores_of
    del sizes["94"]

    def broken(store):
        if store not in sizes:
            raise failure
        return short(store)
    short, g.LISTS["vero"], failure = g.LISTS["vero"], broken, ValueError("not JSON")
    code, out = run("search", "млеко 1л", "--chains", "vero", "--near", "Аеродром, Тетово", "--fresh")
    check("nor does an unreadable one", code == 0 and "only 5 products" in out, out)
    failure = g.GroceryError("HTTP 503")
    code, out = run("search", "млеко 1л", "--chains", "vero", "--near", "Аеродром, Тетово", "--fresh")
    check("a failing store does not lose a short list", code == 0 and "Vero, ВЕРО 1" in out and "only 5 products" in out, out)
    sizes = {"94": 250}
    out = run("search", "млеко 1л", "--chains", "vero", "--near", "Аеродром, Тетово", "--fresh")[1]
    check("a store that failed is not called empty", "ВЕРО 1 could not be read (HTTP 503), so this is another store" in out, out)
    sizes.clear()
    check("the error is told when nothing is left", "HTTP 503" in run("search", "млеко 1л", "--chains", "vero", "--fresh")[1])
    g.LISTS["vero"] = whole
    run("search", "млеко", "--chains", "vero", "--fresh")


def test_zito():
    asked.clear()
    code, out = run("basket", "путер 250г", "Путер 250гр", "млеко 1л", "--chains", "zito", "--fresh")
    words = [urllib.parse.parse_qs(u.partition("?")[2]).get("search") for u in asked if "search=" in u]
    check("Žito is also searched, for each word once", code == 0 and "189 MKD  ПУТЕР 250ГР" in out and "for 3 of 3" in out
          and sorted(w[0] for w in words if w and w[0]) == ["млек", "путер"], (words, out))
    asked.clear()
    run("search", "путер 250г", "--chains", "zito")
    check("and the answer is kept", not asked, asked)
    check("the stores keep their order", [s["id"] for s in g.zur_stores("zur")] == ["17", "18"])


def test_local():
    everywhere = g.default_chains("Скопје", [])
    check("local chains stay out elsewhere", "elida" in everywhere and not set(g.LOCAL) & set(everywhere) and g.default_chains("", []) == everywhere)
    check("and come with their town", "angro" in g.default_chains("Карпош, Bitola", []) and "ruza" in g.default_chains("Радовиш", []) and "angro" in g.default_chains("Демир Хисар", []))
    check("or with their store", "futura" in g.default_chains("", ["futura:5"]))
    stores = g.stores_of("elida", False)
    check("Elida's addresses", [(s["id"], s["town"]) for s in stores] == [("5", "Куманово"), ("7", "Скопје")], stores)
    check("Elida in Skopje", "Elida, Продавница 18 (Скопје)" in run("search", "млеко", "--chains", "elida")[1])
    code, out = run("search", "млеко 1л", "--near", "Прилеп")
    check("the only town of a chain", code == 0 and "## Futura, Продавница 1 (Прилеп): 1 found" in out and "Crvena" not in out and "Angro" not in out, out)
    code, out = run("search", "млеко 1л", "--near", "Радовиш", "--chains", "ruza")
    check("an unknown town is said", "Crvena Ruža, Продавница 1 (in Струмица or Василево or Радовиш: its site does not say which)" in out, out)
    check("a named town wins", [s["id"] for s in g.near(g.stores_of("angro", False), "Демир Хисар")] == ["6"] and len(g.near(g.stores_of("angro", False), "Битола")) == 2)
    check("the list of chains tells the towns", "futura: Futura, https://futura.proverkanaceni.mk/ (only with --near Прилеп)" in run("chains")[1])
    check("all stores are listed", "ruza:5" in run("stores")[1])


def test_text():
    for text, size in {"МЛЕКО 1Л": ("ml", 1000), "СОК 0,25л": ("ml", 250), "ПИВО 6x0.5Л": ("ml", 3000), "МИЛКФРИШ 4х100гр": ("g", 400), "400g+80g": ("g", 480),
                       "ЈАЈЦА 10/1 М": ("pcs", 10), "ПЕЛЕНИ 7-18КГ 60/1": ("pcs", 60), "ПЕЛЕНИ 7-18 КГ/16ПАР.": ("pcs", 16), "ПЕЛЕНИ 7–18КГ 60/1": ("pcs", 60), "ПЕЛЕНИ 7  -  18 КГ 50/1": ("pcs", 50), "БАНАНИ ЗРЕЛИ КГ": ("g", 1000),
                       "БАНАНИ кгр РЕФУС": ("g", 1000), "МЛЕКО 2.8% 1л": ("ml", 1000), "ЈАЈЦА 10/1 Л": ("pcs", 10), "КОКТА 6/1Л": ("ml", 6000), "МЛЕКО 1/2 Л": ("ml", 500), "КАФЕ 1/4КГ": ("g", 250), "ЛАМПИОНИ 1/2 10ЦМ": None, "КОКА КОЛА 2Х1.250МЛ": ("ml", 2500), "REXONA DEO 48H 50ML": ("ml", 50), "REXONA 48 H 50ML": ("ml", 50), "REXONA 48H50ML": ("ml", 50), "PIVO 6h0.5L": ("ml", 3000), "VODA 6 x 1.5L": ("ml", 9000), "KOKA KOLA 2h1.25L": ("ml", 2500), "WC 1/1": None, "ТОРТА 350": None, "ГОЛЕМ ЛЕБ": None}.items():
        check(f"size of {text}", g.size_of(text) == size, g.size_of(text))
    for text, value in {"1299": 1299, "12.50": 12.5, "12,50 ден.": 12.5, "1,140ден.": 1140, "1.299,00": 1299, "1,299.00": 1299, "1 299,00": 1299, "16999.00": 16999, "129.00 -30.27%": 129, "": None}.items():
        check(f"the price {text}", g.number(text) == value, g.number(text))
    check("a unit price tells the size", g.size_from_unit_price(25, "100 гр = 10.00 ден.") == ("g", 250) and g.size_from_unit_price(47, "4.70 100 МЛ") == ("ml", 1000)
          and g.size_from_unit_price(142, "1КГР = 142.00 ден.") == ("g", 1000))
    check("also above a thousand", g.size_from_unit_price(45.6, "1 кг = 1,140 ден.") == ("g", 40), g.size_from_unit_price(45.6, "1 кг = 1,140 ден."))
    check("and with a space", g.size_from_unit_price(45.6, "1 кг = 1 140 ден.") == ("g", 40) and g.size_from_unit_price(14, "140,00 100 гр") == ("g", 10))
    check("a wrong unit price does not", g.size_from_unit_price(43, "1 гр = 438.00") is None and g.size_from_unit_price(43, "945 ден/парче") is None)
    check("both alphabets are the same", g.words("Шеќер Ѓорче љубов") == g.words("Šeḱer Ǵorče ljubov") == g.words("sheker gorche ljubov"), (g.words("Шеќер Ѓорче љубов"), g.words("sheker gorche ljubov")))
    q = g.Query("2x млеко 1л -чоколадно")
    check("an item is read", (q.count, q.words, q.without, q.size) == (2, ["mleko"], ["cokoladno"], ("ml", 1000)), vars(q))
    check("a fat percentage is a word, not a size", g.Query("млеко 2.8% 1л").words == ["mleko", "2.8%"])
    for text in ("пелени 7-18кг 60/1", "пелени 7 -18 кг 60/1", "пелени 7–18кг 60/1"):
        q = g.Query(text)
        check(f"both weights count in {text}", q.words == ["peleni", "7", "18"] and not q.without and q.size == ("pcs", 60)
              and g.match(q, g.product("ПЕЛЕНИ 7-18КГ 60/1", 900)) == 2 and g.match(q, g.product("ПЕЛЕНИ 7-12КГ 60/1", 800)) == 0, vars(q))
    for text, count, size in (("2x 2 во 1 кафе 20г", 2, ("g", 20)), ("2x 1л млеко", 2, ("ml", 1000)), ("4x100г јогурт", 1, ("g", 400)), ("млеко 1/2 л", 1, ("ml", 500))):
        q = g.Query(text)
        check(f"how many in {text}", (q.count, q.size) == (count, size), vars(q))
    eggs = g.Query("јајца 10/1 Л")
    check("the class of the eggs counts", g.match(eggs, g.product("ЈАЈЦА 10/1 Л", 90)) == 2 and g.match(eggs, g.product("ЈАЈЦА 10/1 М", 80)) == 0 and eggs.size == ("pcs", 10), vars(eggs))
    check("an item without a product is refused", "names no product" in refused(lambda: g.Query("2x 1л")))
    check("SPAR's keyboard code", g.spar_word("кашкавал") == "KA[KAVAL" and g.spar_word("čokolado") == "^O_OLADO" and g.spar_word("cokolado") == "_O_OLADO" and g.spar_word("џем") == "XEM"
          and g.spar_word("džem") == g.spar_word("dzhem") == "_EM" and g.spar_word("gjubre") == "_UBRE"
          and g.spar_word("sheker") == g.spar_word("seker") == "_E_ER" and g.spar_word("kok") == "KOK" and g.spar_word("шеќер") == "[E]ER", g.spar_word("cokolado"))

    def item(name, price=50, about=""):
        return g.product(name, price, about)
    names = [item("КАШКАВАЛ ТРНИЦА 400Г", 250), item("ПИРОШКИ СО КАШКАВАЛ 400Г", 90), item("КРЕМ 400Г", 20, "КАШКАВАЛ"), item("КАШКАВАЛ 1КГ", 500), item("КАШКАВАЛ 450Г", 260)]
    found = g.find(g.Query("кашкавал 400г"), names)
    check("the product itself comes before something made with it", [i["match"] for i in found] == ["ok", "size", "size", "words", "words"] and found[0]["price"] == 250, found)
    check("then the nearest size", found[1]["size"] == ("g", 450), found[1])
    check("about a size", sum(i["match"] == "ok" for i in g.find(g.Query("кашкавал ~400г"), names)) == 2)
    check("with is fine when the user says so", g.match(g.Query("чоколадо со лешник"), item("ЧОКОЛАДО СО ЛЕШНИК 100Г")) == 2 and g.match(g.Query("млеко"), item("МЛЕКО СО ЧЕП 1Л")) == 2)
    check("a short word must be whole", g.match(g.Query("леб"), item("ЛЕБЕД 1")) == 0 and g.match(g.Query("леб"), item("ЛЕБ БЕЛ")) == 2)
    check("other endings of a word", g.match(g.Query("банани"), item("БАНАНА КГ")) == 2)
    check("a shortened name is a weaker match", g.match(g.Query("чоколадо милка"), item("ЧОКОЛ. МИЛКА 100Г")) == 1)
    first = g.find(g.Query("банани"), [item("СОК БАНАНА 1Л", 40), item("БАНАНИ КГ", 70)])[0]
    check("without a size the product named first wins", first["name"] == "БАНАНИ КГ", first)
    same = [g.product("МЛЕКО", 50, unit_price=f"1 л = {n}") for n in (50, 100)]
    check("the same name in two sizes stays apart", len(g.find(g.Query("млеко 1л"), same)) == 2 and g.find(g.Query("млеко 1л"), same)[0]["match"] == "ok")
    check("dates without zeros", g.age("1.1.2020 08:00") > 300 and g.age("2020-01-01T01:09:23") > 300 and g.age("") is None)
    card = g.product("ВИНО 1Л", 199, "", "", 289, "ЛОЈАЛНОСТ")
    check("a card price is not the price", card["price"] == 289 and card["card_price"] == 199 and "regular" not in card, card)
    check("an ended card price is not shown", "card_price" in g.today(card | {"until": SOON}) and "card_price" not in g.today(card | {"until": PAST}) and g.today(card | {"until": PAST})["price"] == 289)
    check("a card price alone is not used", g.product("ВИНО 1Л", 199, promo="ЛОЈАЛНОСТ") is None)
    check("a gift is not a product", g.product("ГРАТИС ТОПКА", 1) is None)


def test_kam():
    head = [(11, 544, "Назив"), (6, 567, "Датум")]
    sheet = [*head, (19, 434, "ЛАЈБИЦИ"), (19, 434, "СЛИБО"), (28, 424, "ДИЕТ"), (28, 424, "  250"), (28, 424, "Г"), (112, 432, " 25"), (112, 432, "ден"), (112, 432, ". 100 "),
             (183, 432, "гр"), (183, 432, " = 10.00  "), (203, 420, "ден"), (203, 420, "."), (268, 433, "СЛАТКИ\n"), (378, 432, "Да"), (462, 432, "  25"), (462, 432, "ден"), (462, 432, "."),
             (17, 396, "БОНБОНИ"), (112, 394, " 24"), (112, 394, "ден"), (112, 394, "."), (378, 394, "Да"), (462, 394, "  30"), (462, 394, "ден")]
    rows = g.kam_rows([sheet])
    check("KAM's PDF rows are put together", len(rows) == 2 and g.words(rows[0][0]) == g.words("ЛАЈБИЦИ СЛИБО ДИЕТ 250Г") and g.number(rows[0][1]) == 25 and rows[1][3] == "Да", rows)


def test_chains():
    g.fetch = fake_fetch
    code, out = run("stores", "--chains", "vero,stokomak,spar")
    check("stores and their towns", code == 0 and "vero:94  ВЕРО 3, Ул. Видое бр.7 – Тетово (Тетово)" in out and "(Скопје)" in out and "stokomak:2  КУМАНОВО 2 (Куманово)" in out
          and "SPAR M.1 Štip (Штип)" in out, out)
    code, out = run("search", "млеко", "1л", "-чоколадно", "--near", "Скопје", "--chains", "vero,ramstore,stokomak,spar,kam")
    check("cheapest first, without what is not sold", code == 0 and out.index("БИТОЛСКО") < out.index("АЛПИ") and "НЕМА" not in out and "ЧОКОЛАДНО" not in out, out)
    check("the promotion and its end", f"promotion, normally 76 MKD, until {SOON}" in out, out)
    check("every page is read", "45 MKD  МЛЕКО 1л." in out, out)
    check("a chain without a store there is named", 'SPAR: no store matches "Скопје"' in out, out)
    check("a chain that fails is named and the others go on", "KAM: HTTP 503 from kam.com.mk" in out, out)
    before = len(asked)
    run("search", "леб", "--near", "Скопје", "--chains", "vero")
    check("a list is read once", len(asked) == before, asked[before:])
    run("search", "леб", "--near", "Скопје", "--chains", "vero", "--fresh")
    check("unless asked for a fresh one", len(asked) > before)
    code, out = run("search", "шеќер", "1кг", "--chains", "zur")
    check("broken letters are repaired", "55 MKD  ЖИТО ШЕЌЕР 1КГ" in out and "OLD" in out if (DAY - datetime(2026, 12, 31)).days > g.STALE_DAYS else "ЖИТО ШЕЌЕР" in out, out)
    code, out = run("search", "вино", "--chains", "ramstore")
    check("a card price is shown apart", "289 MKD  ВИНО БЕЛО" in out and "199 MKD with the shop's card" in out, out)
    check("bonus points do not change the price", "95 MKD  ДОРИНА" in run("search", "дорина", "--chains", "ramstore")[1])
    code, out = run("search", "кашкавал", "--chains", "stokomak", "--store", "stokomak:3")
    check("loose goods have a price per kilogram", "КАШКАВАЛ рефус (1 kg, 400 MKD per kg)" in out, out)
    code, out = run("search", "млеко", "--chains", "vero", "--store", "vero:7")
    check("an unknown store is said", code == 1 and "no store 7" in out, out)
    for text in ("сирење 1кг", "sirenje 1kg", "twix 50g", "sheker 1kg", "шеќер 1кг", "mleko 1l -cokoladno"):
        code, out = run("search", text, "--chains", "spar")
        check(f"SPAR's other letters, {text}", "1 found" in out, out)
    shops = [{"id": "1", "name": "А", "address": "Климент Охридски 5", "town": "Скопје"}, {"id": "2", "name": "Б", "address": "", "town": "Охрид"}]
    check("a town is not a street", [s["id"] for s in g.near(shops, "Охрид")] == ["2"] and [s["id"] for s in g.near(shops, "Климент")] == ["1"])
    check("a store is listed once", [s["id"] for s in g.near(shops, "Климент, Скопје, Охрид")] == ["1", "2"])
    check("the name says more than the street", g.town_of({"name": "Аеродром", "address": "ул. Велес 3"}) == "Скопје" and g.town_of({"name": "ВЕРО 3", "address": "Ул. Видое – Тетово"}) == "Тетово"
          and g.town_of({"name": "ВЕРО 5", "address": "ул. Велес 3, Скопје"}) == "Скопје")
    check("how many products to show is not a store", "100" not in run("stores", "--chains", "stokomak")[1])
    code, out = run("search", "млеко", "1л", "--near", "Штип", "--chains", "ramstore")
    check("a store without prices is replaced and named", code == 0 and "49 MKD  МЛЕКО КОРАБ" in out and "РАМСТОРE ШТИП publishes no full list" in out, out)
    code, out = run("search", "млеко", "--chains", "ramstore", "--store", "ramstore:ramstore-shtip")
    check("unless the user asked for that one", code == 1 and "the store's list is empty" in out, out)
    check("an unknown chain is refused", run("search", "млеко", "--chains", "lidl")[0] == 2)


def test_basket():
    args = ("--chains", "vero,ramstore,stokomak", "--near", "Скопје")
    code, out = run("basket", "2x млеко 1л -чоколадно", "леб 500г", "кашкавал 400г", *args)
    check("the chain with most of the list comes first", code == 0 and re.search(r"item\(s\)\n- Vero[^\n]*: 405 MKD for 3 of 3\n", out), out)
    check("what is missing is named with its price elsewhere", "Stokomak, КАРПОШ 2 (Скопје): 250 MKD for 2 of 3; not found: леб 500г (what other shops have of these costs from 35 MKD)" in out, out)
    check("two shops", "Two shops: Vero and Stokomak, 285 MKD for 3 of 3, 120 MKD less than Vero alone" in out, out)
    check("the nearest product is shown for a missing one", "Ramstore: not found; closest: 49 MKD  МЛЕКО КОРАБ 1Л" in run("basket", "млеко 2л", *args)[1])
    check("an ended promotion counts at the normal price", "35 MKD  ЛЕБ БЕЛ 500ГР" in out and f"the promotion to 30 MKD ended on {PAST}" in out, out)
    check("and is no promotion", "ЛЕБ" not in run("search", "леб", "--promo", "--chains", "vero")[1])
    code, out = run("basket", "млеко 1л", "--json", "--near", "Охрид", "--chains", "vero")
    check("JSON also when nothing could be compared", code == 1 and json.loads(out)["chains"] == [] and "vero" in json.loads(out)["not_compared"], out)
    code, out = run("basket", "млеко", *args)
    check("an item without a size is refused", code == 2 and "without a size" in out, out)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "list.txt"
        path.write_text("# листа\n\nмлеко 1л\n", encoding="utf-8-sig")
        code, out = run("basket", "--file", str(path), "--json", *args)
    data = json.loads(out)
    check("a file and JSON", code == 0 and data["items"] == ["млеко 1л"] and data["chains"][0]["chain"] == "vero" and data["chains"][0]["total"] == 40, out)
    check("an empty list is refused", run("basket", *args)[0] == 2)


def test_changed():
    whole = g.fetch
    g.fetch = lambda url, data=None, kind="": whole(url, data, kind) if "_" not in url else b"<html>new design</html>"
    code, out = run("search", "млеко", "--chains", "vero", "--fresh")
    check("a page that changed is an error, not an empty answer", code == 1 and "has probably changed" in out, out)
    g.fetch = lambda url, data=None, kind="": whole(url, data, kind) if "_2" not in url else b"<html>new design</html>"
    code, out = run("search", "млеко", "--chains", "vero", "--fresh")
    check("also when only a later page is broken", code == 1 and "page 2 of its list has no products" in out, out)
    g.fetch = lambda url, data=None, kind="": whole(url, data, kind) if "_1." not in url else whole(url, data, kind).replace(b"<td", b"<div")
    check("also when only the first page is broken", "page 1 of its list has no products" in run("search", "млеко", "--chains", "vero", "--fresh")[1])
    empty = {"data": [], "meta": {"last_page": 3}}
    first = {"data": [{"id": 1, "name": "MLEKO 1L", "sale": "9", "regular": "9", "available": "1"}], "meta": {"last_page": 3}}
    g.fetch = lambda url, data=None, kind="": whole(url, data, kind) if "products" not in url else json.dumps(first if "page=1&" in url else empty).encode()
    check("also in SPAR's search", "page 2 of its search" in run("search", "млеко", "--chains", "spar", "--fresh")[1])
    g.fetch = lambda url, data=None, kind="": b"<html>"
    check("also in the API", "has changed" in run("search", "млеко", "--chains", "spar", "--fresh")[1])
    g.fetch = lambda url, data=None, kind="": json.dumps({"data": [{"id": 1, "name": None, "city": None, "active": True}]}).encode() if "spar" in url else whole(url, data, kind)
    code, out = run("search", "млеко", "--chains", "vero,spar", "--fresh")
    check("one broken chain does not stop the others", code == 0 and "SPAR: its list of stores has changed" in out, out)
    g.fetch, opened = REAL_FETCH, g.urllib.request.urlopen

    def cut(*_, **__):
        raise g.http.client.IncompleteRead(b"x")
    g.urllib.request.urlopen, g.time.sleep = cut, lambda _: None
    check("a cut answer is an error of that site", "did not answer" in refused(lambda: g.fetch("https://a.example/")))
    g.urllib.request.urlopen, g.fetch = opened, whole


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as cache:
        os.environ["MK_GROCERY_CACHE"] = cache
        test_text()
        test_kam()
        test_chains()
        test_zito()
        test_local()
        test_quality()
        test_short_lists()
        test_lookalikes()
        test_basket()
        test_changed()
    print(f"\n{fails} failure(s)")
    sys.exit(1 if fails else 0)
