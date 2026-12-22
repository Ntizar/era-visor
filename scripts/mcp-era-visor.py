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
                ("cercanos", {"lat": 49.36, "lng": 14.58, "radio_km": 20}, lambda t: "CZ-10784" in t)]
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
