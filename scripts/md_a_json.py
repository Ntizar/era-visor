#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Todos los informes en castellano (md-es/<CC>/<AAAA>/*.md) → JSON con qwen4.

Uso:
    python scripts/md_a_json.py [CC ...] [--limite N] [--hilos 4]

Sigue el esquema de `estructurar_pais.py` (el eRAIL manda en los campos tabulares; el modelo
extrae lo que solo está en el informe: expediente, estación, pk, línea, resumen, causas,
recomendaciones, entidades). Cada informe produce `json/<CC>/<id>.json`; los hechos son
reanudables: lo que ya existe no se vuelve a pedir.

Después: `python scripts/md_a_json.py --geolocalizar` sitúa cada informe por su estación
(gacetilla OpenStreetMap del país) o por la línea entre dos estaciones.
"""
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))
import erail_europa as eu  # noqa: E402  (cargar_api, DIR, Gacetilla, resolver, texto_fallback)

MODELO = os.environ.get("MD_JSON_MODELO", "qwen4-35b-a3b")
PHOTON_REAL, NOMINATIM_REAL = eu.buscar_photon, eu.buscar_nominatim
CABEZA, COLA = int(os.environ.get("MD_JSON_CABEZA", 12000)), int(os.environ.get("MD_JSON_COLA", 12000))

SCHEMA_PROMPT = """Eres un extractor de datos de informes de investigación de accidentes ferroviarios.
Del texto del informe (en castellano), extrae EXACTAMENTE este JSON (sin markdown, solo el JSON):

{
 "expediente": "número de expediente o referencia del informe, ej 0041/2008, o null",
 "titulo": "título descriptivo en español (máx 120 chars): qué ocurrió y dónde",
 "fecha_suceso": "YYYY-MM-DD o null",
 "tipo_informe": "final|interino|relacion|otro",
 "tipo_suceso": "descarrilamiento|arrollamiento|colision|paso_a_nivel|incendio|fallos_senal|otro",
 "ubicacion": {"estacion": "nombre de la estación/apeadero más cercano TAL CUAL está escrito en el informe, o null",
               "provincia": "región/provincia o null",
               "pk": "punto kilométrico (número, con coma decimal si así viene) o null",
               "linea": "línea o tramo (p. ej. «Madrid–Hendaya», «Dresden–Bautzen») o null",
               "texto": "descripción breve del lugar exacto (pk, sentido, vía, paso a nivel) o null"},
 "entidades": ["empresas operadoras y gestores de infraestructura implicados, tal cual"],
 "resumen": "resumen del suceso en español, 3-5 frases",
 "causa_directa": "causa directa según el informe, 1-3 frases, o null",
 "causas_sistemicas": "factores sistémicos o de fondo según el informe, o null",
 "recomendaciones": ["texto breve de cada recomendación de seguridad, con destinatario si aparece"],
 "fallecidos": null,
 "heridos_graves": null,
 "notas": null
}

REGLAS:
- NO inventes datos. Si un campo no está en el texto, pon null. (fallecidos/heridos_graves: null siempre, se toman de eRAIL)
- Los nombres de estaciones, pueblos y empresas se copian TAL CUAL, en su idioma original.
- Si el texto está en otro idioma, traduce título y resumen al español.
- Devuelve SOLO JSON válido."""


def pedir_qwen(base, key, texto, reintentos=3):
    cuerpo = json.dumps({"model": MODELO, "temperature": 0.1, "max_tokens": 3000, "enable_thinking": False,
                         "messages": [{"role": "system", "content": SCHEMA_PROMPT},
                                      {"role": "user", "content": f"INFORME:\n\n{texto}"}]}).encode()
    for i in range(reintentos):
        p = subprocess.run(["curl", "-s", "-m", "240", base + "/chat/completions",
                            "-H", "Authorization: Bearer " + key,
                            "-H", "Content-Type: application/json",
                            "-H", "User-Agent: era-visor/md-a-json", "--data-binary", "@-"],
                           input=cuerpo, capture_output=True)
        try:
            r = json.loads(p.stdout)
            if r.get("error"):
                raise RuntimeError(r["error"].get("message", "")[:90])
            contenido = r["choices"][0]["message"]["content"].strip()
            contenido = re.sub(r"^```(?:json)?\s*|\s*```$", "", contenido)
            d = json.loads(contenido)
            if isinstance(d, dict) and d.get("ubicacion") is not None:
                return d
        except Exception as ex:
            print(f"    reintento {i + 1}: {str(ex)[:80]}", flush=True)
        time.sleep(5 * (i + 1))
    return None


def ventana(texto, cabeza=CABEZA, cola=COLA):
    texto = re.sub(r"^---\r?\n[\s\S]*?\r?\n---\r?\n", "", texto)  # frontmatter
    if len(texto) <= cabeza + cola:
        return texto
    return texto[:cabeza] + "\n\n[... texto intermedio omitido ...]\n\n" + texto[-cola:]


def informes(paises):
    """(ruta md-es, país, id) de todos los informes en castellano."""
    inv = {v["md_es"]: k for k, v in json.loads((eu.DIR / "_md.json").read_text(encoding="utf-8")).items()
           if v.get("md_es") and v.get("match") != "ambiguo"}
    out = []
    raiz = RAIZ / "md-es"
    for p in sorted(raiz.glob("*/*/*.md")):
        if p.parts[-3] == "erail":
            continue
        cc = p.parts[-3]
        cc = "GB" if cc.upper() == "UK" else cc
        if paises and cc not in paises:
            continue
        erail_id = inv.get(str(p.relative_to(RAIZ)))
        ident = erail_id.lower() if erail_id else f"{cc.lower()}-md-{re.sub(r'[^a-z0-9]+', '-', p.stem.lower()).strip('-')[:60]}"
        out.append((p, cc, ident, erail_id))
    return out


def estructurar(paises, limite=0, hilos=4):
    base, key = eu.cargar_api()
    regs = {r["id"]: r for r in json.loads((eu.DIR / "europa-investigaciones.json").read_text(encoding="utf-8"))}
    pend = []
    for p, cc, ident, erail_id in informes(paises):
        out = RAIZ / "json" / cc / f"{ident}.json"
        if not out.exists():
            pend.append((p, cc, ident, erail_id, out))
    if limite:
        pend = pend[:limite]
    if os.environ.get("MD_JSON_REVERSA"):
        pend.reverse()  # para repartir el trabajo entre dos procesos sin pisarse
    print(f"{len(pend)} informes por estructurar con {MODELO}", flush=True)
    t0 = time.time()
    hechos = [0]

    def uno(item):
        p, cc, ident, erail_id, out = item
        texto = p.read_text(encoding="utf-8", errors="replace")
        if "Pendiente de OCR" in texto[:400] or len(texto.strip()) < 300:
            datos = {"notas": "pendiente de OCR o informe vacío"}
        else:
            datos = pedir_qwen(base, key, ventana(texto))
        if datos is None:
            print(f"  ✗ {p.name}", flush=True)
            return False
        r = regs.get(erail_id) or {}
        registro = {
            "id": ident, "pais": cc, "erail_id": erail_id,
            "md_es": str(p.relative_to(RAIZ)), "modelo": MODELO,
            **datos,
            # eRAIL manda en los tabulares
            "fecha": r.get("fecha") or datos.get("fecha_suceso"),
            "fallecidos": r.get("fallecidos") if r else datos.get("fallecidos"),
            "heridos_graves": r.get("heridos_graves") if r else datos.get("heridos_graves"),
            "titulo_erail": r.get("titulo"), "ubicacion_erail": r.get("ubicacion_nombre"),
            "n_recomendaciones_erail": r.get("n_recomendaciones"),
            "url_pdf": r.get("url_pdf"), "url_fuente": r.get("url_fuente"),
        }
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(registro, ensure_ascii=False, indent=1), encoding="utf-8")
        hechos[0] += 1
        if hechos[0] % 20 == 0:
            print(f"  {hechos[0]}/{len(pend)} · {time.time() - t0:.0f}s", flush=True)
        return True

    with ThreadPoolExecutor(hilos) as ex:
        list(ex.map(uno, pend))
    print(f"estructurados {hechos[0]}/{len(pend)} en {time.time() - t0:.0f}s", flush=True)


def geolocalizar(paises, photon=False):
    """Cada informe → lat/lng por su estación (gacetilla OSM), por la línea entre dos estaciones
    o por el lugar del texto eRAIL. Marca `metodo_geo` y `geo_veredicto: duda` (no auditado).

    Con `photon=True`, los que siguen sin coordenadas se buscan en el geocodificador por la
    estación, la provincia o el lugar que nombra el informe (punto del pueblo, no de la vía)."""
    regs = {r["id"]: r for r in json.loads((eu.DIR / "europa-investigaciones.json").read_text(encoding="utf-8"))}
    lug = json.loads((eu.DIR / "_lugares.json").read_text(encoding="utf-8"))
    # reutiliza la caché del geocodificador (nombres ya consultados en Photon durante la geocodificación eRAIL)
    cache_p = eu.DIR / "_geo_cache.json"
    if cache_p.exists():
        cache = json.loads(cache_p.read_text(encoding="utf-8"))
    else:
        geo_p = eu.DIR / "_geo.json"
        cache = json.loads(geo_p.read_text(encoding="utf-8")).get("_cache", {}) if geo_p.exists() else {}
    # solo gacetilla de estaciones y caché: sin consultas nuevas al geocodificador (las poblaciones
    # ya se consultaron durante la geocodificación eRAIL y están en la caché)
    eu.buscar_photon = eu.buscar_nominatim = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("sin red"))
    eu.time.sleep = lambda s: None
    if photon:
        eu.buscar_photon, eu.buscar_nominatim = PHOTON_REAL, NOMINATIM_REAL
    gaz = {}
    n = con = 0
    for p, cc, ident, erail_id in informes(paises):
        f = RAIZ / "json" / cc / f"{ident}.json"
        if not f.exists():
            continue
        j = json.loads(f.read_text(encoding="utf-8"))
        n += 1
        if cc not in gaz:
            gaz[cc] = eu.Gacetilla(cc)
        ub = j.get("ubicacion") or {}
        l = {"tipo": "estacion" if ub.get("estacion") else "otro", "lugar": ub.get("estacion"),
             "extremos": re.split(r"\s*[-–—]\s*", ub["linea"]) if ub.get("linea") and re.search(r"\s[-–—]\s", ub["linea"]) else None,
             "_texto": ub.get("texto") or (regs.get(erail_id) or {}).get("ubicacion_nombre") or ""}
        res = eu.resolver(l, cc, cache, gaz[cc])
        if not res and erail_id and (lug.get(erail_id) or {}).get("lugar"):
            res = eu.resolver({**lug[erail_id], "_texto": l["_texto"]}, cc, cache, gaz[cc])
        for k in ("lat", "lng", "metodo_geo", "geo_nota", "estacion"):
            j.pop(k, None)
        if res:
            j["lat"], j["lng"] = res[0]
            j["metodo_geo"] = res[1]
            j["geo_nota"] = res[2]
            if res[1].startswith("estacion"):
                j["estacion"] = res[2]
            j["geo_veredicto"] = "duda"
            j["geo_motivo"] = f"Punto por nombre del lugar ({res[1]}), no contrastado con la red del país"
            con += 1
        else:
            j["metodo_geo"] = "sin_geo"
            j["geo_veredicto"] = "sin_coords"
            if photon:
                for q, tipo in ((ub.get("estacion"), "estacion"), (ub.get("provincia"), "poblacion"),
                                (eu.texto_fallback(l["_texto"]) if l["_texto"] else None, "poblacion")):
                    k = f"{cc}|{q}"
                    if not q or k in cache:
                        continue
                    try:
                        cache[k] = eu.elegir(eu.buscar_photon(q, cc), tipo)
                    except Exception:
                        cache[k] = None
                    if cache[k]:
                        j["lat"], j["lng"] = cache[k][0]
                        j["metodo_geo"] = cache[k][1] + "_texto"
                        j["geo_nota"] = cache[k][2]
                        j["geo_veredicto"] = "duda"
                        j["geo_motivo"] = "Punto del lugar nombrado en el informe, sin contrastar con la red del país"
                        con += 1
                        break
        f.write_text(json.dumps(j, ensure_ascii=False, indent=1), encoding="utf-8")
        if n % 200 == 0:
            cache_p.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
            print(f"  {n} informes · {con} situados", flush=True)
    print(f"geolocalizados {con}/{n}", flush=True)


if __name__ == "__main__":
    opts = {"--limite", "--hilos"}
    argv = sys.argv[1:]
    args = [a for i, a in enumerate(argv) if not a.startswith("--") and (i == 0 or argv[i - 1] not in opts)]
    paises = {("GB" if a.upper() == "UK" else a.upper()) for a in args}
    limite = int(sys.argv[sys.argv.index("--limite") + 1]) if "--limite" in sys.argv else 0
    hilos = int(sys.argv[sys.argv.index("--hilos") + 1]) if "--hilos" in sys.argv else 4  # qwen4: máx. 5 simultáneas en NaN
    if "--geolocalizar" in sys.argv:
        geolocalizar(paises, photon="--photon" in sys.argv)
    else:
        estructurar(paises, limite, hilos)
