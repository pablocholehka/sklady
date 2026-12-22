"""Pobiera rozkład i składy PKP Intercity z API Otwarte Dane Kolejowe (PKP PLK) i zapisuje dane.json."""
import json, os, sys, time, urllib.error, urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

API = os.environ.get("PLK_API", "https://pdp-api.plk-sa.pl/api/v1")
KLUCZ = os.environ.get("PLK_KLUCZ", "").strip()
DZIS = os.environ.get("DZIEN") or datetime.now(ZoneInfo("Europe/Warsaw")).strftime("%Y-%m-%d")
LIMIT_TRAS = 80  # pakiet Basic: 100 zapytań na godzinę

STACJA = "stationId orderNumber arrivalTime departureTime arrivalDay departureDay arrivalPlatform departurePlatform arrivalTrack departureTrack stopTypeName".split()


def pobierz(sciezka, proby=4):
    for n in range(proby):
        try:
            z = urllib.request.Request(API + sciezka, headers={"X-API-Key": KLUCZ, "Accept": "application/json", "User-Agent": "sklady-pociagow"})
            with urllib.request.urlopen(z, timeout=180) as o:
                return json.load(o)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                sys.exit(f"PLK odrzuciło klucz (błąd {e.code}). Sprawdź sekret PLK_KLUCZ.")
            if e.code in (400, 404, 429):
                raise
            print(f"Błąd {e.code}, próba {n + 1}")
        except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError) as e:
            print(f"Problem z połączeniem ({type(e).__name__}), próba {n + 1}")
        if n < proby - 1:
            time.sleep(20 * (n + 1))
    sys.exit("PLK nie odpowiada. Na stronie zostają poprzednie dane.")


def wybierz(o, pola):
    return {p: o[p] for p in pola if o.get(p) is not None}


def znajdz_trase(x, order_id):
    """Szuka w odpowiedzi obiektu trasy o danym orderId."""
    if isinstance(x, dict):
        if x.get("orderId") == order_id and "compositions" in x:
            return x
        x = list(x.values())
    if isinstance(x, list):
        for y in x:
            t = znajdz_trase(y, order_id) if isinstance(y, (dict, list)) else None
            if t:
                return t


def uzupelnij(trasy):
    """Gdy skład zaczyna się w środku trasy, pyta o cały pociąg. Kończy, jeśli to nic nie wnosi."""
    lista = [t for t in trasy if t.get("compositions") and t["compositions"][0].get("startStationOrder", 1) > min(s["orderNumber"] for s in t["stations"])]
    dodane = 0
    for n, t in enumerate(lista[:LIMIT_TRAS]):
        if n == 5 and not dodane:
            print("Zapytania o pojedyncze pociągi nie dają wcześniejszych składów, pomijam resztę.")
            break
        try:
            c = (znajdz_trase(pobierz(f"/schedules/route/{t['scheduleId']}/{t['orderId']}", 2), t["orderId"]) or {}).get("compositions") or []
        except urllib.error.HTTPError as e:
            print(f"Zapytanie o pociąg: błąd {e.code}, pomijam resztę.")
            break
        c = [k for k in c if k.get("wagons") and (not k.get("operatingDates") or any(str(d)[:10] == DZIS for d in k["operatingDates"]))]
        if len({k.get("startStationOrder") for k in c}) == len(c) > len(t["compositions"]):
            t["compositions"] = c
            dodane += 1
        time.sleep(0.5)
    print(f"Składy od środka trasy: {len(lista)}, uzupełnione: {dodane}")


def main():
    if not KLUCZ:
        sys.exit("Brak klucza. Dodaj sekret PLK_KLUCZ w ustawieniach repozytorium.")
    try:
        d = pobierz(f"/schedules?dateFrom={DZIS}&dateTo={DZIS}&carriersInclude=IC&withCompositions=true")
    except urllib.error.HTTPError as e:
        sys.exit(f"PLK zwróciło błąd {e.code}. Na stronie zostają poprzednie dane.")
    trasy, sl = d.get("routes") or [], d["dictionaries"]
    if len(trasy) < 50 or not any(t.get("compositions") for t in trasy):
        sys.exit(f"Podejrzanie mało danych (pociągów: {len(trasy)}). Na stronie zostają poprzednie dane.")
    uzupelnij(trasy)
    stacje, uslugi, wynik = set(), set(), []
    for t in trasy:
        x = wybierz(t, ["orderId", "name", "nationalNumber", "commercialCategorySymbol", "operatingDates"])
        x["stations"] = [wybierz(s, STACJA) for s in t["stations"]]
        stacje |= {s["stationId"] for s in t["stations"]}
        x["compositions"] = []
        for c in t.get("compositions") or []:
            y = wybierz(c, ["startStationId", "startStationOrder", "services", "comment", "length"])
            uslugi |= set(c.get("services") or [])
            stacje.add(c.get("startStationId"))
            y["wagons"] = []
            for w in c.get("wagons") or []:
                z = wybierz(w, ["orderNumber", "handNumber", "services", "originStationId", "destinationStationId"])
                if w.get("typeCode") != "WAG":
                    z.update(wybierz(w, ["typeCode", "typeName"]))
                uslugi |= set(w.get("services") or [])
                stacje |= {w.get("originStationId"), w.get("destinationStationId")}
                y["wagons"].append(z)
            x["compositions"].append(y)
        wynik.append(x)
    slownik = {
        "stations": {str(i): sl["stations"][str(i)]["name"] for i in stacje if str(i) in sl["stations"]},
        "services": {k: sl["services"][k]["description"] for k in sorted(uslugi) if k in sl["services"]},
    }
    with open("dane.json", "w", encoding="utf-8") as f:
        json.dump({"generatedAt": d.get("generatedAt"), "period": d.get("period") or {"from": DZIS}, "dictionaries": slownik, "routes": wynik}, f, ensure_ascii=False, separators=(",", ":"))
    print(f"Zapisano {len(wynik)} pociągów na {DZIS}.")


main()
