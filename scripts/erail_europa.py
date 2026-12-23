#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Base eRAIL completa (los 30+ países) → JSON, lugar y coordenadas para el visor.

Uso (por pasos, todos reanudables):
    python scripts/erail_europa.py extraer        # Excel → data/erail/<CC>-*.json + europa-investigaciones.json
    python scripts/erail_europa.py lugares        # texto de ubicación → lugar estructurado (IA, por lotes)
    python scripts/erail_europa.py estaciones      # gacetilla de estaciones por país (Overpass/OSM) → _estaciones/
    python scripts/erail_europa.py geocodificar    # lugar → lat/lng (gacetilla OSM; resto Photon/Nominatim; España = DB auditada)
    python scripts/erail_europa.py traducir        # títulos, descripción, causas y recomendaciones al español (IA)
    python scripts/erail_europa.py md-es           # ficha Markdown en español por investigación → md-es/erail/
    python scripts/erail_europa.py publicar       # → data/db/erail.json + data/db/erail-detalle.json

Fuente: https://www.era.europa.eu/era-folder/accident-investigation (Excel «erail database»).
El Excel no trae coordenadas: cada punto lleva su `metodo_geo`. España reutiliza las
coordenadas auditadas de data/db (via_pk, estacion_ign...); el resto se geocodifica
por el nombre del lugar. Lo que no se resuelve queda sin coordenadas: no se inventa.
"""
import collections
import json
import os
import re
import subprocess
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time as dtime
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
XLSX = RAIZ / "data" / "erail.xlsx"
DIR = RAIZ / "data" / "erail"
DB = RAIZ / "data" / "db"
MODELO = os.environ.get("ERAIL_MODELO", "deepseek-v4-flash")
BASE = os.environ.get("OPENAI_BASE_URL", "https://api.nan.builders/v1").rstrip("/")
UA = "era-visor/1.0 (visor de datos abiertos ERA; github.com/Ntizar/era-visor)"
URL_ERA = "https://www.era.europa.eu/era-folder/{}-investigations"

# Nombre en el Excel → ISO2 (el código de país del visor)
PAIS_ISO = {
    "Austria": "AT", "Belgium": "BE", "Bulgaria": "BG", "Switzerland": "CH",
    "Czech Republic": "CZ", "Germany": "DE", "Denmark": "DK", "Estonia": "EE",
    "Greece": "EL", "Spain": "ES", "Finland": "FI", "France": "FR", "Croatia": "HR",
    "Hungary": "HU", "Ireland": "IE", "Italy": "IT", "Lithuania": "LT",
    "Luxembourg": "LU", "Latvia": "LV", "The Netherlands": "NL", "Netherlands": "NL",
    "Norway": "NO", "Poland": "PL", "Portugal": "PT", "Romania": "RO", "Serbia": "RS",
    "Sweden": "SE", "Slovenia": "SI", "Slovak Republic": "SK", "Slovakia": "SK",
    "United Kingdom": "GB", "Channel Tunnel*": "XT",
}
NOMBRE_PAIS = {
    "AT": "Austria", "BE": "Bélgica", "BG": "Bulgaria", "CH": "Suiza", "CZ": "Chequia",
    "DE": "Alemania", "DK": "Dinamarca", "EE": "Estonia", "EL": "Grecia", "ES": "España",
    "FI": "Finlandia", "FR": "Francia", "GB": "Reino Unido", "HR": "Croacia",
    "HU": "Hungría", "IE": "Irlanda", "IT": "Italia", "LT": "Lituania", "LU": "Luxemburgo",
    "LV": "Letonia", "NL": "Países Bajos", "NO": "Noruega", "PL": "Polonia",
    "PT": "Portugal", "RO": "Rumanía", "RS": "Serbia", "SE": "Suecia", "SI": "Eslovenia",
    "SK": "Eslovaquia", "XT": "Túnel del Canal",
}

# Tipo de suceso eRAIL → clave del visor (frontend TIPO_A_CATEGORIA)
TIPO_VISOR = {
    "train derailment": "descarrilamiento",
    "level crossing accident": "paso_a_nivel", "level crossing event": "paso_a_nivel",
    "level crossing near miss": "paso_a_nivel",
    "trains collision": "colision", "trains collision with an obstacle": "colision_obstaculo",
    "trains collision near miss": "conato_colision",
    "accident to persons caused by rs in motion": "arrollamiento_persona",
    "fire in rs": "incendio",
    "spad": "rebase_senal",
    "unauthorised train movement other than spad": "retroceso",
    "runaway": "descarrilamiento_escape", "broken rails": "fallos_material",
    "wrong-side signalling failure": "fallos_senal",
}


def ser(v):
    if isinstance(v, (datetime, date)):
        return v.isoformat()[:10]
    if isinstance(v, dtime):  # hora suelta de Excel
        return v.strftime("%H:%M")
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return v


def cargar_api():
    """Clave y base del modelo: variables de entorno o el .env de Hermes."""
    key = os.environ.get("OPENAI_API_KEY", "").strip().strip('"')
    base = os.environ.get("OPENAI_BASE_URL", BASE).strip().strip('"').rstrip("/")
    if not key:
        for p in (Path.home() / ".hermes" / ".env",
                  Path(os.path.expandvars(r"%LOCALAPPDATA%\hermes\.env"))):
            if p.exists():
                for linea in p.read_text(encoding="utf-8", errors="replace").splitlines():
                    m = re.match(r'\s*(?:export\s+)?OPENAI_API_KEY\s*=\s*"?([^"\s]+)', linea)
                    if m:
                        key = m.group(1)
                    m = re.match(r'\s*(?:export\s+)?OPENAI_BASE_URL\s*=\s*"?([^"\s]+)', linea)
                    if m and not os.environ.get("OPENAI_BASE_URL"):
                        base = m.group(1).rstrip("/")
    if not key:
        sys.exit("Falta OPENAI_API_KEY (entorno o ~/.hermes/.env)")
    return base, key


# ---------------------------------------------------------------- 1. extraer
def extraer():
    import openpyxl
    wb = openpyxl.load_workbook(XLSX, read_only=True, data_only=True)
    DIR.mkdir(parents=True, exist_ok=True)

    ws = wb["Investigations"]
    it = ws.iter_rows(values_only=True)
    cab = [h for h in next(it) if h]
    crudas = [{h: ser(v) for v, h in zip(r, cab) if h} for r in it]
    crudas = [r for r in crudas if r.get("ERAIL Occurrence") and r.get("Country")]

    ws2 = wb["Safety recommendations"]
    it2 = ws2.iter_rows(values_only=True)
    cab2 = [h for h in next(it2) if h]
    recs = [{h: ser(v) for v, h in zip(r, cab2) if h} for r in it2 if any(v is not None for v in r)]
    wb.close()

    # JSON por país, como el ES que ya existía (mismas claves del Excel)
    por_pais, recs_pais = {}, {}
    ids_pais = {}
    for r in crudas:
        cc = PAIS_ISO.get(r["Country"])
        if not cc:  # el código va delante del identificador («DE-3981»)
            cc = r["ERAIL Occurrence"].split("-")[0]
        r["_pais"] = cc
        por_pais.setdefault(cc, []).append(r)
        ids_pais.setdefault(cc, set()).add(r["ERAIL Occurrence"])
    for rec in recs:
        occ = rec.get("Occurrence") or ""
        cc = occ.split("-")[0]
        if cc in ids_pais and occ in ids_pais[cc]:
            recs_pais.setdefault(cc, []).append(rec)
    for cc, filas in sorted(por_pais.items()):
        # compactos: van publicados en Pages y el detalle lo da europa-investigaciones.json
        (DIR / f"{cc}-investigations.json").write_text(
            json.dumps(filas, ensure_ascii=False), encoding="utf-8")
        (DIR / f"{cc}-recommendations.json").write_text(
            json.dumps(recs_pais.get(cc, []), ensure_ascii=False), encoding="utf-8")
        print(f"[{cc}] {len(filas):4d} investigaciones · {len(recs_pais.get(cc, [])):4d} recomendaciones")

    # Índice normalizado del visor (claves en castellano, como data/db/index.json)
    regs = [normalizar(r, recs_pais.get(r["_pais"], [])) for r in crudas]
    (DIR / "europa-investigaciones.json").write_text(
        json.dumps(regs, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Total: {len(regs)} investigaciones · {len(recs)} recomendaciones · {len(por_pais)} países")


def num(v):
    return v if isinstance(v, (int, float)) else None


def texto(v):
    """Cadena limpia de un Excel (quita el retorno de carro codificado _x000D_)."""
    return v.replace("_x000D_", "").strip() if isinstance(v, str) else v


def hora_de(v):
    """Excel guarda la hora como fecha 1900-01-01 + hora; solo la hora si no es medianoche."""
    if not v:
        return None
    if isinstance(v, str):
        return v[11:16] if v.startswith("1900-01-01") and v[11:16] != "00:00" else (None if v.startswith("1900-01-01") else v)
    if isinstance(v, dtime):
        return None if (v.hour, v.minute) == (0, 0) else v.strftime("%H:%M")
    return v


def normalizar(r, recs_pais):
    occ = r["ERAIL Occurrence"]
    cc = r["_pais"]
    tipo = (r.get("Occurrence type") or "Other").strip().lower()
    informe = (r.get("Report Type") or "").strip().lower()
    tipo_informe = ("final" if informe.startswith("final") else
                   "interino" if informe.startswith("interim") else "notificacion")
    fecha = r.get("Date of occurrence")
    recs = [x for x in recs_pais if x.get("Occurrence") == occ]
    for k in ("titulo", "ubicacion_nombre", "descripcion", "danos", "causa_directa", "causas_sistemicas"):
        r[k] = texto(r.get(k))
    return {
        "id": occ, "pais": cc, "pais_nombre": NOMBRE_PAIS.get(cc, r["Country"]),
        "clave": occ,
        "fecha": fecha, "anio": int(str(fecha)[:4]) if fecha else None,
        "hora": hora_de(r.get("Time of occurrence")),
        "titulo": r.get("Title"),
        "tipo": TIPO_VISOR.get(tipo, "otro"),
        "tipo_erail": r.get("Occurrence type"),
        "tipo_categoria": None,  # lo pone el visor (categoriaDe)
        "tipo_informe": tipo_informe,
        "estado_investigacion": r.get("Investigation Status"),
        "fallecidos": num(r.get("Total fatalities")) or 0,
        "heridos_graves": num(r.get("Total serious injuries")) or 0,
        "heridos_leves": None,
        "costes_eur": num(r.get("Estimated total material costs")),
        "ubicacion_nombre": r.get("Location name"),
        "estacion": None, "provincia": None, "linea": None, "pk": None,
        "tipo_linea": r.get("Line type"), "tipo_ubicacion": r.get("Location type"),
        "tipo_movimiento": r.get("Movement type"),
        "entidades": [x for x in (r.get("RU involved"), r.get("IM involved")) if x],
        "organo_investigador": r.get("Reporting Body"),
        "descripcion": r.get("Occurrence description"),
        "danos": r.get("Damage Description"),
        "causa_directa": r.get("Direct cause description (including causal and contributing factors, excluding those of systemic nature)"),
        "causas_sistemicas": r.get("Underlying and root causes description (i.e. systemic factors, if any)"),
        "n_recomendaciones": len(recs),
        "recomendaciones": [{
            "id": x.get("NEW Recommendation ID") or x.get("ERAIL Recommendation ID"),
            "titulo": x.get("Recommendation title"), "fecha": x.get("Issue date"),
            "texto": x.get("Recommendations text"), "idioma": x.get("Language"),
        } for x in recs],
        "url_pdf": (r.get("Investigation report") or "").strip() or None,
        "url_fuente": None if cc == "XT" else URL_ERA.format("serbia" if cc == "RS" else cc.lower()),
        "lat": None, "lng": None, "metodo_geo": "sin_geo", "geo_veredicto": "sin_coords",
        "geo_nota": None, "lugar_tipo": None,
        "fuente": "eRAIL",
    }


# ---------------------------------------------------------------- 2. lugares
def pedir_llm(base, key, mensajes, max_tokens=4000):
    cuerpo = json.dumps({"model": MODELO, "messages": mensajes, "temperature": 0,
                         "max_tokens": max_tokens, "enable_thinking": False}).encode()
    for i in range(4):
        p = subprocess.run(["curl", "-s", "-m", "180", base + "/chat/completions",
                            "-H", "Authorization: Bearer " + key,
                            "-H", "Content-Type: application/json",
                            "-H", "User-Agent: era-visor/erail", "--data-binary", "@-"],
                           input=cuerpo, capture_output=True)
        try:
            r = json.loads(p.stdout)
        except Exception:
            time.sleep(5 * (i + 1))
            continue
        if "choices" in r and r["choices"][0]["message"].get("content"):
            return r["choices"][0]["message"]["content"]
        time.sleep(6 * (i + 1))
    raise RuntimeError("LLM sin respuesta")


PROMPT = """Eres un extractor de ubicaciones ferroviarias. Recibes una lista de textos de
ubicación de accidentes ferroviarios (columna «Location name» de la base eRAIL) de un país.
Por cada uno devuelve el lugar que se debe buscar en un mapa para situar el accidente.

Reglas estrictas:
- Copia los nombres TAL CUAL están escritos en el texto (idioma original, sin traducir ni corregir).
- Si nombra una estación, apeadero, apartadero, terminal o posto (station, Bahnhof, gare, nádraží,
  állomás, dworzec, stazione, estación...), da ese nombre completo sin la palabra «station».
- Si solo nombra un pueblo, ciudad o barrio, da ese nombre.
- Si nombra una línea entre dos puntos sin un punto concreto, pon tipo "linea" y da los dos
  extremos en "extremos". Si nombra un punto kilométrico junto a una línea, usa el extremo o el
  pueblo más cercano que aparezca en el texto y pon "pk" con el valor tal cual.
- No inventes nada: si el texto no permite saber el lugar, tipo "otro" y lugar null.

Devuelve SOLO un array JSON, un objeto por entrada, en el mismo orden:
[{"i": <numero>, "tipo": "estacion"|"poblacion"|"linea"|"pk"|"otro", "lugar": <string|null>,
  "region": <string|null>, "extremos": [<string|null>, <string|null>], "pk": <string|null>}]
"region" solo si el texto la nombra (comarca, condado, distrito, región)."""


def sin_acentos(s):
    return "".join(c for c in s.lower() if c.isalnum())


def lugares(lote=30, hilos=3):
    base, key = cargar_api()
    regs = json.loads((DIR / "europa-investigaciones.json").read_text(encoding="utf-8"))
    salida = DIR / "_lugares.json"
    hecho = json.loads(salida.read_text(encoding="utf-8")) if salida.exists() else {}
    pend = [r for r in regs if r["id"] not in hecho]
    print(f"pendientes {len(pend)} / {len(regs)}")

    def lote_txt(l):
        return "\n".join(f'{k}: {r["ubicacion_nombre"]}' for k, r in enumerate(l))

    def tratar(l):
        txt = pedir_llm(base, key, [{"role": "user", "content": PROMPT + "\n\n" + lote_txt(l)}])
        m = re.search(r"\[.*\]", txt, re.S)
        out = {}
        for o in json.loads(m.group(0)) if m else []:
            k = o.get("i")
            if not isinstance(k, int) or k >= len(l):
                continue
            r = l[k]
            fuente = sin_acentos(r["ubicacion_nombre"] or "")
            lug = o.get("lugar")
            if lug and sin_acentos(lug)[:12] not in fuente:
                lug = None  # no aparece en el texto: no se acepta
            ext = [e if (e and sin_acentos(e)[:12] in fuente) else None for e in (o.get("extremos") or [None, None])[:2]]
            if not lug and not any(ext):
                o["tipo"] = "otro"
            out[r["id"]] = {"tipo": o.get("tipo", "otro"), "lugar": lug,
                            "region": o.get("region"), "extremos": ext, "pk": o.get("pk")}
        return out

    lotes = [pend[i:i + lote] for i in range(0, len(pend), lote)]
    with ThreadPoolExecutor(hilos) as ex:
        for n, res in enumerate(ex.map(tratar, lotes), 1):
            hecho.update(res)
            if n % 5 == 0 or n == len(lotes):
                salida.write_text(json.dumps(hecho, ensure_ascii=False), encoding="utf-8")
                print(f"  {n}/{len(lotes)} lotes", flush=True)
    salida.write_text(json.dumps(hecho, ensure_ascii=False), encoding="utf-8")
    import collections
    print(collections.Counter(v["tipo"] for v in hecho.values()))


# ---------------------------------------------------------------- 3. geocodificar
# Caja envolvente por país para la consulta Overpass (más rápida que por área)
BBOX = {
    "AT": (9.5, 46.4, 17.2, 49.0), "BE": (2.5, 49.5, 6.4, 51.5), "BG": (22.4, 41.2, 28.6, 44.2),
    "CH": (5.9, 45.8, 10.5, 47.8), "CZ": (12.1, 48.5, 18.9, 51.1), "DE": (5.9, 47.3, 15.0, 55.1),
    "DK": (8.1, 54.5, 12.7, 57.8), "EE": (21.8, 57.5, 28.2, 59.7), "EL": (19.4, 34.8, 28.3, 41.8),
    "ES": (-9.6, 35.9, 3.4, 43.8), "FI": (20.6, 59.8, 31.6, 70.1), "FR": (-5.1, 42.3, 8.2, 51.1),
    "GB": (-8.6, 49.9, 1.8, 60.9), "HR": (13.5, 42.4, 19.4, 46.6), "HU": (16.1, 45.7, 22.9, 48.6),
    "IE": (-10.5, 51.4, -6.0, 55.4), "IT": (6.6, 36.6, 18.5, 47.1), "LT": (21.0, 53.9, 26.8, 56.5),
    "LU": (5.7, 49.4, 6.5, 50.2), "LV": (21.0, 55.7, 28.2, 58.1), "NL": (3.3, 50.7, 7.3, 53.6),
    "NO": (4.6, 57.9, 31.1, 71.2), "PL": (14.1, 49.0, 24.2, 54.9), "PT": (-9.6, 36.9, -6.2, 42.2),
    "RO": (20.3, 43.6, 29.7, 48.3), "RS": (18.8, 42.2, 22.7, 46.2), "SE": (11.1, 55.3, 24.2, 69.1), "SI": (13.4, 45.4, 16.6, 46.9),
    "SK": (16.8, 47.7, 22.6, 49.6), "XT": (1.0, 50.9, 1.8, 51.3),
}
OVERPASS = ["https://overpass.openstreetmap.fr/api/interpreter", "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
            "https://lz4.overpass-api.de/api/interpreter", "https://overpass-api.de/api/interpreter"]
RESIDUOS = re.compile(r"\b(station|halt|stop|railway|yard|bahnhof|bf|gare|stazione|estacion|estació|nadrazi|ndrazi|"
                      r"nádrazí|hl\.?n\.?|allomas|állomás|allomas|dworzec|pkp|vokza|vokzal|ŽST|zst|station)\b", re.I)


def norm(s):
    s = "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c)).lower()
    s = RESIDUOS.sub(" ", s)
    return re.sub(r"[^a-z0-9 ]+", " ", s).split()


def nombre_estacion(tags):
    for k in ("name", "name:en", "official_name", "alt_name"):
        if tags.get(k):
            return tags[k]
    return None


def estaciones(pais=None):
    """Gacetilla de estaciones/apeaderos por país (Overpass, OpenStreetMap) → data/erail/_estaciones/<CC>.json"""
    (DIR / "_estaciones").mkdir(exist_ok=True)
    regs = json.loads((DIR / "europa-investigaciones.json").read_text(encoding="utf-8"))
    paises = [pais] if pais else sorted({r["pais"] for r in regs if r["pais"] in BBOX and r["pais"] != "ES"})
    for cc in paises:
        salida = DIR / "_estaciones" / f"{cc}.json"
        if salida.exists():
            continue
        w, s, e, n = BBOX[cc]
        # solo estaciones, apeaderos y paradas (nodos y áreas): yards/desvíados disparan el tamaño
        # de la consulta y los servidores públicos de Overpass responden 504
        base = ('[out:json][timeout:120];(node["railway"~"^(station|halt|stop|tram_stop)$"]({s},{w},{n},{e});'
                'way["railway"~"^(station|halt|stop|tram_stop)$"]({s},{w},{n},{e}););out center tags;')
        # país en celdas de ≤ 5°: consultas pequeñas que no agotan el tiempo del servidor
        celdas = []
        lat0 = s
        while lat0 < n - 1e-9:
            lat1 = min(lat0 + 5, n)
            lon0 = w
            while lon0 < e - 1e-9:
                lon1 = min(lon0 + 5, e)
                celdas.append((lon0, lat0, lon1, lat1))
                lon0 = lon1
            lat0 = lat1
        datos = {"elements": []}
        vistos = set()
        fallidas = 0
        for (cw, cs, ce, cn) in celdas:
            q = base.format(s=cs, w=cw, n=cn, e=ce)
            ok = False
            for intento in range(4):
                host = OVERPASS[intento % len(OVERPASS)]
                try:
                    req = urllib.request.Request(host, data=urllib.parse.urlencode({"data": q}).encode(),
                                                 headers={"User-Agent": UA})
                    with urllib.request.urlopen(req, timeout=200) as resp:
                        partes = json.load(resp)
                    ok = True
                    break
                except Exception as ex:
                    print(f"  [{cc}] celda {cs:.0f},{cw:.0f} intento {intento + 1} fallido en {host}: {str(ex)[:60]}", flush=True)
                    time.sleep(15 * (intento + 1))
            if not ok:
                fallidas += 1
                continue
            for el in partes.get("elements", []):
                if (el.get("type"), el.get("id")) not in vistos:
                    vistos.add((el.get("type"), el.get("id")))
                    datos["elements"].append(el)
            time.sleep(2)
        if fallidas and fallidas == len(celdas):
            print(f"  [{cc}] SIN DATOS ({len(celdas)} celdas fallidas)", flush=True)
            continue
        lista = []
        for el in datos.get("elements", []):
            tags = el.get("tags") or {}
            nombre = nombre_estacion(tags)
            if not nombre:
                continue
            lat = el.get("lat") or (el.get("center") or {}).get("lat")
            lon = el.get("lon") or (el.get("center") or {}).get("lon")
            if lat is None:
                continue
            lista.append({"nombre": nombre, "lat": lat, "lng": lon, "tipo": tags.get("railway")})
        salida.write_text(json.dumps(lista, ensure_ascii=False), encoding="utf-8")
        print(f"  [{cc}] {len(lista)} estaciones/apeaderos", flush=True)
        time.sleep(3)


_TR_CIR = str.maketrans({"а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ж": "zh", "з": "z", "и": "i", "й": "y",
                         "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
                         "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sht", "ъ": "a", "ь": "", "ю": "yu",
                         "я": "ya", "э": "e", "ы": "y"})


def translit_cirilico(s):
    """Búlgaro/ruso cirílico → latín (sistema oficial búlgaro), en minúsculas."""
    return (s or "").lower().translate(_TR_CIR)


class Gacetilla:
    """Estaciones de un país indexadas por nombre normalizado (tokens ordenados)."""

    def __init__(self, cc):
        self.por_clave = {}
        self.por_tokens = []
        p = DIR / "_estaciones" / f"{cc}.json"
        if p.exists():
            for e in json.loads(p.read_text(encoding="utf-8")):
                toks = norm(e["nombre"])
                if not toks and re.search(r"[\u0400-\u04ff]", e["nombre"]):
                    toks = norm(translit_cirilico(e["nombre"]))  # gacetillas búlgaras: cirílico → latín
                    e["_latin"] = " ".join(toks).title()
                if not toks:
                    continue
                self.por_clave.setdefault(" ".join(toks), []).append(e)
                self.por_tokens.append((set(toks), e))

    def elegir_entre(self, c, texto=None):
        """Varias candidatas: se queda con la estación principal si la hay y es una sola."""
        principales = [e for e in c if e.get("tipo") == "station"]
        if len(principales) == 1:
            return principales[0]
        c2 = principales or c
        marca = re.compile(r"hl\.?\s?n|hlavn[ií]|hauptbahnhof|\bhbf\b|\bhf\b|centraal|centrale|central|main station|termini|g[lł][oó]wn|f[oő]p[áa]lyaudvar|d[oó]mo|žst|anatoliki", re.I)
        if texto and marca.search(texto):
            con = [e for e in c2 if marca.search(e["nombre"])]
            if len(con) == 1:
                return con[0]
            if not con and not principales:
                return None  # el texto nombra una estación principal y la gacetilla no la tiene
        return None

    def buscar(self, nombre, texto=None):
        toks = norm(nombre)
        if not toks:
            return None
        clave = " ".join(toks)
        if clave in self.por_clave:
            c = self.por_clave[clave]
            # con varias homónimas no se elige por lotería
            if len({(round(x["lat"], 2), round(x["lng"], 2)) for x in c}) == 1:
                if all(e.get("tipo") == "tram_stop" for e in c) and not re.search(r"tram|metro|tranv", texto or "", re.I):
                    pass  # parada de tranvía homónima en otra ciudad: se busca por tokens la estación de verdad
                else:
                    return c[0]
            else:
                return self.elegir_entre(c, texto)
        c = [e for t, e in self.por_tokens if set(toks) <= t]
        if len(c) == 1:
            return c[0]
        if len(c) > 1:
            # una parada de tranvía no es una «estación»: si el texto habla de estación y solo hay
            # tranvías/apeaderos con ese nombre en otra ciudad, no se elige (mejor sin coordenadas)
            if all(e.get("tipo") == "tram_stop" for e in c) and not re.search(r"tram|metro|tranv", texto or "", re.I):
                return None
            return self.elegir_entre(c, texto)
        return None


def http_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.load(r)


def buscar_photon(q, cc):
    u = "https://photon.komoot.io/api/?" + urllib.parse.urlencode({"q": q, "limit": 5, "countrycode": cc.lower()})
    return [(f["properties"].get("name"), f["properties"].get("city"), f["properties"].get("osm_value"),
             f["properties"].get("type"), f["geometry"]["coordinates"]) for f in http_json(u).get("features", [])]


def buscar_nominatim(q, cc):
    u = "https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode(
        {"q": q, "format": "jsonv2", "limit": 5, "countrycodes": cc.lower()})
    return [(f.get("name"), None, f.get("type"), f.get("category"), [float(f["lon"]), float(f["lat"])])
            for f in http_json(u)]


POI_VIA = {"station", "halt", "railway_station", "train_station", "stop", "junction", "yard",
           "railway", "platform", "station_entrance", "tram_stop", "subway_entrance", "bus_station"}


def elegir(cands, tipo):
    """Devuelve (coordenadas, metodo, nombre) eligiendo por afinidad al tipo de lugar."""
    if not cands:
        return None
    via = [c for c in cands if c[2] in POI_VIA - {"bus_station"}]
    nuc = [c for c in cands if c[3] in ("city", "town", "village", "hamlet", "suburb", "municipality", "county") or c[2] in ("city", "town", "village", "suburb")]
    if tipo == "estacion" and via:
        c = via[0]
        m = "estacion_osm"
    elif nuc:
        c = nuc[0]
        m = "poblacion_osm"
    else:
        return None
    return [c[4][1], c[4][0]], m, c[0] or c[1]


def texto_fallback(texto):
    """Último recurso: el texto de ubicación recortado por delante de la primera preposición o coma."""
    txt = re.split(r"\s+(?:on|at|near|between)\b|\(|\.|;|,", texto or "", maxsplit=1)[0].strip()
    txt = re.sub(r"^(?:the\s+)?(?:railway\s+)?(?:station|halt)\s*(?::|of)?\s*", "", txt, flags=re.I)
    return txt if len(txt) > 2 else None


def resolver(lug, cc, cache, gaz):
    """Un lugar → punto. Primero la gacetilla de estaciones del país (punto sobre la vía);
    si no, geocodificador por nombre (Photon/Nominatim). Cachea por (texto, país)."""

    def busca(q, tipo):
        if not q:
            return None
        k = f"{cc}|{q}"
        if k not in cache:
            try:
                cache[k] = elegir(buscar_photon(q, cc), tipo)
            except Exception:
                time.sleep(1.5)
                try:
                    cache[k] = elegir(buscar_nominatim(q, cc), tipo)
                except Exception:
                    cache[k] = None
        return cache[k]

    def en_gacetilla(q):
        if not q or gaz is None:
            return None
        e = gaz.buscar(q, lug.get("_texto"))
        return ([e["lat"], e["lng"]], "estacion_osm", e["nombre"]) if e else None

    tipo = lug.get("tipo")
    if tipo in ("estacion", "poblacion", "pk") and lug.get("lugar"):
        r = en_gacetilla(lug["lugar"]) or busca(lug["lugar"], "poblacion")
        if r:
            return r
    if tipo in ("linea", "pk") and any(lug.get("extremos") or []):
        ext = (lug.get("extremos") or [None, None]) + [None, None]
        ext = ext[:2]
        a = en_gacetilla(ext[0]) or busca(ext[0], "poblacion")
        b = en_gacetilla(ext[1]) or busca(ext[1], "poblacion")
        if a and b:
            na = a[2] or ext[0] or ""
            nb = b[2] or ext[1] or ""
            return [(a[0][0] + b[0][0]) / 2, (a[0][1] + b[0][1]) / 2], "linea_entre", f"entre {na} y {nb}"
    # último recurso: el texto recortado por delante de la primera preposición o coma
    txt = texto_fallback(lug["_texto"])
    if txt:
        r = en_gacetilla(txt) or busca(txt, "poblacion")
        if r:
            return r[0], r[1] + ("_texto" if r[1] != "linea_entre" else ""), r[2]
    return None


def es_auditados(regs):
    """Investigaciones eRAIL de España → su ficha en la base auditada (data/db/detalle).
    Por erail_id; si la ficha no lo tiene, por fecha cuando es única en ambas partes."""
    es, sin_id = {}, {}
    for d in (DB / "detalle").glob("*.json"):
        try:
            j = json.loads(d.read_text(encoding="utf-8"))
        except Exception:
            continue
        if j.get("erail_id"):
            es[j["erail_id"]] = j
        elif j.get("fecha") and j.get("pais") == "ES":
            sin_id.setdefault(j["fecha"], []).append(j)
    usados = set()
    for r in regs:
        if r["pais"] != "ES" or r["id"] in es:
            continue
        cands = [j for j in sin_id.get(r["fecha"], []) if j["id"] not in usados]
        mismo_dia = [x for x in regs if x["pais"] == "ES" and x["fecha"] == r["fecha"] and x["id"] not in es]
        if len(cands) == 1 and len(mismo_dia) == 1:
            es[r["id"]] = cands[0]
            usados.add(cands[0]["id"])
    return es


def geocodificar(limite=0):
    regs = json.loads((DIR / "europa-investigaciones.json").read_text(encoding="utf-8"))
    lug = json.loads((DIR / "_lugares.json").read_text(encoding="utf-8")) if (DIR / "_lugares.json").exists() else {}
    geo_p = DIR / "_geo.json"
    geo = json.loads(geo_p.read_text(encoding="utf-8")) if geo_p.exists() else {}
    es = es_auditados(regs)
    # se reintenta lo no resuelto de los países que ya tienen gacetilla de estaciones
    pend = [r for r in regs if r["id"] not in es and (
        r["id"] not in geo or (geo[r["id"]].get("sin_geo") and (DIR / "_estaciones" / f"{r['pais']}.json").exists()))]
    if limite:
        pend = pend[:limite]
    gaz = {cc: Gacetilla(cc) for cc in {r["pais"] for r in pend}}
    print(f"pendientes {len(pend)} · España auditado {len(es)}", flush=True)
    t0 = time.time()
    # precalienta el geocodificador con todos los nombres que harán falta (en paralelo);
    # luego el bucle resuelve en local contra la gacetilla y la caché
    cache = geo.setdefault("_cache", {})
    consultas = set()
    for r in pend:
        l = lug.get(r["id"]) or {}
        for q in [l.get("lugar"), *(l.get("extremos") or []), texto_fallback(r.get("ubicacion_nombre") or "")]:
            if q:
                consultas.add((r["pais"], q))
    faltan = [q for q in consultas if f"{q[0]}|{q[1]}" not in cache and not (gaz.get(q[0]) and gaz[q[0]].buscar(q[1]))]

    def trae(q):
        cc, nombre = q
        try:
            cache[f"{cc}|{nombre}"] = elegir(buscar_photon(nombre, cc), "poblacion")
        except Exception:
            time.sleep(1.5)
            try:
                cache[f"{cc}|{nombre}"] = elegir(buscar_nominatim(nombre, cc), "poblacion")
            except Exception:
                cache[f"{cc}|{nombre}"] = None
        time.sleep(0.3)

    if faltan:
        print(f"geocodificador: {len(faltan)} nombres por consultar", flush=True)
        with ThreadPoolExecutor(8) as ex:
            for k, _ in enumerate(ex.map(trae, faltan), 1):
                if k % 50 == 0 or k == len(faltan):
                    geo_p.write_text(json.dumps(geo, ensure_ascii=False), encoding="utf-8")
                    print(f"  {k}/{len(faltan)} nombres · {time.time() - t0:.0f}s", flush=True)
    t0 = time.time()
    for n, r in enumerate(pend, 1):
        l = dict(lug.get(r["id"]) or {"tipo": "otro"})
        l["_texto"] = r["ubicacion_nombre"] or ""
        res = resolver(l, r["pais"], geo.setdefault("_cache", {}), gaz.get(r["pais"]))
        if res:
            r["lat"], r["lng"] = res[0]
            r["metodo_geo"] = res[1]
            r["geo_nota"] = res[2]
            r["estacion"] = res[2] if res[1].startswith("estacion") else None
            r["provincia"] = l.get("region")
            geo[r["id"]] = {k: r[k] for k in ("lat", "lng", "metodo_geo", "geo_nota", "estacion", "provincia")}
        else:
            geo[r["id"]] = {"sin_geo": True, "lugar_tipo": l.get("tipo"), "lugar": l.get("lugar")}
        # solo se espera si ha habido consulta externa (geocodificador); la gacetilla es local
        externo = res is not None and not res[1].startswith("estacion") and res[1] != "linea_entre" or (
            res is not None and res[1] == "linea_entre" and any(
                f"{r['pais']}|{e}" in geo["_cache"] and geo["_cache"][f"{r['pais']}|{e}"] for e in (l.get("extremos") or []) if e))
        time.sleep(0.35 if externo else 0.02)
        if n % 25 == 0 or n == len(pend):
            geo_p.write_text(json.dumps(geo, ensure_ascii=False), encoding="utf-8")
            resu = sum(1 for k, v in geo.items() if not k.startswith("_") and "lat" in v)
            print(f"  {n}/{len(pend)} · resueltos {resu} · {time.time() - t0:.0f}s", flush=True)


PROMPT_TRAD = """Traduce al español de España el contenido de estas fichas de investigaciones
ferroviarias (base eRAIL). Devuelve SOLO un array JSON con el mismo número de objetos, mismas
claves y mismos ids, con cada texto traducido. Reglas:
- Nombres propios de estaciones, pueblos, empresas y líneas: déjalos tal cual (puedes añadir
  «estación de», «línea de» cuando ayude). No traduzcas siglas de empresas (DB, SNCF...).
- Mantén números, unidades, fechas, puntos kilométricos y siglas técnicas (SPAD → rebase de señal,
  RS → material rodante, RU → empresa ferroviaria, IM → administrador de infraestructura,
  level crossing → paso a nivel).
- No resumas, no añadas comentarios, no explanations. Un texto null se queda null.
- "titulo" es un titular; "ubicacion_nombre" es la ubicación tal como la describe el informe."""

CAMPOS_TRAD = ("titulo", "ubicacion_nombre", "descripcion", "danos", "causa_directa", "causas_sistemicas")


def traducir(presupuesto=9000, hilos=6):
    """Campos de texto al español, por lotes de ~presupuesto caracteres, con punto de control."""
    base, key = cargar_api()
    regs = json.loads((DIR / "europa-investigaciones.json").read_text(encoding="utf-8"))
    salida = DIR / "_es.json"
    hecho = json.loads(salida.read_text(encoding="utf-8")) if salida.exists() else {}
    pend = [r for r in regs if r["id"] not in hecho]
    lotes, lote, n = [], [], 0
    for r in pend:
        tamaño = sum(len(str(r.get(c) or "")) for c in CAMPOS_TRAD) + sum(
            len(str(x.get("titulo") or "")) + len(str(x.get("texto") or "")) for x in r["recomendaciones"])
        if lote and n + tamaño > presupuesto:
            lotes.append(lote)
            lote, n = [], 0
        lote.append(r)
        n += tamaño
    if lote:
        lotes.append(lote)
    print(f"pendientes {len(pend)} registros en {len(lotes)} lotes")

    def tratar(l):
        entrada = [{"id": r["id"], **{c: r.get(c) for c in CAMPOS_TRAD},
                    "recomendaciones": [{"titulo": x.get("titulo"), "texto": x.get("texto")} for x in r["recomendaciones"]]}
                   for r in l]
        txt = pedir_llm(base, key, [{"role": "user", "content": PROMPT_TRAD + "\n\n" + json.dumps(entrada, ensure_ascii=False)}],
                        max_tokens=12000)
        out = {}
        # parseo tolerante objeto a objeto: una ficha rota no tira el lote
        dec = json.JSONDecoder()
        for m in re.finditer(r'\{\s*"id"\s*:', txt):
            try:
                o, _ = dec.raw_decode(txt, m.start())
            except ValueError:
                continue
            r = next((x for x in l if x["id"] == o.get("id")), None)
            if not r or len(o.get("recomendaciones") or []) != len(r["recomendaciones"]):
                continue
            out[r["id"]] = {c: o.get(c) for c in CAMPOS_TRAD} | {"recomendaciones": o["recomendaciones"]}
        return out

    t0 = time.time()
    with ThreadPoolExecutor(hilos) as ex:
        for k, res in enumerate(ex.map(tratar, lotes), 1):
            hecho.update(res)
            if k % 10 == 0 or k == len(lotes):
                salida.write_text(json.dumps(hecho, ensure_ascii=False), encoding="utf-8")
                print(f"  {k}/{len(lotes)} lotes · {len(hecho)} registros · {time.time() - t0:.0f}s", flush=True)
    salida.write_text(json.dumps(hecho, ensure_ascii=False), encoding="utf-8")


def md_es():
    """Una ficha Markdown en español por investigación: md-es/erail/<PAIS>/<id>.md."""
    regs = json.loads((DIR / "europa-investigaciones.json").read_text(encoding="utf-8"))
    es_tr = json.loads((DIR / "_es.json").read_text(encoding="utf-8")) if (DIR / "_es.json").exists() else {}
    geo_p = DIR / "_geo.json"
    geo = json.loads(geo_p.read_text(encoding="utf-8")) if geo_p.exists() else {}
    es = es_auditados(regs)
    md_v = json.loads((DIR / "_md.json").read_text(encoding="utf-8")) if (DIR / "_md.json").exists() else {}
    TIPO_ES = {"descarrilamiento": "Descarrilamiento", "colision": "Colisión", "colision_obstaculo": "Colisión con obstáculo",
               "conato_colision": "Conato de colisión", "paso_a_nivel": "Accidente en paso a nivel",
               "arrollamiento_persona": "Atropello", "incendio": "Incendio", "rebase_senal": "Rebase de señal",
               "retroceso": "Movimiento no autorizado", "descarrilamiento_escape": "Fuga de material",
               "fallos_material": "Rotura de vía", "fallos_senal": "Fallo de señalización", "otro": "Otro"}
    METODO_ES = {"sin_geo": "sin coordenadas", "estacion_osm": "estación (OpenStreetMap)", "poblacion_osm": "población (OpenStreetMap)",
                 "estacion_osm_texto": "estación (OpenStreetMap)", "poblacion_osm_texto": "población (OpenStreetMap)",
                 "linea_entre": "punto medio de la línea entre dos lugares"}
    raiz = RAIZ / "md-es" / "erail"
    n = 0
    for r in regs:
        t = es_tr.get(r["id"]) or {}
        g = geo.get(r["id"]) or {}
        cc = r["pais"]
        (raiz / cc).mkdir(parents=True, exist_ok=True)
        lat, lng = g.get("lat"), g.get("lng")
        metodo = g.get("metodo_geo", "sin_geo")
        visor = None
        if r["id"] in es:
            a = es[r["id"]]
            lat, lng = a.get("lat"), a.get("lng")
            metodo = a.get("metodo_geo") or "sin_geo"
            visor = a.get("id")
        titulo = t.get("titulo") or r["titulo"]
        fm = ["---", "id: " + r["id"], "titulo: " + json.dumps(titulo, ensure_ascii=False), f"pais: {cc}",
              f"pais_nombre: {NOMBRE_PAIS.get(cc, cc)}", f"fecha: {r['fecha']}", f"tipo: {r['tipo']}",
              f"tipo_erail: {json.dumps(r['tipo_erail'], ensure_ascii=False)}", f"tipo_informe: {r['tipo_informe']}",
              f"fallecidos: {r['fallecidos']}", f"heridos_graves: {r['heridos_graves']}", "fuente: eRAIL",
              "idioma: es", f"traduccion: {'si' if t else 'pendiente'}", f"url_fuente: {json.dumps(r['url_fuente'])}",
              "lat: " + (f"{lat:.5f}" if lat is not None else "null"), "lng: " + (f"{lng:.5f}" if lng is not None else "null"),
              "metodo_geo: " + metodo]
        if visor:
            fm.append("visor_id: " + visor)
        fm.append("---")
        cuerpo = [f"# {titulo}", ""]
        if r["titulo"] != titulo:
            cuerpo += [f"*{r['titulo']}*", ""]
        ubic = t.get("ubicacion_nombre") or r["ubicacion_nombre"]
        cuerpo += ["| | |", "|---|---|", f"| **País** | {NOMBRE_PAIS.get(cc, cc)} |", f"| **Fecha** | {r['fecha']} |",
                   f"| **Tipo** | {TIPO_ES.get(r['tipo'], r['tipo_erail'])} |",
                   f"| **Informe** | {r['tipo_informe']} · {r['estado_investigacion']} |",
                   f"| **Fallecidos / heridos graves** | {r['fallecidos']} / {r['heridos_graves']} |",
                   f"| **Ubicación** | {ubic} |",
                   "| **Coordenadas** | " + (f"{lat:.5f}, {lng:.5f} · {METODO_ES.get(metodo, metodo)}" if lat is not None else "sin resolver") + " |"]
        if r.get("organo_investigador"):
            cuerpo.append(f"| **Órgano investigador** | {r['organo_investigador']} |")
        if r.get("entidades"):
            cuerpo.append(f"| **Empresas** | {', '.join(r['entidades'])} |")
        cuerpo += ["", f"Fuente: [eRAIL · {NOMBRE_PAIS.get(cc, cc)}]({r['url_fuente']})", ""]
        if r.get("url_pdf"):
            cuerpo += [f"Informe: {r['url_pdf']}", ""]
        informe_es = (md_v.get(r["id"]) or {}).get("md_es")
        if informe_es:
            cuerpo += [f"Informe completo en castellano: [`{informe_es}`](../{informe_es})", ""]
        for etiqueta, clave in (("Descripción", "descripcion"), ("Daños", "danos"),
                                ("Causa directa", "causa_directa"), ("Causas sistémicas", "causas_sistemicas")):
            val = t.get(clave) or r.get(clave)
            if val:
                cuerpo += [f"## {etiqueta}", "", str(val).strip(), ""]
        if r["recomendaciones"]:
            cuerpo += ["## Recomendaciones de seguridad", ""]
            for i, x in enumerate(r["recomendaciones"], 1):
                tr = t.get("recomendaciones") if isinstance(t.get("recomendaciones"), list) else []
                tt = (tr[i - 1] if i - 1 < len(tr) and isinstance(tr[i - 1], dict) else {}).get("titulo") or x.get("titulo")
                tx = (tr[i - 1] if i - 1 < len(tr) and isinstance(tr[i - 1], dict) else {}).get("texto") or x.get("texto")
                cuerpo += [f"### {i}. {tt}", ""]
                if x.get("fecha"):
                    cuerpo += [f"*{x['fecha']}*", ""]
                if tx:
                    cuerpo += [str(tx).strip(), ""]
        (raiz / cc / f"{r['id']}.md").write_text("\n".join(fm + cuerpo), encoding="utf-8")
        n += 1
    print(f"fichas md-es: {n} en {raiz}")


# ---------------------------------------------------------------- 3b. vincular md-es
FECHA_RE = [re.compile(r"(\d{2})\.(\d{2})\.(\d{4})"), re.compile(r"(\d{2})(\d{2})(\d{4})"),
            re.compile(r"(\d{4})-(\d{2})-(\d{2})")]


def fechas_en(nombre):
    """Fechas (ISO) que aparecen en un nombre de fichero de informe, en orden de aparición."""
    out = []
    for m in re.finditer(r"(\d{1,2})[.\-_]?(\d{2})[.\-_]?(\d{4})|(\d{4})-(\d{2})-(\d{2})", nombre):
        if m.group(4):
            a, mes, d = m.group(4), m.group(5), m.group(6)
        else:
            d, mes, a = m.group(1), m.group(2), m.group(3)
        if 1 <= int(mes) <= 12 and 1 <= int(d) <= 31:
            f = f"{a}-{int(mes):02d}-{int(d):02d}"
            if f not in out:
                out.append(f)
    return out


def vincular_md():
    """Cruza cada investigación con su informe en castellano md-es/<CC>/<AAAA>/<fichero>.md.
    1) el nombre del fichero lleva el id eRAIL (cz-10784); 2) mismo país y año y la fecha del
    nombre coincide con la del suceso; si no, queda sin informe vinculado."""
    import subprocess
    regs = json.loads((DIR / "europa-investigaciones.json").read_text(encoding="utf-8"))
    try:
        lista = subprocess.run(["git", "ls-tree", "-r", "--name-only", "HEAD", "md-es/"],
                               capture_output=True, text=True, cwd=RAIZ, check=True).stdout.split("\n")
    except Exception:
        lista = [str(p.relative_to(RAIZ)) for p in (RAIZ / "md-es").rglob("*.md")]
    lista = [l.strip() for l in lista if l.strip().endswith(".md")]
    por_id, por_fecha = {}, {}
    for p in lista:
        partes = p.split("/")
        if len(partes) < 4:
            continue
        cc, anio, fichero = partes[1], partes[2], partes[-1]
        cc = "GB" if cc.upper() == "UK" else cc.upper()
        m = re.search(r"(?:^|[^a-z])([a-z]{2})[-_ ]?(\d{2,6})", fichero.lower())
        if m and m.group(1) == cc.lower():
            por_id.setdefault(f"{cc}-{int(m.group(2))}", []).append(p)
        por_fecha.setdefault((cc, anio), []).append((p, fechas_en(fichero)))
    vinc, como = {}, collections.Counter()
    for r in regs:
        num = r["id"].split("-")[1] if "-" in r["id"] and r["id"].split("-")[1].isdigit() else None
        cands = por_id.get(f"{r['pais']}-{int(num)}") if num else None
        if cands:
            finales = [p for p in cands if re.search(r"final|abschluss|endbericht|schlussbericht|definitiv|rapport_final|final", p.lower())]
            elegido = finales[0] if len(finales) == 1 else (cands[0] if len(cands) else None)
            vinc[r["id"]] = {"md_es": elegido, "match": "id" if len(cands) == 1 else "id+",
                             "todos": cands if len(cands) > 1 else None}
            como["id" if len(cands) == 1 else "id+"] += 1
            continue
        mismo = [p for p, fs in por_fecha.get((r["pais"], str(r["anio"])), []) if fs and fs[0] == r["fecha"]]
        if len(mismo) == 1:
            vinc[r["id"]] = {"md_es": mismo[0], "match": "fecha"}
            como["fecha"] += 1
        else:
            como["sin_md" if not cands and not mismo else "ambiguo"] += 1
            if cands or mismo:
                vinc[r["id"]] = {"md_es": None, "match": "ambiguo", "candidatos": (cands or mismo)[:5]}
    (DIR / "_md.json").write_text(json.dumps(vinc, ensure_ascii=False), encoding="utf-8")
    print(len(vinc), "vínculos:", dict(como))


# ---------------------------------------------------------------- 4. publicar
def coords_desde_informe(j):
    """Los JSON de España (geocodificar_via) guardan el punto en ubicacion.lat/lng; el resto en la raíz."""
    if not j.get("lat") and (j.get("ubicacion") or {}).get("lat"):
        u = j["ubicacion"]
        j["lat"], j["lng"] = u["lat"], u["lng"]
        j["metodo_geo"] = u.get("metodo_geo") or "via_pk"
        j["geo_confianza"] = u.get("geo_confianza")
        j["geo_nota"] = u.get("geo_nota")
    return j


def publicar():
    regs = json.loads((DIR / "europa-investigaciones.json").read_text(encoding="utf-8"))
    lug = json.loads((DIR / "_lugares.json").read_text(encoding="utf-8")) if (DIR / "_lugares.json").exists() else {}
    geo_p = DIR / "_geo.json"
    geo = json.loads(geo_p.read_text(encoding="utf-8")) if geo_p.exists() else {}
    es = es_auditados(regs)
    ligeros, detalle = [], {}
    import collections
    met = collections.Counter()
    es_tr = json.loads((DIR / "_es.json").read_text(encoding="utf-8")) if (DIR / "_es.json").exists() else {}
    md_v = json.loads((DIR / "_md.json").read_text(encoding="utf-8")) if (DIR / "_md.json").exists() else {}
    caus = json.loads((DIR / "_causas.json").read_text(encoding="utf-8")) if (DIR / "_causas.json").exists() else {}
    recom = json.loads((DIR / "_recomendaciones.json").read_text(encoding="utf-8")) if (DIR / "_recomendaciones.json").exists() else {}
    for r in regs:
        g = geo.get(r["id"]) or {}
        r["lugar_tipo"] = (lug.get(r["id"]) or {}).get("tipo")
        if (md_v.get(r["id"]) or {}).get("md_es"):
            r["md_es"] = md_v[r["id"]]["md_es"]
        t = es_tr.get(r["id"]) or {}
        if t.get("titulo"):
            r["titulo_original"] = r["titulo"]
            r["titulo"] = t["titulo"]
        if t.get("ubicacion_nombre"):
            r["ubicacion_original"] = r["ubicacion_nombre"]
            r["ubicacion_nombre"] = t["ubicacion_nombre"]
        if r["id"] in es:
            a = es[r["id"]]
            r.update(lat=a.get("lat"), lng=a.get("lng"), metodo_geo=a.get("metodo_geo") or "sin_geo",
                     geo_veredicto=a.get("geo_veredicto") or "sin_coords",
                     geo_dist_m=a.get("geo_dist_m"), geo_motivo=a.get("geo_motivo"),
                     visor_id=a.get("id"))
            if a.get("lat"):
                r["estacion"], r["provincia"] = a.get("estacion"), a.get("provincia")
        else:
            r.update(lat=g.get("lat"), lng=g.get("lng"), metodo_geo=g.get("metodo_geo", "sin_geo"),
                     estacion=g.get("estacion"), provincia=g.get("provincia"), geo_nota=g.get("geo_nota"))
            if g.get("lat"):
                r["geo_veredicto"] = "duda"  # geocodificado, no auditado contra la red del país
                r["geo_motivo"] = f"Punto por nombre del lugar ({g.get('metodo_geo')}), no contrastado con el informe"
            else:
                r["geo_motivo"] = "Sin resolver el lugar con OpenStreetMap"
        met[r["metodo_geo"]] += 1
        rec = {k: r.pop(k, None) for k in ("descripcion", "danos", "causa_directa", "causas_sistemicas",
                                            "recomendaciones", "costes_eur", "tipo_linea", "tipo_ubicacion",
                                            "tipo_movimiento", "organo_investigador", "estado_investigacion",
                                            "url_fuente", "tipo_erail")}
        rec["id"] = r["id"]
        # Normalizacion: causas y recomendaciones de _causas.json y _recomendaciones.json
        if r["id"] in caus:
                c = caus[r["id"]]
                rec["causa_directa_codigo"] = c.get("causa_directa_codigo")
                rec["causas_sistemicas_codigos"] = c.get("causas_sistemicas_codigos", [])
                rec["leccion_aprendida"] = c.get("leccion_aprendida")
        if r["id"] in recom:
                rec["recomendaciones_tema"] = {x["tema"]: 0 for x in recom[r["id"]]}
                for x in recom[r["id"]]:
                    rec["recomendaciones_tema"][x["tema"]] = rec["recomendaciones_tema"].get(x["tema"], 0) + 1
                rec["recomendaciones_etiquetadas"] = recom[r["id"]][:10]
        # textos en español cuando la traducción existe; si no, el original
        t = es_tr.get(r["id"]) or {}
        for c in ("descripcion", "danos", "causa_directa", "causas_sistemicas"):
            if t.get(c):
                rec[c + "_original"] = rec[c]
                rec[c] = t[c]
        if isinstance(t.get("recomendaciones"), list) and t["recomendaciones"]:
            for x, tr in zip(rec["recomendaciones"] or [], t["recomendaciones"]):
                if not isinstance(tr, dict):
                    continue
                if tr.get("titulo"):
                    x["titulo_original"], x["titulo"] = x.get("titulo"), tr["titulo"]
                if tr.get("texto"):
                    x["texto_original"], x["texto"] = x.get("texto"), tr["texto"]
        detalle[r["id"]] = rec
        # informe estructurado desde el md-es (scripts/md_a_json.py): lo que solo está en el texto
        fj = DB.parent.parent / "json" / r["pais"] / f"{r['id'].lower()}.json"
        if fj.exists():
            j = coords_desde_informe(json.loads(fj.read_text(encoding="utf-8")))
            if j.get("lat"):
                # Mejorar ubicacion: los JSON del localizador (via_pk_osm, via_pk_aprox) sustituyen
                # la gacetilla original cuando tienen geo_confianza o son metodo_pk; los informes
                # que no fueron tocados por el localizador se quedan con el metodo original.
                if (j.get("geo_confianza") or "pk" in j.get("metodo_geo", "")) and not (
                        r.get("lat") and r.get("geo_veredicto") == "ok"):
                    r["lat"], r["lng"] = j["lat"], j["lng"]
                    r["metodo_geo"] = j["metodo_geo"]
                    r["geo_confianza"] = j.get("geo_confianza")
                    r["geo_motivo"] = j.get("geo_motivo")
                    r["geo_nota"] = j.get("geo_nota")
            rec["informe_es"] = {k: j.get(k) for k in ("expediente", "titulo", "resumen", "causa_directa", "causas_sistemicas",
                                                        "recomendaciones", "entidades", "ubicacion", "tipo_suceso", "md_es")}
            rec["informe_es"]["md_es"] = r.get("md_es") or j.get("md_es")
            if j.get("estacion") and not r.get("estacion"):
                r["estacion"] = j["estacion"]
            r["pk"] = r.get("pk") or (j.get("ubicacion") or {}).get("pk")
            r["linea"] = r.get("linea") or (j.get("ubicacion") or {}).get("linea")
            if not r.get("lat") and j.get("lat"):
                # el informe nombra la estación que el texto eRAIL no dejaba resolver
                r["lat"], r["lng"] = j["lat"], j["lng"]
                r["metodo_geo"] = j["metodo_geo"]
                r["geo_veredicto"] = "duda"
                r["geo_motivo"] = j.get("geo_motivo")
                r["geo_confianza"] = j.get("geo_confianza")
                r["estacion"] = j.get("estacion")
                r["geo_nota"] = j.get("geo_nota")
        ligeros.append(r)
    # informes en castellano sin registro eRAIL (informes antiguos o no notificados): entran como registros propios
    extra = 0
    for fj in sorted((RAIZ / "json").glob("*/*-md-*.json")):
        j = coords_desde_informe(json.loads(fj.read_text(encoding="utf-8")))
        ident = j["id"]
        if ident in detalle:
            continue
        cc = j["pais"]
        ub = j.get("ubicacion") or {}
        r = {"id": ident, "pais": cc, "pais_nombre": NOMBRE_PAIS.get(cc, cc), "clave": ident,
             "fecha": j.get("fecha") or j.get("fecha_suceso"), "anio": None, "hora": "",
             "titulo": j.get("titulo") or j.get("titulo_erail") or fj.stem, "tipo": j.get("tipo_suceso") or "otro",
             "tipo_categoria": None, "tipo_informe": j.get("tipo_informe") or "otro",
             "fallecidos": j.get("fallecidos"), "heridos_graves": j.get("heridos_graves"), "heridos_leves": None,
             "ubicacion_nombre": ub.get("texto") or ub.get("estacion") or j.get("ubicacion_erail"),
             "estacion": j.get("estacion"), "provincia": ub.get("provincia"), "linea": ub.get("linea"), "pk": ub.get("pk"),
             "entidades": j.get("entidades") or [], "n_recomendaciones": len(j.get("recomendaciones") or []),
             "url_pdf": j.get("url_pdf"), "lat": j.get("lat"), "lng": j.get("lng"),
             "metodo_geo": j.get("metodo_geo", "sin_geo"), "geo_veredicto": j.get("geo_veredicto", "sin_coords"),
             "geo_nota": j.get("geo_nota"), "geo_motivo": j.get("geo_motivo"),
             "lugar_tipo": "estacion" if ub.get("estacion") else "otro", "fuente": "ERA informe (md-es)",
             "md_es": j.get("md_es"), "modelo": j.get("modelo")}
        if r["fecha"]:
            try:
                r["anio"] = int(str(r["fecha"])[:4])
            except Exception:
                pass
        detalle[ident] = {"id": ident, "pais": cc, "fuente": "ERA informe (md-es)", "url_pdf": r["url_pdf"],
                          "informe_es": {k: j.get(k) for k in ("expediente", "titulo", "resumen", "causa_directa",
                                                                "causas_sistemicas", "recomendaciones", "entidades",
                                                                "ubicacion", "tipo_suceso", "md_es")},
                          "recomendaciones": [{"texto": t} for t in (j.get("recomendaciones") or []) if isinstance(t, str)]}
        # normalizacion tambien para los informes sin registro eRAIL
        if ident in caus:
            c = caus[ident]
            detalle[ident]["causa_directa_codigo"] = c.get("causa_directa_codigo")
            detalle[ident]["causas_sistemicas_codigos"] = c.get("causas_sistemicas_codigos", [])
            detalle[ident]["leccion_aprendida"] = c.get("leccion_aprendida")
        if ident in recom:
            fj_rec = {}
            for x in recom[ident]:
                fj_rec[x["tema"]] = fj_rec.get(x["tema"], 0) + 1
            detalle[ident]["recomendaciones_tema"] = fj_rec
            detalle[ident]["recomendaciones_etiquetadas"] = recom[ident][:10]
        ligeros.append(r)
        extra += 1
    print(f"informes sin registro eRAIL añadidos: {extra}")
    DB.mkdir(parents=True, exist_ok=True)
    con = sum(1 for r in ligeros if r.get("lat"))
    met = collections.Counter(r.get("metodo_geo", "sin_geo") for r in ligeros)
    (DB / "erail.json").write_text(json.dumps({
        "generado": datetime.now().isoformat(timespec="seconds"),
        "fuente": "ERA — eRAIL database (Excel oficial), accident investigations",
        "origen_xlsx": XLSX.name,
        "n": len(ligeros), "con_coordenadas": con, "con_md_es": sum(1 for r in ligeros if r.get("md_es")),
        "metodos_geo": dict(met), "registros": ligeros}, ensure_ascii=False, indent=0), encoding="utf-8")
    (DB / "erail-detalle.json").write_text(json.dumps(detalle, ensure_ascii=False), encoding="utf-8")
    # mcp.json: versión fina para el MCP remoto (Cloudflare Worker) — solo campos normalizados
    mcp = []
    for r in ligeros:
        d = detalle.get(r["id"]) or {}
        mcp.append({
            "id": r["id"], "pais": r.get("pais"), "anio": r.get("anio"), "fecha": r.get("fecha"),
            "titulo": (r.get("titulo") or "")[:160], "tipo": r.get("tipo"), "tipo_informe": r.get("tipo_informe"),
            "estacion": r.get("estacion"), "lat": r.get("lat"), "lng": r.get("lng"),
            "fallecidos": r.get("fallecidos") or 0, "heridos_graves": r.get("heridos_graves") or 0,
            "n_recomendaciones": r.get("n_recomendaciones") or 0,
            "causa": d.get("causa_directa_codigo"), "sistemicas": d.get("causas_sistemicas_codigos") or [],
            "leccion": (d.get("leccion_aprendida") or "")[:300] or None,
            "resumen": (d.get("resumen") or (d.get("informe_es") or {}).get("resumen") or "")[:500],
            "recomendaciones": [{"tema": x.get("tema"), "destinatario": x.get("destinatario"), "resumen": (x.get("resumen") or "")[:200]}
                                for x in (d.get("recomendaciones_etiquetadas") or [])[:6]],
            "url": r.get("url_pdf") or r.get("url") or "", "md_es": r.get("md_es"),
        })
    (DB / "mcp.json").write_text(json.dumps({"generado": datetime.now().isoformat(timespec="seconds"),
                                             "n": len(mcp), "registros": mcp}, ensure_ascii=False),
                                 encoding="utf-8")
    print(f"publicados {len(ligeros)} · con coordenadas {con} ({con / len(ligeros):.1%})")
    for k, v in met.most_common():
        print(f"  {k:18s} {v}")


if __name__ == "__main__":
    paso = sys.argv[1] if len(sys.argv) > 1 else "extraer"
    if paso == "extraer":
        extraer()
    elif paso == "lugares":
        lugares(lote=int(sys.argv[2]) if len(sys.argv) > 2 else 30)
    elif paso == "estaciones":
        estaciones(sys.argv[2] if len(sys.argv) > 2 else None)
    elif paso == "geocodificar":
        geocodificar(limite=int(sys.argv[2]) if len(sys.argv) > 2 else 0)
    elif paso == "vincular-md":
        vincular_md()
    elif paso == "traducir":
        traducir(presupuesto=int(sys.argv[2]) if len(sys.argv) > 2 else 9000, hilos=int(sys.argv[3]) if len(sys.argv) > 3 else 6)
    elif paso == "md-es":
        md_es()
    elif paso == "publicar":
        publicar()
    else:
        print(__doc__)
