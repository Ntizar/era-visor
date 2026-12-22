#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Etiqueta cada recomendación de seguridad con tema y destinatario (qwen4), para poder
agrupar «mejoras propuestas» por tema, país y año.

Uso:
    python scripts/etiquetar_recomendaciones.py [--limite N] [--hilos 2]

Lee `data/db/erail-detalle.json`, guarda el resultado por id en `data/erail/_recomendaciones.json`
(reanudable). Cada recomendación recibe: tema (de la lista fija), destinatario y resumen breve.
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
TEMAS = ["via", "agujas", "material_rodante", "senalizacion", "factor_humano", "formacion", "procedimientos",
         "velocidad", "paso_a_nivel", "carga", "meteo", "mantenimiento", "gestion", "comunicacion", "diseno",
         "catenaria", "otro"]
DESTINATARIOS = ["gestor_infraestructura", "operador", "autoridad_investigacion", "fabricante", "otro"]

PROMPT = """Eres un analista de seguridad ferroviaria. Recibes recomendaciones de seguridad de un informe
de investigación de accidente ferroviario. Para cada una devuelve SOLO un JSON: una lista con un objeto por
recomendación, en el mismo orden:
[{"tema": "<uno de: %s>", "destinatario": "<uno de: %s>", "resumen": "<qué pide, en una frase en español>"}]

Reglas: un solo tema por recomendación (el principal). Si no se puede decidir, "otro". No inventes: usa
solo el texto de la recomendación.""" % (", ".join(TEMAS), ", ".join(DESTINATARIOS))


def pedir(base, key, texto, reintentos=5):
    cuerpo = json.dumps({"model": MODELO, "temperature": 0, "max_tokens": 1500, "enable_thinking": False,
                         "messages": [{"role": "system", "content": PROMPT},
                                      {"role": "user", "content": texto}]}).encode()
    for i in range(reintentos):
        p = subprocess.run(["curl", "-s", "-m", "240", base + "/chat/completions",
                            "-H", "Authorization: Bearer " + key,                            "-H", "Content-Type: application/json",
                            "--data-binary", "@-"],
                           input=cuerpo, capture_output=True)
        try:
            r = json.loads(p.stdout)
            if r.get("error"):
                raise RuntimeError(r["error"].get("message", "")[:90])
            c = re.sub(r"^```(?:json)?\s*|\s*```$", "", r["choices"][0]["message"]["content"].strip())
            d = json.loads(c)
            if isinstance(d, list) and all(isinstance(x, dict) and x.get("tema") in TEMAS for x in d):
                return d
        except Exception as ex:
            if "concurrency" in str(ex):
                time.sleep(4 * (i + 1))
            else:
                time.sleep(2 * (i + 1))
    return None


def main(limite=0, hilos=2):
    base, key = eu.cargar_api()
    det = json.loads((RAIZ / "data/db/erail-detalle.json").read_text(encoding="utf-8"))
    out_p = eu.DIR / "_recomendaciones.json"
    hecho = json.loads(out_p.read_text(encoding="utf-8")) if out_p.exists() else {}
    pend = [(k, v) for k, v in det.items() if v.get("recomendaciones") and k not in hecho]
    if limite:
        pend = pend[:limite]
    print(f"{len(pend)} informes por etiquetar (de {sum(1 for v in det.values() if v.get('recomendaciones'))})", flush=True)
    t0, n = time.time(), 0

    def uno(item):
        nonlocal n
        k, v = item
        textos = [(x.get("texto") or "") if isinstance(x, dict) else str(x) for x in v["recomendaciones"]]
        textos = [t[:1500] for t in textos if t.strip()]
        if not textos:
            hecho[k] = []
            return
        d = pedir(base, key, "\n".join(f"{i + 1}. {t}" for i, t in enumerate(textos)))
        if d is None:
            print(f"  ✗ {k}", flush=True)
            return
        hecho[k] = d[:len(textos)]
        n += 1
        if n % 20 == 0:
            out_p.write_text(json.dumps(hecho, ensure_ascii=False), encoding="utf-8")
            print(f"  {n}/{len(pend)} · {time.time() - t0:.0f}s", flush=True)

    with ThreadPoolExecutor(hilos) as ex:
        list(ex.map(uno, pend))
    out_p.write_text(json.dumps(hecho, ensure_ascii=False), encoding="utf-8")
    print(f"etiquetados {n}/{len(pend)} en {time.time() - t0:.0f}s", flush=True)


if __name__ == "__main__":
    a = sys.argv[1:]
    main(int(a[a.index("--limite") + 1]) if "--limite" in a else 0,
         int(a[a.index("--hilos") + 1]) if "--hilos" in a else 2)
