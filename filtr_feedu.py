"""Pobiera feed Stürmera i zapisuje mały plik dla sklepu testgorzow.pl.

Zasady:
- klucz API tylko ze zmiennej środowiskowej STUERMER_API_KEY (GitHub Secret),
- ceny zakupu (prices/net, prices/gross) są pomijane i nigdzie nie trafiają,
- cena 0 = brak ceny -> produkt pomijany,
- do sklepu idą tylko produkty z pliku wybrane.txt (po jednym SKU w linii).
"""
import csv
import json
import os
import sys
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

import requests

URL = "https://stuermer-maszyny.pl/api/lm_product_feed"
MAG_PL = {"6"}  # tylko "Magazyn Polska" (decyzja Pawła 24.12.2026)
ROOT = os.path.dirname(os.path.abspath(__file__))
TMP = os.path.join(ROOT, "feed.xml")


def pobierz():
    key = os.environ.get("STUERMER_API_KEY", "").strip()
    if not key:
        sys.exit("Brak STUERMER_API_KEY w Secrets.")
    with requests.get(URL, auth=(key, ""), stream=True, timeout=(30, 600)) as r:
        if r.status_code != 200:
            sys.exit(f"Feed zwrócił HTTP {r.status_code}: {r.text[:300]}")
        with open(TMP, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)


def liczba(txt):
    try:
        return float((txt or "0").replace(",", "."))
    except ValueError:
        return 0.0


def czytaj():
    for _, el in ET.iterparse(TMP, events=("end",)):
        if el.tag != "product":
            continue
        p = {
            "id": el.findtext("id", ""),
            "sku": (el.findtext("reference") or "").strip(),
            "nazwa": (el.findtext("name") or "").strip(),
            # tylko ceny katalogowe; net/gross (zakup) celowo nieczytane
            "katalog_brutto": liczba(el.findtext("prices/catalog_gross")),
            "katalog_netto": liczba(el.findtext("prices/catalog_net")),
            "promo_brutto": liczba(el.findtext("prices/catalog_promo_gross")),
            "stan_pl": 0,
            "stan_de": 0,
            "stan_salon": 0,
            "zdjecia": [i.text.strip() for i in el.findall("images/image") if i.text],
            "cechy": {},
        }
        for w in el.findall("warehouses/item"):
            q = int(liczba(w.findtext("quantity")))
            if w.findtext("id") in MAG_PL:
                p["stan_pl"] += q
            elif w.findtext("id") == "9":
                p["stan_de"] += q
            elif w.findtext("id") == "3":
                p["stan_salon"] += q
        for c in el.findall("features/item"):
            n = (c.findtext("name") or "").strip()
            if n:
                p["cechy"][n] = (c.findtext("value") or "").strip()
        el.clear()
        yield p


def main():
    if "--bez-pobierania" not in sys.argv:
        pobierz()
    wybrane_plik = os.path.join(ROOT, "wybrane.txt")
    wybrane = set()
    if os.path.exists(wybrane_plik):
        with open(wybrane_plik, encoding="utf-8") as f:
            wybrane = {l.split("#")[0].strip() for l in f if l.split("#")[0].strip()}
    # wybrane_de.txt: wyjątki (decyzja Pawła 24.12.2026) - towar wystawiany ze stanem z magazynu
    # w Niemczech (pusta kategoria lub elektrody otulone); stan = Polska + Niemcy
    de_plik = os.path.join(ROOT, "wybrane_de.txt")
    wybrane_de = set()
    if os.path.exists(de_plik):
        with open(de_plik, encoding="utf-8") as f:
            wybrane_de = {l.split("#")[0].strip() for l in f if l.split("#")[0].strip()}
    wybrane |= wybrane_de
    # wybrane_salon.txt: pojedyncze egzemplarze z salonu pokazowego Stürmera (decyzja Pawła 24.12.2026)
    salon_plik = os.path.join(ROOT, "wybrane_salon.txt")
    wybrane_salon = set()
    if os.path.exists(salon_plik):
        with open(salon_plik, encoding="utf-8") as f:
            wybrane_salon = {l.split("#")[0].strip() for l in f if l.split("#")[0].strip()}
    wybrane |= wybrane_salon

    os.makedirs(os.path.join(ROOT, "wynik"), exist_ok=True)
    katalog = open(os.path.join(ROOT, "wynik", "katalog.csv"), "w", newline="", encoding="utf-8")
    kw = csv.writer(katalog, delimiter=";")
    kw.writerow(["sku", "nazwa", "marka", "cena_katalogowa_brutto", "cena_promo_brutto",
                 "stan_PL", "stan_DE", "liczba_zdjec"])
    oferty = []
    szczegoly = {}
    for p in czytaj():
        kw.writerow([p["sku"], p["nazwa"], p["cechy"].get("Marka", ""),
                     f'{p["katalog_brutto"]:.2f}', f'{p["promo_brutto"]:.2f}',
                     p["stan_pl"], p["stan_de"], len(p["zdjecia"])])
        if p["sku"] in wybrane:
            szczegoly[p["sku"]] = {k: p[k] for k in ("id", "nazwa", "katalog_brutto", "katalog_netto",
                                                    "promo_brutto", "stan_pl", "stan_de", "stan_salon", "zdjecia", "cechy")}
            if p["katalog_brutto"] > 0:
                oferty.append(p)
    katalog.close()

    with open(os.path.join(ROOT, "wynik", "ceny-stany.xml"), "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n<offers version="1">\n')
        for p in oferty:
            stan = p["stan_pl"] + (p["stan_de"] if p["sku"] in wybrane_de else 0) \
                + (p["stan_salon"] if p["sku"] in wybrane_salon else 0)
            f.write(f'<o id="{escape(p["sku"])}" price="{p["katalog_brutto"]:.2f}" '
                    f'stock="{stan}" avail="{1 if stan > 0 else 14}">'
                    f'<name><![CDATA[{p["nazwa"]}]]></name>'
                    f'<attrs><a name="Producent"><![CDATA[{p["cechy"].get("Marka", "")}]]></a>'
                    f'<a name="Kod_producenta"><![CDATA[{p["sku"]}]]></a></attrs></o>\n')
        f.write("</offers>\n")
    with open(os.path.join(ROOT, "wynik", "szczegoly.json"), "w", encoding="utf-8") as f:
        json.dump(szczegoly, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.remove(TMP)
    print(f"Wybrane w feedzie: {len(oferty)} z {len(wybrane)}")


if __name__ == "__main__":
    main()
