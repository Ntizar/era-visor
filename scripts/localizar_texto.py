#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Último recurso de ubicación: para informes sin pk ni estación resoluble, qwen4 extrae del texto
el lugar más concreto que nombra el informe (estación, pueblo, paso a nivel) y se busca en Photon/OSM.

El punto es APROXIMADO (confianza baja): «lugar nombrado en el informe», no un pk sobre la vía.

Uso: python scripts/localizar_texto.py [--hilos 2] [--limite N] [--paises GB,DK]
Escribe lat/lng/metodo_geo='lugar_texto'/geo_confianza='baja' en json/<CC>/<id>.json (reanudable).
"""
import json
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))
import erail_europa as eu  # noqa: E402

MODELO = "qwen4-35b-a3b"
TIPOS_OK = {"station", "halt", "stop", "tram_stop", "railway", "level_crossing", "crossing",
            "village", "town", "hamlet", "suburb", "city", "municipality", "neighbourhood"}
PROMPT = """Eres analista de informes de accidentes ferroviarios. Del texto de ubicación siguiente extrae el lugar
más concreto y buscable en un mapa. Devuelve SOLO un JSON:
{"lugar": "<nombre propio del sitio: estación, apeadero, pueblo, barrio o paso a nivel, sin 'estación de'>",
 "pueblo": "<municipio o ciudad más cercana si aparece, si no ''>",
 "tipo": "estacion|pueblo|paso_a_nivel|otro",
 "confianza": "alta|media|baja"}
Si el texto solo da genéricos (país, región, 'red nacional', 'línea X' sin lugar) devuelve {"lugar": ""}."""


def pedir(base, key, texto):
    cuerpo = json.dumps({"model": MODELO, "temperature": 0, "max_tokens": 200, "enable_thinking": False,
                         "messages": [{"role": "system", "content": PROMPT},
                                      {"role": "user", "content": texto[:2500]}]}).encode()
    for i in range(4):
        p = subprocess.run(["curl", "-s", "-m", "120", base + "/chat/completions", "-H", "Authorization: Bearer " + key,
                            "-H", "Content-Type: application/json", "--data-binary", "@-"], input=cuerpo, capture_output=True)
        try:
            r = json.loads(p.stdout)
            if r.get("error"):
                raise RuntimeError(str(r["error"])[:80])
            c = re.sub(r"^```(?:json)?\s*|\s*```$", "", r["choices"][0]["message"]["content"].strip())
            return json.loads(c)
        except Exception as ex:
            time.sleep(3 * (i + 1) if "concurrency" in str(ex) else 2)
    return None


def buscar(lugar, pueblo, cc):
    """1) gacetilla local de estaciones OSM (sin red); 2) Nominatim (1 petición/1,2 s); 3) Photon."""
    try:
        import localizar as L
        if cc not in _GAZ:
            _GAZ[cc] = L.indexar_gacetilla(eu.Gacetilla(cc))
        gaz = eu.Gacetilla(cc)
        e = L.buscar_estacion(gaz, _GAZ[cc], lugar)
        if e:
            return e["lat"], e["lng"], e.get("nombre"), e.get("tipo", "station")
    except Exception:
        pass
    for q in (f"{lugar}, {pueblo}" if pueblo else lugar, lugar):
        try:
            time.sleep(1.2)
            for name, _, tipo, cat, coords in eu.buscar_nominatim(q, cc):
                if tipo in TIPOS_OK or cat in ("railway", "place"):
                    return coords[1], coords[0], name, tipo
        except Exception:
            pass
        try:
            for name, city, osmt, tipo, coords in eu.buscar_photon(q, cc):
                if (osmt or tipo) in TIPOS_OK:
                    return coords[1], coords[0], name, osmt or tipo
        except Exception:
            pass
    return None


_GAZ = {}


CACHE_P = eu.DIR / "_lugar_texto.json"
CACHE = json.loads(CACHE_P.read_text(encoding="utf-8")) if CACHE_P.exists() else {}


def main(hilos=2, limite=0, paises=None):
    base, key = eu.cargar_api()
    pend = []
    for f in sorted((RAIZ / "json").glob("*/*.json")):
        cc = f.parent.name
        if paises and cc not in paises:
            continue
        j = json.loads(f.read_text(encoding="utf-8"))
        u = j.get("ubicacion") or {}
        if j.get("metodo_geo") == "sin_geo" and (u.get("texto") or j.get("resumen")):
            pend.append((f, j))
    if limite:
        pend = pend[:limite]
    print(f"{len(pend)} informes sin punto con texto", flush=True)
    t0, ok = time.time(), 0

    def uno(item):
        nonlocal ok
        f, j = item
        cc = f.parent.name
        u = j.get("ubicacion") or {}
        cache = CACHE
        d = cache.get(j["id"])
        if d is None:
            texto = f"Estación: {u.get('estacion') or ''}\nLínea: {u.get('linea') or ''}\nTexto: {u.get('texto') or ''}\nResumen: {(j.get('resumen') or '')[:600]}"
            d = pedir(base, key, texto) or {}
            cache[j["id"]] = d
            if len(cache) % 25 == 0:
                CACHE_P.write_text(json.dumps(CACHE, ensure_ascii=False), encoding="utf-8")
        if not d.get("lugar"):
            return
        r = buscar(d["lugar"].strip(), (d.get("pueblo") or "").strip(), cc)
        if not r:
            return
        lat, lng, name, tipo = r
        j["lat"], j["lng"] = round(lat, 5), round(lng, 5)
        j["metodo_geo"] = "lugar_texto"
        j["geo_confianza"] = "baja"
        j["geo_nota"] = f"Lugar nombrado en el informe («{d['lugar']}»), buscado en OSM por nombre: {name} ({tipo})"
        j["geo_lugar"] = d["lugar"]
        f.write_text(json.dumps(j, ensure_ascii=False, indent=1), encoding="utf-8")
        ok += 1
        if ok % 20 == 0:
            print(f"  {ok} situados · {time.time() - t0:.0f}s", flush=True)

    with ThreadPoolExecutor(hilos) as ex:
        list(ex.map(uno, pend))
    CACHE_P.write_text(json.dumps(CACHE, ensure_ascii=False), encoding="utf-8")
    print(f"lugar_texto: {ok} de {len(pend)} en {time.time() - t0:.0f}s · con lugar extraído {sum(1 for v in CACHE.values() if v.get('lugar'))}", flush=True)


if __name__ == "__main__":
    a = sys.argv[1:]
    p = a[a.index("--paises") + 1].split(",") if "--paises" in a else None
    main(int(a[a.index("--hilos") + 1]) if "--hilos" in a else 2,
         int(a[a.index("--limite") + 1]) if "--limite" in a else 0, p)
