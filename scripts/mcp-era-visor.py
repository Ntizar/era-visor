#!/usr/bin/env python3
"""MCP de consultas a la base del visor ERA (eRAIL Europa + informes en castellano).

Datos: `data/db/erail.json` (índice) y `data/db/erail-detalle.json` (resumen, causas y
recomendaciones de cada informe), generados por `scripts/erail_europa.py publicar`.

Uso:
  python scripts/mcp-era-visor.py          # servidor (stdio, NDJSON)
  python scripts/mcp-era-visor.py --test    # autochequeo del protocolo (CI)

Registro (Claude Code / Hermes): `claude mcp add era-visor -- python <repo>/scripts/mcp-era-visor.py`
"""
import argparse
import json
import math
import pathlib
import subprocess
import sys
import unicodedata

ROOT = pathlib.Path(__file__).resolve().parent.parent
PROTOCOLOS_SOPORTADOS = ("2025-06-18", "2025-03-26", "2024-11-05")
CAUSA_ES = {"factor_humano": "Factor humano", "via": "Vía y estructura", "agujas": "Agujas y desvíos",
            "material_rodante": "Material rodante", "senalizacion": "Señalización", "terceros": "Terceros",
            "paso_a_nivel": "Paso a nivel", "carga": "Carga", "meteo": "Meteorología",
            "mantenimiento": "Mantenimiento", "gestion": "Gestión", "suicidio": "Comportamiento intencionado",
            "catenaria": "Catenaria", "otro": "Otro", "sin_causa": "Sin causa"}
_FILTROS_COMUNES = {
    "pais": {"type": "string", "description": "Código ISO de país (ES, DE, CZ, FR, GB…); ver herramienta tipos"},
    "anio": {"type": "integer"}, "anio_desde": {"type": "integer"}, "anio_hasta": {"type": "integer"},
    "tipo": {"type": "string", "description": "Tipo de suceso (valores en herramienta tipos)"},
    "causa": {"type": "string", "description": "Código de causa directa: " + ", ".join(CAUSA_ES)}}
NOMBRE_PAIS = {"AT": "Austria", "BE": "Bélgica", "BG": "Bulgaria", "CH": "Suiza", "CZ": "Chequia",
               "DE": "Alemania", "DK": "Dinamarca", "EE": "Estonia", "EL": "Grecia", "ES": "España",
               "FI": "Finlandia", "FR": "Francia", "GB": "Reino Unido", "HR": "Croacia", "HU": "Hungría",
               "IE": "Irlanda", "IT": "Italia", "LT": "Lituania", "LU": "Luxemburgo", "LV": "Letonia",
               "NL": "Países Bajos", "NO": "Noruega", "PL": "Polonia", "PT": "Portugal", "RO": "Rumanía",
               "SE": "Suecia", "SI": "Eslovenia", "SK": "Eslovaquia"}


def norm(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return " ".join(s.split())


class Datos:
    def __init__(self):
        idx = json.loads((ROOT / "data/db/erail.json").read_text(encoding="utf-8"))
        self.generado = idx.get("generado", "")
        self.version = idx.get("version", self.generado[:10])
        self.regs = idx["registros"]
        self.por_id = {r["id"].upper(): r for r in self.regs}
        for r in self.regs:
            r["_busca"] = norm(" ".join(str(r.get(k) or "") for k in ("titulo", "ubicacion_nombre", "estacion", "linea", "id")))
        self.det = None

    def detalle(self):
        if self.det is None:
            self.det = json.loads((ROOT / "data/db/erail-detalle.json").read_text(encoding="utf-8"))
        return self.det

    # ---- filtros comunes
    @staticmethod
    def filtrar(regs, a):
        pais = (a.get("pais") or "").upper()
        if pais:
            regs = [r for r in regs if r["pais"] == pais]
        d, h = a.get("anio_desde"), a.get("anio_hasta")
        if d is not None:
            regs = [r for r in regs if (r.get("anio") or 0) >= int(d)]
        if h is not None:
            regs = [r for r in regs if (r.get("anio") or 0) <= int(h)]
        if a.get("anio") is not None:
            regs = [r for r in regs if r.get("anio") == int(a["anio"])]
        if a.get("tipo"):
            regs = [r for r in regs if r.get("tipo") == a["tipo"]]
        if a.get("solo_con_coordenadas"):
            regs = [r for r in regs if r.get("lat")]
        if a.get("fallecidos_min") is not None:
            regs = [r for r in regs if (r.get("fallecidos") or 0) >= int(a["fallecidos_min"])]
        return regs

    @staticmethod
    def totales(regs):
        con = sum(1 for r in regs if r.get("lat"))
        return {"registros": len(regs), "fallecidos": sum(r.get("fallecidos") or 0 for r in regs),
                "heridos_graves": sum(r.get("heridos_graves") or 0 for r in regs),
                "recomendaciones": sum(r.get("n_recomendaciones") or 0 for r in regs),
                "con_coordenadas": con, "pct_coordenadas": round(con / len(regs) * 100, 1) if regs else None}

    # ---- herramientas
    def estado(self, _a):
        t = self.totales(self.regs)
        met = {}
        for r in self.regs:
            met[r.get("metodo_geo") or "sin_geo"] = met.get(r.get("metodo_geo") or "sin_geo", 0) + 1
        inf = sum(1 for r in self.regs if "-md-" not in r["id"])
        return json.dumps({"servidor": "era-visor", "version_datos": self.version, "generado": self.generado,
                           "fuente": "ERA — base eRAIL (Excel oficial) e informes de investigación en castellano",
                           "registros": t["registros"], "investigaciones_erail": inf,
                           "informes_sin_registro_erail": t["registros"] - inf,
                           "paises": len({r["pais"] for r in self.regs}),
                           "fallecidos": t["fallecidos"], "heridos_graves": t["heridos_graves"],
                           "con_coordenadas": t["con_coordenadas"], "pct_coordenadas": t["pct_coordenadas"],
                           "por_metodo_geo": dict(sorted(met.items(), key=lambda x: -x[1])),
                           "tipos_de_suceso": sorted({r["tipo"] for r in self.regs}),
                           "visord": "https://ntizar.github.io/era-visor/"}, ensure_ascii=False, indent=1)

    def estadisticas(self, a):
        campo = a.get("agrupar_por", "pais")
        regs = self.filtrar(self.regs, a)
        grupos = {}
        for r in regs:
            k = r.get(campo)
            if k is None:
                k = "sin dato"
            if campo == "pais":
                k = f"{k} {NOMBRE_PAIS.get(k, '')}".strip()
            g = grupos.setdefault(k, {"registros": 0, "fallecidos": 0, "heridos_graves": 0, "con_coordenadas": 0})
            g["registros"] += 1
            g["fallecidos"] += r.get("fallecidos") or 0
            g["heridos_graves"] += r.get("heridos_graves") or 0
            g["con_coordenadas"] += 1 if r.get("lat") else 0
        for g in grupos.values():
            g["pct_coordenadas"] = round(g["con_coordenadas"] / g["registros"] * 100, 1)
        filas = [{"grupo": k, **v} for k, v in sorted(grupos.items(), key=lambda x: -x[1]["registros"])]
        return json.dumps({"agrupado_por": campo, "filtros": {k: v for k, v in a.items() if k != "agrupar_por"},
                           "total": self.totales(regs), "grupos": filas}, ensure_ascii=False, indent=1)

    def buscar_normalizado(self, a):
        """Busca con la normalizacion completa: causas normalizadas (codigo + leccion aprendida),
        recomendaciones etiquetadas, y geolocalizacion (confianza)."""
        q = norm(a.get("texto", ""))
        regs = self.filtrar(self.regs, a)
        if q:
            regs = [r for r in regs if q in r["_busca"]]
        if a.get("orden") == "fallecidos":
            regs.sort(key=lambda r: -(r.get("fallecidos") or 0))
        else:
            regs.sort(key=lambda r: str(r.get("fecha") or ""), reverse=True)
        lim = min(int(a.get("limite") or 20), 100)
        det = self.detalle()
        out = []
        for r in regs[:lim]:
            d = det.get(r["id"], {})
            rec = {"id": r["id"], "pais": r["pais"], "fecha": r.get("fecha"), "titulo": r.get("titulo"),
                   "tipo": r.get("tipo"), "fallecidos": r.get("fallecidos"),
                   "estacion": r.get("estacion"), "lat": r.get("lat"), "lng": r.get("lng"),
                   "metodo_geo": r.get("metodo_geo"), "geo_confianza": r.get("geo_confianza"),
                   "causa_directa_codigo": d.get("causa_directa_codigo"),
                   "causas_sistemicas_codigos": d.get("causas_sistemicas_codigos", []),
                   "leccion_aprendida": d.get("leccion_aprendida"),
                   "temas_recomendaciones": d.get("recomendaciones_tema", {})}
            if a.get("solo_con_coordenadas"):
                if not r.get("lat"):
                    continue
            if a.get("causa"):
                if d.get("causa_directa_codigo") != a["causa"]:
                    continue
            out.append(rec)
        return json.dumps({"total": len(regs), "mostrados": len(out), "resultados": out}, ensure_ascii=False, indent=1)

    def buscar_informes(self, a):
        regs = self.filtrar(self.regs, a)
        q = norm(a.get("texto"))
        if q:
            regs = [r for r in regs if q in r["_busca"]]
        if a.get("orden") == "fallecidos":
            regs.sort(key=lambda r: -(r.get("fallecidos") or 0))
        else:
            regs.sort(key=lambda r: str(r.get("fecha") or ""), reverse=True)
        lim = min(int(a.get("limite") or 20), 100)
        return json.dumps({"total": len(regs), "mostrados": min(lim, len(regs)),
                           "resultados": [{k: r.get(k) for k in ("id", "pais", "fecha", "titulo", "tipo", "tipo_informe",
                                                                  "fallecidos", "heridos_graves", "estacion", "linea", "pk",
                                                                  "lat", "lng", "metodo_geo", "n_recomendaciones")} for r in regs[:lim]]},
                          ensure_ascii=False, indent=1)

    def informe(self, a):
        r = self.por_id.get(str(a.get("id", "")).strip().upper())
        if not r:
            return json.dumps({"error": f"No existe el informe '{a.get('id')}'. Usa buscar_informes para localizar el id."}, ensure_ascii=False)
        d = self.detalle().get(r["id"], {})
        inf = d.get("informe_es") or {}
        return json.dumps({**{k: r.get(k) for k in ("id", "pais", "fecha", "hora", "titulo", "titulo_original", "tipo", "tipo_informe",
                                                     "fallecidos", "heridos_graves", "ubicacion_nombre", "estacion", "provincia", "linea", "pk",
                                                     "entidades", "lat", "lng", "metodo_geo", "geo_veredicto", "geo_nota", "url_pdf", "url_fuente", "md_es")},
                           "expediente": inf.get("expediente"), "resumen": inf.get("resumen"),
                           "causa_directa": d.get("causa_directa") or inf.get("causa_directa"),
                           "causas_sistemicas": d.get("causas_sistemicas") or inf.get("causas_sistemicas"),
                           "recomendaciones": [x.get("texto") if isinstance(x, dict) else x for x in (d.get("recomendaciones") or inf.get("recomendaciones") or [])],
                           "ubicacion_informe": inf.get("ubicacion"),
                           "visor": f"https://ntizar.github.io/era-visor/?id={r['id']}"}, ensure_ascii=False, indent=1)

    def cercanos(self, a):
        lat0, lng0, radio = float(a["lat"]), float(a["lng"]), float(a.get("radio_km") or 10)
        out = []
        for r in self.regs:
            if not r.get("lat"):
                continue
            d = math.hypot((r["lat"] - lat0) * 111.3, (r["lng"] - lng0) * 111.3 * math.cos(math.radians(lat0)))
            if d <= radio:
                out.append((round(d, 2), r))
        out.sort(key=lambda x: x[0])
        lim = min(int(a.get("limite") or 30), 100)
        return json.dumps({"centro": [lat0, lng0], "radio_km": radio, "total": len(out), "mostrados": min(lim, len(out)),
                           "resultados": [{"distancia_km": d, **{k: r.get(k) for k in ("id", "fecha", "titulo", "tipo", "fallecidos", "estacion", "lat", "lng")}} for d, r in out[:lim]]},
                          ensure_ascii=False, indent=1)

    # ---- análisis del «por qué» (normalización con qwen4)
    def _norm(self):
        """Registros ligeros + causa normalizada, lección y recomendaciones etiquetadas (una sola vez)."""
        if getattr(self, "_norm_cache", None) is None:
            det = self.detalle()
            out = []
            for r in self.regs:
                d = det.get(r["id"]) or {}
                if d.get("causa_directa_codigo"):
                    x = dict(r)
                    x["causa"] = d["causa_directa_codigo"]
                    x["sistemicas"] = d.get("causas_sistemicas_codigos") or []
                    x["leccion"] = d.get("leccion_aprendida")
                    x["recs"] = d.get("recomendaciones_etiquetadas") or []
                    out.append(x)
            self._norm_cache = out
        return self._norm_cache

    @staticmethod
    def _contador(regs, clave, top=None):
        c = {}
        for r in regs:
            v = clave(r)
            if isinstance(v, list):
                for k in v:
                    c[k] = c.get(k, 0) + 1
            elif v:
                c[v] = c.get(v, 0) + 1
        items = sorted(c.items(), key=lambda x: -x[1])
        return items[:top] if top else items

    def _fuente(self, regs):
        return {"analizados": len(regs), "fuente": "eRAIL (Excel 02.12.2026) + informes en castellano estructurados y normalizados con qwen4",
                "nota_causa": "causa_directa_codigo: taxonomía propia de 15 códigos asignada por modelo a partir del texto del informe"}

    def por_que_ocurren(self, a):
        """Distribución de causas de un conjunto de incidentes + causas sistémicas + lecciones."""
        regs = [r for r in self._norm() if r["causa"] not in ("sin_causa", "otro")]
        regs = [r for r in self.filtrar(regs, a) if not a.get("causa") or r["causa"] == a["causa"]]
        if a.get("tema_recomendacion"):
            regs = [r for r in regs if any(x.get("tema") == a["tema_recomendacion"] for x in r["recs"])]
        n = len(regs)
        causas = self._contador(regs, lambda r: r["causa"])
        sist = self._contador(regs, lambda r: r["sistemicas"], 8)
        lecc = self._contador(regs, lambda r: r["leccion"], 8)
        fal = {}
        for r in regs:
            fal[r["causa"]] = fal.get(r["causa"], 0) + (r.get("fallecidos") or 0)
        out = self._fuente(regs)
        out.update({
            "analizados": n,
            "causa_directa": [{"codigo": k, "nombre": CAUSA_ES.get(k, k), "incidentes": v,
                               "pct": round(v / n * 100, 1) if n else None, "fallecidos": fal.get(k, 0)} for k, v in causas],
            "causas_sistemicas": [{"codigo": k, "nombre": CAUSA_ES.get(k, k), "incidentes": v} for k, v in sist],
            "lecciones_mas_repetidas": [{"leccion": k, "veces": v} for k, v in lecc],
            "por_tipo_de_suceso": {t[:24]: self._contador([r for r in regs if r.get("tipo") == t], lambda r: r["causa"], 3)
                                   for t, _ in self._contador(regs, lambda r: r.get("tipo"), 6)},
        })
        return json.dumps(out, ensure_ascii=False, indent=1)

    def incidentes_similares(self, a):
        """Ejemplos reales de incidentes con la misma causa (y tipo/país si se piden), con lección y recomendaciones."""
        causa = (a.get("causa") or "").strip()
        regs = [r for r in self._norm() if r["causa"] not in ("sin_causa", "otro") and (not causa or r["causa"] == causa)]
        regs = self.filtrar(regs, a)
        if a.get("tipo"):
            regs = [r for r in regs if r.get("tipo") == a["tipo"]]
        regs.sort(key=lambda r: (-(r.get("fallecidos") or 0), str(r.get("fecha") or "")), reverse=False)
        lim = min(int(a.get("limite") or 10), 30)
        out = self._fuente(regs)
        out["ejemplos"] = [{
            "id": r["id"], "pais": r.get("pais"), "fecha": r.get("fecha"), "tipo": r.get("tipo"),
            "fallecidos": r.get("fallecidos"), "estacion": r.get("estacion"),
            "titulo": r.get("titulo"), "causa": r["causa"], "sistemicas": r["sistemicas"],
            "leccion": r.get("leccion"),
            "recomendaciones": [f"[{x.get('tema')} → {x.get('destinatario')}] {x.get('resumen')}" for x in r["recs"][:4]],
        } for r in regs[:lim]]
        return json.dumps(out, ensure_ascii=False, indent=1)

    def lecciones_aprendidas(self, a):
        """Qué dice la base que hay que cambiar para que un tipo de accidente no se repita."""
        regs = self.filtrar(self._norm(), a)
        if a.get("causa"):
            regs = [r for r in regs if r["causa"] == a["causa"]]
        if a.get("tema_recomendacion"):
            regs = [r for r in regs if any(x.get("tema") == a["tema_recomendacion"] for x in r["recs"])]
        c = {}
        for r in regs:
            if r.get("leccion"):
                k = r["leccion"].strip()
                e = c.setdefault(k, {"veces": 0, "paises": set(), "ejemplo": r["id"]})
                e["veces"] += 1
                e["paises"].add(r.get("pais"))
                e["ejemplo"] = r["id"]
        top = sorted(c.items(), key=lambda x: -x[1]["veces"])[: int(a.get("limite") or 15)]
        out = self._fuente(regs)
        out["lecciones"] = [{"leccion": k, "veces": v["veces"], "paises": sorted(v["paises"]), "ejemplo_id": v["ejemplo"]}
                            for k, v in top]
        return json.dumps(out, ensure_ascii=False, indent=1)

    def recomendaciones_por_tema(self, a):
        """Mejoras propuestas, agrupadas por tema y destinatario, con países y ejemplos."""
        regs = self.filtrar(self._norm(), a)
        if a.get("causa"):
            regs = [r for r in regs if r["causa"] == a["causa"]]
        tema_f = a.get("tema")
        temas, dest, paises, ej = {}, {}, {}, []
        for r in regs:
            for x in r["recs"]:
                t = x.get("tema")
                if tema_f and t != tema_f:
                    continue
                temas[t] = temas.get(t, 0) + 1
                dest[x.get("destinatario")] = dest.get(x.get("destinatario"), 0) + 1
                paises.setdefault(t, {}).setdefault(r.get("pais"), 0)
                paises[t][r["pais"]] += 1
                ej.append({"tema": t, "destinatario": x.get("destinatario"), "resumen": x.get("resumen"),
                           "causa": r["causa"], "pais": r.get("pais"), "id": r["id"]})
        out = self._fuente(regs)
        out.update({
            "total_recomendaciones": sum(temas.values()),
            "por_tema": sorted(temas.items(), key=lambda x: -x[1]),
            "por_destinatario": sorted(dest.items(), key=lambda x: -x[1]),
            "paises_por_tema": {t: sorted(p.items(), key=lambda x: -x[1])[:6] for t, p in paises.items()},
            "ejemplos": ej[: int(a.get("limite") or 10)],
        })
        return json.dumps(out, ensure_ascii=False, indent=1)

    def comparar_paises(self, a):
        """Tabla países × categorías (causa directa, causa sistémica o tema de recomendación) con % dentro del país."""
        dim = a.get("dimension") or "causa"
        regs = self._norm()
        d, h = a.get("anio_desde"), a.get("anio_hasta")
        if d is not None:
            regs = [r for r in regs if (r.get("anio") or 0) >= int(d)]
        if h is not None:
            regs = [r for r in regs if (r.get("anio") or 0) <= int(h)]
        if a.get("paises"):
            ps = [p.strip().upper() for p in a["paises"].split(",") if p.strip()]
            regs = [r for r in regs if r.get("pais") in ps]
        por_pais = {}
        for r in regs:
            por_pais.setdefault(r.get("pais"), []).append(r)
        total_cat = self._contador(regs, lambda r: r["causa"] if dim == "causa" else (r["sistemicas"] if dim == "sistemica" else [x.get("tema") for x in r["recs"]]))
        cats = [k for k, _ in total_cat[: int(a.get("top") or 8)]]
        tabla = {}
        for pais, rs in sorted(por_pais.items(), key=lambda x: -len(x[1]))[: int(a.get("max_paises") or 15)]:
            fila = {"incidentes": len(rs), "fallecidos": sum(r.get("fallecidos") or 0 for r in rs)}
            for k in cats:
                if dim == "causa":
                    v = sum(1 for r in rs if r["causa"] == k)
                elif dim == "sistemica":
                    v = sum(1 for r in rs if k in r["sistemicas"])
                else:
                    v = sum(1 for r in rs if any(x.get("tema") == k for x in r["recs"]))
                fila[CAUSA_ES.get(k, k) if dim != "tema" else k] = {"n": v, "pct": round(v / len(rs) * 100, 1) if rs else None}
            tabla[NOMBRE_PAIS.get(pais, pais)] = fila
        return json.dumps({"dimension": dim, "categorias": [CAUSA_ES.get(k, k) if dim != "tema" else k for k in cats],
                           "orden": "países por nº de incidentes analizados", "tabla": tabla, **self._fuente(regs)},
                          ensure_ascii=False, indent=1)

    def tipos(self, _a):
        t, c = {}, {}
        for r in self.regs:
            t[r["tipo"]] = t.get(r["tipo"], 0) + 1
            c[r.get("tipo_informe") or "sin dato"] = c.get(r.get("tipo_informe") or "sin dato", 0) + 1
        return json.dumps({"tipo_suceso": dict(sorted(t.items(), key=lambda x: -x[1])),
                           "tipo_informe": dict(sorted(c.items(), key=lambda x: -x[1])),
                           "paises": dict(sorted(((NOMBRE_PAIS.get(k, k), v) for k, v in
                                                  __import__("collections").Counter(r["pais"] for r in self.regs).items()), key=lambda x: -x[1]))},
                          ensure_ascii=False, indent=1)


HERRAMIENTAS = [
    {"name": "estado", "description": "Cifras vivas de la base ERA del visor: registros, países, víctimas, coordenadas y calidad del punto. Úsalo ANTES de citar cifras.",
     "inputSchema": {"type": "object", "properties": {}, "required": []}, "fn": "estado"},
    {"name": "buscar_normalizado", "description": "Busca accidentes con normalizacion completa: causas (causa_directa_codigo, causas_sistemicas_codigos, leccion_aprendida), recomendaciones por tema, geolocalizacion con confianza. Admite filtros de pais, anio, tipo, causa y texto.",
     "inputSchema": {"type": "object", "properties": {
         "texto": {"type": "string", "description": "Texto libre: nombre de estacion, pueblo, linea, palabra del titulo"},
         "pais": {"type": "string"}, "anio": {"type": "integer"}, "anio_desde": {"type": "integer"}, "anio_hasta": {"type": "integer"},
         "tipo": {"type": "string"}, "fallecidos_min": {"type": "integer"}, "solo_con_coordenadas": {"type": "boolean"},
         "causa": {"type": "string", "description": "Codigo de causa: factor_humano, via, agujas, material_rodante, senalizacion, terceros, paso_a_nivel, carga, meteo, mantenimiento, gestion, suicidio, catenaria, otro, sin_causa"},
         "orden": {"type": "string", "enum": ["fecha", "fallecidos"]}, "limite": {"type": "integer", "description": "Max. 100 (por defecto 20)"}},
         "required": []}, "fn": "buscar_normalizado"},
    {"name": "tipos", "description": "Valores admisibles de los filtros: tipos de suceso, tipos de informe y países con su número de registros.",
     "inputSchema": {"type": "object", "properties": {}, "required": []}, "fn": "tipos"},
    {"name": "estadisticas", "description": "Agrega los registros por pais, anio, tipo, tipo_informe o metodo_geo, con registros, fallecidos, heridos graves y % con coordenadas. Admite los mismos filtros que buscar_informes.",
     "inputSchema": {"type": "object", "properties": {
         "agrupar_por": {"type": "string", "enum": ["pais", "anio", "tipo", "tipo_informe", "metodo_geo"], "description": "Campo de agrupación (por defecto pais)"},
         "pais": {"type": "string", "description": "Código ISO de dos letras, ej. DE, ES, CZ"},
         "anio": {"type": "integer"}, "anio_desde": {"type": "integer"}, "anio_hasta": {"type": "integer"},
         "tipo": {"type": "string", "description": "Tipo de suceso, ej. descarrilamiento, paso_a_nivel, colision, arrollamiento_persona, incendio"},
         "fallecidos_min": {"type": "integer"}, "solo_con_coordenadas": {"type": "boolean"}},
         "required": []}, "fn": "estadisticas"},
    {"name": "buscar_informes", "description": "Busca investigaciones de accidentes ferroviarios europeos por texto libre (título, estación, línea), país, año, tipo o número de víctimas. Devuelve una lista compacta con id, fecha, título, lugar y coordenadas.",
     "inputSchema": {"type": "object", "properties": {
         "texto": {"type": "string", "description": "Texto libre: nombre de estación, pueblo, línea, palabra del título"},
         "pais": {"type": "string"}, "anio": {"type": "integer"}, "anio_desde": {"type": "integer"}, "anio_hasta": {"type": "integer"},
         "tipo": {"type": "string"}, "fallecidos_min": {"type": "integer"}, "solo_con_coordenadas": {"type": "boolean"},
         "orden": {"type": "string", "enum": ["fecha", "fallecidos"]}, "limite": {"type": "integer", "description": "Máx. 100 (por defecto 20)"}},
         "required": []}, "fn": "buscar_informes"},
    {"name": "informe", "description": "Ficha completa de un informe por su id (ej. CZ-10784 o DE-3981): datos del suceso, coordenadas, resumen en castellano, causa directa, causas sistémicas y recomendaciones de seguridad.",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}, "fn": "informe"},
    {"name": "cercanos", "description": "Investigaciones situadas a menos de X km de un punto (lat, lng), ordenadas por distancia. Útil para «qué ha pasado cerca de esta estación».",
     "inputSchema": {"type": "object", "properties": {"lat": {"type": "number"}, "lng": {"type": "number"},
                                                        "radio_km": {"type": "number"}, "limite": {"type": "integer"}},
         "required": ["lat", "lng"]}, "fn": "cercanos"},
    {"name": "por_que_ocurren", "description": "POR QUÉ ocurren los accidentes: distribución de causas directas (nº, % y fallecidos), causas sistémicas más frecuentes, lecciones aprendidas más repetidas y causa dominante por tipo de suceso. Acepta filtros de país, años y tipo. Responde a «¿por qué descarrilan los trenes en Alemania?».",
     "inputSchema": {"type": "object", "properties": {**_FILTROS_COMUNES, "tema_recomendacion": {"type": "string"}}, "required": []}, "fn": "por_que_ocurren"},
    {"name": "incidentes_similares", "description": "Casos reales con una misma causa (opcionalmente mismo tipo y país), ordenados por gravedad, con la lección aprendida y sus recomendaciones. Responde a «dame ejemplos de choques en pasos a nivel y qué se recomendó».",
     "inputSchema": {"type": "object", "properties": {**_FILTROS_COMUNES, "limite": {"type": "integer", "description": "Máx. 30 (por defecto 10)"}}, "required": []}, "fn": "incidentes_similares"},
    {"name": "lecciones_aprendidas", "description": "Lecciones aprendidas que más se repiten en los informes (con nº de veces, países y un informe de ejemplo), filtrables por causa, tema, país y años. Responde a «qué se ha aprendido de los descarrilamientos por rotura de carril».",
     "inputSchema": {"type": "object", "properties": {**_FILTROS_COMUNES, "tema_recomendacion": {"type": "string"}, "limite": {"type": "integer"}}, "required": []}, "fn": "lecciones_aprendidas"},
    {"name": "recomendaciones_por_tema", "description": "Mejoras propuestas en los informes: total, recuento por tema y destinatario, países que más las emiten y ejemplos con resumen. Responde a «qué recomiendan los investigadores sobre señalización y a quién».",
     "inputSchema": {"type": "object", "properties": {**_FILTROS_COMUNES, "tema": {"type": "string"}, "limite": {"type": "integer"}}, "required": []}, "fn": "recomendaciones_por_tema"},
    {"name": "comparar_paises", "description": "Tabla países × categorías (dimension = causa | sistemica | tema) con nº y % dentro de cada país. Responde a «¿España tiene más accidentes por factor humano que la media europea?».",
     "inputSchema": {"type": "object", "properties": {"dimension": {"type": "string", "enum": ["causa", "sistemica", "tema"]}, "paises": {"type": "string", "description": "Códigos separados por comas, ej. ES,DE,FR"},
                                                        "anio_desde": {"type": "integer"}, "anio_hasta": {"type": "integer"}, "top": {"type": "integer"}, "max_paises": {"type": "integer"}},
      "required": []}, "fn": "comparar_paises"},
]


# ---------------------------------------------------------- protocolo ----
def responder(msg):
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def atender(linea, datos):
    try:
        req = json.loads(linea)
    except json.JSONDecodeError:
        return
    metodo, id_ = req.get("method"), req.get("id")
    if id_ is None:                      # notificación: nunca se responde
        return
    if metodo == "initialize":
        proto = req.get("params", {}).get("protocolVersion", "2024-11-05")
        responder({"jsonrpc": "2.0", "id": id_, "result": {
            "protocolVersion": proto if proto in PROTOCOLOS_SOPORTADOS else "2024-11-05",
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "era-visor", "version": datos.version}}})
    elif metodo == "tools/list":
        responder({"jsonrpc": "2.0", "id": id_, "result": {
            "tools": [{k: v for k, v in h.items() if k != "fn"} for h in HERRAMIENTAS]}})
    elif metodo == "tools/call":
        params = req.get("params", {})
        h = next((x for x in HERRAMIENTAS if x["name"] == params.get("name")), None)
        if not h:
            responder({"jsonrpc": "2.0", "id": id_, "error": {"code": -32602, "message": "herramienta desconocida"}})
            return
        try:
            texto = getattr(datos, h["fn"])(params.get("arguments") or {})
            responder({"jsonrpc": "2.0", "id": id_, "result": {"content": [{"type": "text", "text": texto}], "isError": False}})
        except Exception as e:           # error como contenido accionable
            responder({"jsonrpc": "2.0", "id": id_, "result": {"content": [{"type": "text", "text": f"Error: {e}"}], "isError": True}})
    elif metodo == "ping":
        responder({"jsonrpc": "2.0", "id": id_, "result": {}})
    else:
        responder({"jsonrpc": "2.0", "id": id_, "error": {"code": -32601, "message": f"método no soportado: {metodo}"}})


# --------------------------------------------------------- autochequeo ----
def test():
    datos = Datos()
    llamadas = [("estado", {}, lambda t: datos.version in t and '"registros"' in t),
                ("tipos", {}, lambda t: '"tipo_suceso"' in t and '"paises"' in t),
                ("estadisticas", {"agrupar_por": "pais"}, lambda t: "Alemania" in t and "pct_coordenadas" in t),
                ("buscar_informes", {"texto": "Malšice"}, lambda t: "CZ-10784" in t),
                ("informe", {"id": "cz-10784"}, lambda t: "resumen" in t and "Malšice" in t),
                ("cercanos", {"lat": 49.36, "lng": 14.58, "radio_km": 20}, lambda t: "CZ-10784" in t),
                ("por_que_ocurren", {"pais": "DE"}, lambda t: '"pct"' in t and "factor_humano" in t and '"lecciones_mas_repetidas"' in t),
                ("incidentes_similares", {"causa": "paso_a_nivel", "limite": 3}, lambda t: '"ejemplos"' in t and "recomendaciones" in t),
                ("lecciones_aprendidas", {"causa": "agujas"}, lambda t: '"ejemplo_id"' in t),
                ("recomendaciones_por_tema", {"tema": "senalizacion", "limite": 2}, lambda t: '"por_destinatario"' in t and '"ejemplos"' in t),
                ("comparar_paises", {"dimension": "causa", "paises": "ES,DE"}, lambda t: '"España"' in t and '"Alemania"' in t and '"pct"' in t)]
    lineas = [json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                          "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "test", "version": "0"}}}),
              json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
              json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})]
    lineas += [json.dumps({"jsonrpc": "2.0", "id": 10 + i, "method": "tools/call", "params": {"name": n, "arguments": a}})
               for i, (n, a, _) in enumerate(llamadas)]
    r = subprocess.run([sys.executable, str(pathlib.Path(__file__).resolve())], input="\n".join(lineas) + "\n",
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    resp = [json.loads(l) for l in r.stdout.splitlines() if l.strip().startswith("{")]
    por_id = {m.get("id"): m for m in resp if "id" in m}
    fallos = []

    def ok(cond, msg):
        print(("✓ " if cond else "✗ ") + msg)
        if not cond:
            fallos.append(msg)

    ok(por_id.get(1, {}).get("result", {}).get("serverInfo", {}).get("name") == "era-visor", "initialize → serverInfo")
    ok(len(por_id.get(2, {}).get("result", {}).get("tools", [])) == len(HERRAMIENTAS), f"tools/list → {len(HERRAMIENTAS)} herramientas")
    for i, (n, a, chequeo) in enumerate(llamadas):
        res = por_id.get(10 + i, {}).get("result", {})
        texto = res.get("content", [{}])[0].get("text", "")
        ok(not res.get("isError") and chequeo(texto), f"{n} {a} → contenido correcto ({len(texto)} chars)")
    if fallos or r.returncode != 0:
        print("STDERR:", (r.stderr or "")[:800])
        sys.exit(1)
    print("\nRESULTADO: MCP era-visor operativo ✅")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--test", action="store_true", help="autochequeo del protocolo (CI)")
    ns = ap.parse_args()
    if ns.test:
        test()
        return
    datos = Datos()
    print(f"MCP era-visor listo ({len(datos.regs)} registros) — escuchando en stdio", file=sys.stderr)
    for linea in sys.stdin:
        if linea.strip():
            atender(linea, datos)


if __name__ == "__main__":
    main()
