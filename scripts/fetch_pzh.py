"""Provinciale molenbiotopen van Zuid-Holland uit de Atlas Cultuurhistorie (Cultuurhistorische Hoofdstructuur, CHS).

De provincie publiceert per traditionele windmolen een molenbiotoop (cirkel van 400 m) met een waardering.
Bron: ArcGIS-kaartdienst Cultuur/Cultuurhistorie_Nederzettingen van geoservices.zuid-holland.nl,
laag 4 (Molenbiotopen waarden, vlakken) en laag 0 (Windmolens, punten). Open te bevragen, geen sleutel nodig.
Viewer: https://apps.vertigisstudio.com/web/?app=9f054461f565485086e16b91240c01e3

Koppeling met onze molens (categorie Molen):
 1. op rijksmonumentnummer (veld RIJKSMONNO);
 2. anders op ligging: het middelpunt van de biotoop ligt binnen MAX_M meter van een molen die nog geen biotoop heeft.
    Zo'n koppeling staat als 'ligging' in de uitvoer, met de afstand en het nummer dat de provincie zelf noemt.
Biotopen die aan geen van onze molens te koppelen zijn, staan in 'niet_gekoppeld'.

Invoer : data/rce_raw.json
Uitvoer: data/pzh_biotoop.json  {opgehaald, bron, molens: {rijksmonumentnummer: [biotoop, ...]}, niet_gekoppeld: [...]}
"""
import json
import math
import sys
import time
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

from pyproj import Transformer
from shapely import wkt
from shapely.geometry import Point, Polygon

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "pzh_biotoop.json"
BASE = "https://geoservices.zuid-holland.nl/arcgis/rest/services/Cultuur/Cultuurhistorie_Nederzettingen/MapServer"
RAPPORT = "https://zuid-holland.molenbiotoop.nl/biotooprapporten/"
MAX_M = 30  # koppelen op ligging: grootste afstand tussen middelpunt biotoop en molen

to_ll = Transformer.from_crs(28992, 4326, always_xy=True).transform


def laag(nr, tries=4):
    """Alle objecten van een laag, in RD. De dienst geeft tot 40.000 objecten per keer; controleer toch op afkappen."""
    q = urllib.parse.urlencode({"where": "1=1", "outFields": "*", "returnGeometry": "true", "outSR": 28992, "f": "json"})
    last = None
    for t in range(tries):
        try:
            with urllib.request.urlopen(f"{BASE}/{nr}/query?{q}", timeout=120) as r:
                d = json.load(r)
            if "error" in d:
                raise RuntimeError(d["error"])
            if d.get("exceededTransferLimit"):
                raise SystemExit(f"laag {nr}: de dienst kapt het resultaat af; paginering toevoegen")
            return d["features"]
        except SystemExit:
            raise
        except Exception as e:  # noqa: BLE001
            last = e
            print("  poging", t + 1, e, file=sys.stderr)
            time.sleep(3 * (t + 1))
    raise SystemExit(f"laag {nr} ophalen mislukt: {last}")


def nummer(v):
    """RIJKSMONNO is leeg of 0 bij molens zonder rijksmonumentnummer."""
    try:
        n = int(v)
    except (TypeError, ValueError):
        return ""
    return str(n) if n > 0 else ""


def schoon(v):
    return (v or "").strip()


molens = [m for m in json.loads((ROOT / "data" / "rce_raw.json").read_text(encoding="utf-8"))["molens"]
          if m.get("categorie", "Molen") == "Molen"]
punt = {m["rijksmonumentnummer"]: wkt.loads(m["rd"]).centroid for m in molens}

# aanvullende kenmerken uit de puntenlaag (type, functie, bouwjaar), op het molennummer van de provincie
punten = {schoon(f["attributes"].get("NUMMER")): f["attributes"] for f in laag(0)}

biotopen = []
for f in laag(4):
    a = f["attributes"]
    g = Polygon(f["geometry"]["rings"][0])
    c = g.centroid
    lon, lat = to_ll(c.x, c.y)
    p = punten.get(schoon(a.get("NUMMER")), {})
    biotopen.append({
        "naam": schoon(a.get("NAAM")), "pzh_nummer": schoon(a.get("NUMMER")), "pzh_rijksmonumentnummer": nummer(a.get("RIJKSMONNO")),
        "waarde": schoon(a.get("WAARDE")), "indeling": schoon(a.get("LEGENDA")),
        "straal_m": round(math.sqrt(g.area / math.pi)), "x": round(c.x, 1), "y": round(c.y, 1), "lat": round(lat, 6), "lon": round(lon, 6),
        "type": schoon(p.get("TYPE")), "functie": schoon(p.get("FUNCTIE")), "bouwjaar": schoon(p.get("BOUWJAAR")),
        "rapporten": [RAPPORT + schoon(a[k]) for k in ("URL2", "URL3") if schoon(a.get(k))],
    })

# Eerst op ligging: de biotoop hoort bij de molen waar hij omheen ligt, ook als de provincie een ander nummer noemt.
gekoppeld, rest = {}, []
for b in biotopen:
    d, nr = min((p.distance(Point(b["x"], b["y"])), nr) for nr, p in punt.items())
    if d <= MAX_M:
        zelfde = b["pzh_rijksmonumentnummer"] == nr
        gekoppeld.setdefault(nr, []).append({**b, "koppeling": "rijksmonumentnummer en ligging" if zelfde else "ligging", "afstand_m": round(d)})
    else:
        rest.append((b, nr, d))

# Daarna op nummer, voor molens die nog geen biotoop hebben; de afstand blijft erbij staan.
niet = []
for b, dichtst, d0 in rest:
    nr = b["pzh_rijksmonumentnummer"]
    if nr in punt and nr not in gekoppeld:
        d = punt[nr].distance(Point(b["x"], b["y"]))
        gekoppeld.setdefault(nr, []).append({**b, "koppeling": "rijksmonumentnummer", "afstand_m": round(d)})
    else:
        niet.append({**b, "dichtstbijzijnde_molen": dichtst, "afstand_m": round(d0)})

OUT.write_text(json.dumps({
    "opgehaald": date.today().isoformat(),
    "bron": "Provincie Zuid-Holland, Atlas Cultuurhistorie (CHS), kaartdienst Cultuurhistorie_Nederzettingen, laag Molenbiotopen waarden",
    "bron_url": BASE + "/4",
    "molens": dict(sorted(gekoppeld.items(), key=lambda kv: int(kv[0]))),
    "niet_gekoppeld": niet,
}, ensure_ascii=False, indent=1), encoding="utf-8")

from collections import Counter  # noqa: E402

tel = Counter(b["koppeling"] for v in gekoppeld.values() for b in v)
print(f"biotopen provincie: {len(biotopen)} | molens met biotoop: {len(gekoppeld)} van {len(molens)} | {dict(tel)} | niet gekoppeld: {len(niet)}")
for nr, v in gekoppeld.items():
    if len(v) > 1:
        print(f"  meer dan een biotoop bij rijksmonument {nr}: " + ", ".join(b["naam"] for b in v))
    for b in v:
        if b["koppeling"] == "ligging":
            print(f'  ligging: {b["naam"]} (provincie: {b["pzh_rijksmonumentnummer"] or "geen nummer"}) -> rijksmonument {nr}, {b["afstand_m"]} m')
        elif b["koppeling"] == "rijksmonumentnummer":
            print(f'  alleen nummer: {b["naam"]} ({nr}), middelpunt biotoop {b["afstand_m"]} m van de molen')
for b in niet:
    print(f'  niet gekoppeld: {b["naam"]} (provincie: {b["pzh_rijksmonumentnummer"] or "geen nummer"}), '
          f'dichtstbij rijksmonument {b["dichtstbijzijnde_molen"]} op {b["afstand_m"]} m')
