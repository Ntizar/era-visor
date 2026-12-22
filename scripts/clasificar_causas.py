#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Normaliza las causas de los accidentes eRAIL a una taxonomia fija con qwen4.

Para cada registro de data/db/erail-detalle.json con texto de causa
(causa_directa o causas_sistemicas; el texto de informe_es manda si existe)
pide al modelo un JSON:
    {"causa_directa_codigo": <codigo>,
     "causas_sistemicas_codigos": [<codigo>, ...],
     "leccion_aprendida": "una frase en espanol"}

Regla: si el texto no permite decidir, 'otro' o 'sin_causa'; no inventar.

Uso:
    python scripts/clasificar_causas.py                     # todo lo elegible
    python scripts/clasificar_causas.py --limite 300 --paises ES:100,DE:100,CZ:100 --hilos 2
    python scripts/clasificar_causas.py --informe           # distribucion del checkpoint

Checkpoint reanudable en data/erail/_causas.json (dict id -> resultado).
"""
import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from erail_europa import cargar_api


def cargar_clave():
    """(base, key): la clave del .env de Hermes manda (la del entorno puede estar obsoleta)."""
    base, _ = cargar_api()
    for p in (Path.home() / ".hermes" / ".env",):
        if p.exists():
            for linea in p.read_text(encoding="utf-8", errors="replace").splitlines():
                m = re.match(r'\s*(?:export\s+)?OPENAI_API_KEY\s*=\s*"?([^"\s]+)', linea)
                if m:
                    return base, m.group(1)
    return base, os.environ.get("OPENAI_API_KEY", "").strip().strip('"')

RAIZ = Path(__file__).resolve().parent.parent
DETALLE = RAIZ / "data" / "db" / "erail-detalle.json"
CHECKPOINT = RAIZ / "data" / "erail" / "_causas.json"
MODELO = os.environ.get("CAUSAS_MODELO", "qwen4-35b-a3b")
MAX_CHARS = 1400  # recorte del texto de causa por campo

TAXONOMIA = {
    "via": "via y estructura: rotura de carril, geometria, tuneles, puentes",
    "agujas": "desvios y agujas",
    "material_rodante": "ruedas, bogies, frenos, puertas, vehiculo",
    "senalizacion": "senales, ATP, enclavamientos, balizas",
    "factor_humano": "errores del maquinista u operador, fatiga",
    "terceros": "personas, vehiculos u obstaculos ajenos fuera de paso a nivel",
    "paso_a_nivel": "paso a nivel",
    "carga": "mercancias mal aseguradas o carga",
    "meteo": "clima",
    "mantenimiento": "deficiencias de mantenimiento de infraestructura o material",
    "gestion": "organizacion, procedimientos, comunicacion, seguridad de gestion",
    "suicidio": "comportamiento intencionado",
    "catenaria": "electrificacion, energia",
    "otro": "no encaja en ninguna categoria",
    "sin_causa": "el texto no permite determinar causa",
}
CODIGOS = set(TAXONOMIA)

PROMPT = """Clasifica las causas de un suceso ferroviario segun esta taxonomia FIJA.
Codigos (usa exactamente estos):
""" + "\n".join(f"- {c}: {d}" for c, d in TAXONOMIA.items()) + """

Responde SOLO un JSON con este formato:
{"causa_directa_codigo": "<codigo>",
 "causas_sistemicas_codigos": ["<codigo>", ...],
 "leccion_aprendida": "<una frase en espanol que resuma que hay que cambiar para que no vuelva a pasar>"}

Reglas:
- causa_directa_codigo: UN solo codigo. Si el texto de 'causa directa' esta vacio,
  deducelo de las causas sistemicas solo si es claro; si no, 'otro'.
- causas_sistemicas_codigos: lista (puede estar vacia) de los codigos de las causas
  sistemicas; repite codigo si hay varias causas del mismo tipo.
- Si el texto no permite decidir, usa 'otro' o 'sin_causa'. NO inventes causas
  que no estejam en el texto.
- leccion_aprendida: una sola frase en espanol, concreta.
- No respondas nada fuera del JSON."""


def texto_causas(reg):
    """(causa_directa, causas_sistemicas) con prioridad al texto de informe_es."""
    ie = reg.get("informe_es") or {}
    cd = (ie.get("causa_directa") or reg.get("causa_directa") or "").strip()
    cs = (ie.get("causas_sistemicas") or reg.get("causas_sistemicas") or "").strip()
    return cd[:MAX_CHARS], cs[:MAX_CHARS]


def pedir_clasificacion(base, key, cd, cs, reintentos=5):
    partes = []
    if cd:
        partes.append("CAUSA DIRECTA (informe):\n" + cd)
    if cs:
        partes.append("CAUSAS SISTEMICAS (informe):\n" + cs)
    if not partes:
        return None
    cuerpo = json.dumps({"model": MODELO, "temperature": 0, "max_tokens": 600,
                         "enable_thinking": False,
                         "messages": [{"role": "system", "content": PROMPT},
                                      {"role": "user", "content": "\n\n".join(partes)}]}).encode()
    for i in range(reintentos):
        p = subprocess.run(["curl", "-s", "-m", "180", base + "/chat/completions",
                            "-H", "Authorization: Bearer " + key,
                            "-H", "Content-Type: application/json",
                            "--data-binary", "@-"],
                           input=cuerpo, capture_output=True)
        try:
            r = json.loads(p.stdout)
            if r.get("error"):
                msg = r["error"].get("message", "") or ""
                if "concurrency" in msg.lower():
                    espera = 15 * (i + 1)
                    print(f"    limite de concurrencia; espero {espera}s", flush=True)
                    time.sleep(espera)
                    continue
                raise RuntimeError(msg[:90])
            contenido = r["choices"][0]["message"]["content"].strip()
            contenido = re.sub(r"^```(?:json)?\s*|\s*```$", "", contenido)
            d = json.loads(contenido)
            if isinstance(d, dict) and d.get("causa_directa_codigo"):
                return normalizar(d)
        except Exception as ex:
            print(f"    reintento {i + 1}: {str(ex)[:80]}", flush=True)
        time.sleep(5 * (i + 1))
    return None


def normalizar(d):
    cd = d.get("causa_directa_codigo")
    if not isinstance(cd, str):
        cd = ""
    cd = cd.strip().lower().replace(" ", "_")
    if cd not in CODIGOS:
        cd = "otro"
    cs = d.get("causas_sistemicas_codigos")
    if isinstance(cs, str):
        cs = [cs]
    if not isinstance(cs, list):
        cs = []
    cs = [c.strip().lower().replace(" ", "_") for c in cs if isinstance(c, str)]
    cs = [c for c in cs if c in CODIGOS]
    leccion = d.get("leccion_aprendida")
    leccion = leccion.strip() if isinstance(leccion, str) else ""
    return {"causa_directa_codigo": cd, "causas_sistemicas_codigos": cs,
            "leccion_aprendida": leccion[:300]}


def elegir(detalle, hecho, limite, paises):
    """Ids elegibles (con texto de causa), excluyendo los ya clasificados."""
    por_pais = {}
    for rid, reg in sorted(detalle.items()):
        cd, cs = texto_causas(reg)
        if not (cd or cs):
            continue
        iso = (reg.get("id") or rid).split("-")[0].upper()
        if rid in hecho:
            continue
        por_pais.setdefault(iso, []).append(rid)
    sel = []
    if paises:
        for iso, n in paises:
            sel.extend(por_pais.get(iso, [])[:n])
    else:
        orden = sorted(por_pais, key=lambda k: (-len(por_pais[k]), k))
        for iso in orden:
            sel.extend(por_pais[iso])
    if limite:
        sel = sel[:limite]
    return sel, por_pais


def guardar(checkpoint, datos):
    tmp = checkpoint.with_suffix(".tmp")
    tmp.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
    tmp.replace(checkpoint)


def informe(datos, detalle, elegibles_total):
    from collections import Counter
    cd = Counter(v["causa_directa_codigo"] for v in datos.values())
    if not datos:
        print("\n(checkpoint vacio: nada clasificado aun)")
        return
    print(f"\n== Distribucion de causa_directa_codigo ({len(datos)} clasificados, "
          f"{elegibles_total} elegibles en total) ==")
    for c, n in cd.most_common():
        print(f"  {c:16s} {n:5d}  {100 * n / len(datos):5.1f}%")
    otro = cd.get("otro", 0)
    sin = cd.get("sin_causa", 0)
    print(f"\n  'otro': {otro} ({100 * otro / len(datos):.1f}%)  "
          f"'sin_causa': {sin} ({100 * sin / len(datos):.1f}%)")
    # 8 ejemplos: uno por cada uno de los 8 codigos mas frecuentes, con el pais rotando
    print("\n== 8 ejemplos (texto de causa -> codigo) ==")
    usados = set()
    paises_ej = ("ES", "DE", "CZ")
    for i, (c, _) in enumerate(cd.most_common(8)):
        pref = paises_ej[i % 3]
        cand = sorted(rid for rid in datos
                      if datos[rid]["causa_directa_codigo"] == c and rid not in usados
                      and (rid.split("-")[0]).upper() == pref)
        if not cand:  # si ese pais no tiene el codigo, cualquiera sin usar
            cand = sorted(rid for rid in datos
                          if datos[rid]["causa_directa_codigo"] == c and rid not in usados)
        for rid in cand[:1]:
            usados.add(rid)
            cd_txt, cs_txt = texto_causas(detalle.get(rid, {}))
            ejemplo = (cd_txt or cs_txt)[:180].replace("_x000D_", " ")
            ejemplo = re.sub(r"\s+", " ", ejemplo).strip()
            print(f"  [{c}] {rid}: {ejemplo}")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limite", type=int, default=0, help="maximo de registros a procesar")
    ap.add_argument("--paises", default="", help="reparto, p.ej. ES:100,DE:100,CZ:100")
    ap.add_argument("--hilos", type=int, default=2, help="hilos (max 2: limite del proveedor)")
    ap.add_argument("--informe", action="store_true", help="solo imprimir distribucion del checkpoint")
    args = ap.parse_args()
    args.hilos = max(1, min(args.hilos, 2))

    detalle = json.loads(DETALLE.read_text(encoding="utf-8"))
    CHECKPOINT.parent.mkdir(parents=True, exist_ok=True)
    datos = json.loads(CHECKPOINT.read_text(encoding="utf-8")) if CHECKPOINT.exists() else {}
    elegibles_total = sum(1 for r in detalle.values() if any(texto_causas(r)))

    if args.informe:
        informe(datos, detalle, elegibles_total)
        return

    paises = []
    if args.paises:
        for par in args.paises.split(","):
            iso, _, n = par.partition(":")
            paises.append((iso.strip().upper(), int(n or 0)))
    sel, por_pais = elegir(detalle, datos, args.limite, paises)
    print(f"Elegibles en total: {elegibles_total} | ya clasificados: {len(datos)} | "
          f"a procesar ahora: {len(sel)}", flush=True)
    if not sel:
        return

    base, key = cargar_clave()
    lock = threading.Lock()
    hechos = fallidos = 0
    t0 = time.time()

    def trabajar(rid):
        nonlocal hechos, fallidos
        r = pedir_clasificacion(base, key, *texto_causas(detalle[rid]))
        with lock:
            if r is None:
                fallidos += 1
                print(f"  FALLO {rid}", flush=True)
            else:
                datos[rid] = r
                hechos += 1
                if (hechos + fallidos) % 25 == 0:
                    guardar(CHECKPOINT, datos)
                    elap = time.time() - t0
                    print(f"  {hechos + fallidos}/{len(sel)} "
                          f"({elap / max(1, hechos + fallidos):.1f}s/registro)", flush=True)

    try:
        with ThreadPoolExecutor(max_workers=args.hilos) as ex:
            futs = [ex.submit(trabajar, rid) for rid in sel]
            for f in as_completed(futs):
                f.result()
    except KeyboardInterrupt:
        print("Interrumpido; guardando checkpoint...", flush=True)
    finally:
        guardar(CHECKPOINT, datos)

    print(f"\nHechos: {hechos} | fallidos: {fallidos} | tiempo: {time.time() - t0:.0f}s", flush=True)
    informe(datos, detalle, elegibles_total)


if __name__ == "__main__":
    main()