#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Localizador en cascada de accidentes ferroviarios por pk sobre la geometría real de la vía.

Subcomandos:
    descargar CZ   red railway=rail de OSM (Overpass, rotación de hosts, celdas ≤5°)
                   → data/erail/_vias/CZ.json (lista compacta de polilíneas [[lat,lng],...])
    pilot CZ        aplica la cascada a json/CZ/*.json; checkpoint por fichero (reanudable)
    medir CZ        métricas del piloto leídas desde disco

Cascada (función interpolar):
    1. pk + línea con dos extremos en la gacetilla → el pk se sitúa proporcionalmente entre los
       extremos sobre la traza real (camino en el grafo de vías OSM; si el grafo no conecta,
       recta + proyección a la polilínea más cercana ≤1,5 km) → metodo_geo via_pk_osm / via_pk_aprox.
    2. Sin pk pero con estación → el punto ya es la estación (no se toca).
    3. Sin extremos → sin_geo.

Dirección del pk: los informes no la explicitan. Con ancla (ubicacion.estacion resuelta en la
gacetilla) se elige la orientación que coloca el punto más cerca de la estación; sin ancla se
supone medido desde el segundo extremo (en la muestra CZ, 7 de 8 casos anclados lo apoyan).

No sobrescribe informes con metodo_geo estacion_osm.* ni via_pk* (España auditada / ya procesados).
"""
from __future__ import annotations

import bisect
import collections
import heapq
import json
import math
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))
from erail_europa import BBOX, Gacetilla, norm  # gacetilla y bboxes reutilizados

DIR_VIAS = RAIZ / "data" / "erail" / "_vias"
DIR_JSON = RAIZ / "json"

HOSTS_OVERPASS = [
    "https://overpass-api.de/api/interpreter",
    "https://lz4.overpass-api.de/api/interpreter",
    "https://overpass.openstreetmap.fr/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
]
UA_NAVEGADOR = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
RADIO_SNAP_KM = 1.5     # distancia máxima de proyección a la vía
RADIO_ANCLAJE_KM = 2.0  # una estación se considera junto a la vía si está a ≤2 km
TOLERANCIA_RECORTE = 1.25  # pk hasta 1,25× la vía se recorta al extremo (confianza baja)


# ---------------------------------------------------------------- geometría
def haversine_km(a, b):
    la1, la2 = math.radians(a[0]), math.radians(b[0])
    dy = (la2 - la1) * 6371.0
    dx = math.radians(b[1] - a[1]) * 6371.0 * math.cos((la1 + la2) / 2)
    return math.hypot(dx, dy)


def proyeccion_segmento(p, a, b):
    """Distancia mínima de p al segmento a–b (km) y punto proyectado. → (dist, punto, t)"""
    lat0 = p[0]
    cx = 6371.0 * math.cos(math.radians(lat0))
    px, py = math.radians(p[1]) * cx, math.radians(p[0]) * 6371.0
    ax, ay = math.radians(a[1]) * cx, math.radians(a[0]) * 6371.0
    bx, by = math.radians(b[1]) * cx, math.radians(b[0]) * 6371.0
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 <= 1e-12 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L2))
    qx, qy = ax + t * dx, ay + t * dy
    d = math.hypot(px - qx, py - qy)
    return d, [math.degrees(qy) / 6371.0,
               math.degrees(qx) / (6371.0 * math.cos(math.radians(lat0)))], t


def punto_en_puntos(puntos, arco):
    """Punto a `arco` km a lo largo de la polilínea `puntos`."""
    acum = 0.0
    for i in range(1, len(puntos)):
        d = haversine_km(puntos[i - 1], puntos[i])
        if acum + d >= arco:
            t = 0.0 if d == 0 else (arco - acum) / d
            return [puntos[i - 1][0] + (puntos[i][0] - puntos[i - 1][0]) * t,
                    puntos[i - 1][1] + (puntos[i][1] - puntos[i - 1][1]) * t]
        acum += d
    return list(puntos[-1])


# ---------------------------------------------------------------- red de vías (grafo)
class RedVias:
    """Red de polilíneas [[lat,lng],...]: grafo por extremos compartidos, proyección y ruteo."""

    def __init__(self, polilineas):
        self.polys = [p for p in polilineas if len(p) >= 2]
        self.largo, self.acum, self.bbox = [], [], []
        self.nodos, self.ady = {}, []
        self._cache_camino = {}
        for poly in self.polys:
            cx = 6371.0 * math.cos(math.radians(poly[0][0]))
            acum = [0.0]
            for i in range(1, len(poly)):
                dx = math.radians(poly[i][1] - poly[i - 1][1]) * cx
                dy = math.radians(poly[i][0] - poly[i - 1][0]) * 6371.0
                acum.append(acum[-1] + math.hypot(dx, dy))
            self.largo.append(acum[-1])
            self.acum.append(acum)
            lats = [p[0] for p in poly]
            lngs = [p[1] for p in poly]
            self.bbox.append((min(lats), max(lats), min(lngs), max(lngs)))
            self._nodo(self._clave(poly[0]))
            self._nodo(self._clave(poly[-1]))
        for idx, poly in enumerate(self.polys):
            n0 = self.nodos[self._clave(poly[0])]
            n1 = self.nodos[self._clave(poly[-1])]
            if n0 != n1:
                self.ady[n0].append((n1, idx))
                self.ady[n1].append((n0, idx))

    @staticmethod
    def _clave(p):
        return (round(p[0], 5), round(p[1], 5))

    def _nodo(self, clave):
        n = self.nodos.get(clave)
        if n is None:
            n = len(self.ady)
            self.nodos[clave] = n
            self.ady.append([])
        return n

    def nodo_de_punto(self, punto, radio=RADIO_ANCLAJE_KM):
        """Punto de la red más cercano a `punto` (≤radio km). → (idx, dist, punto, arco) o None."""
        mejor = None
        dlat = radio / 110.574
        dlng = radio / (111.320 * max(0.2, math.cos(math.radians(punto[0]))))
        for idx, (s, n, w, e) in enumerate(self.bbox):
            if not (s - dlat <= punto[0] <= n + dlat and w - dlng <= punto[1] <= e + dlng):
                continue
            poly, acum = self.polys[idx], self.acum[idx]
            for i in range(1, len(poly)):
                d, q, t = proyeccion_segmento(punto, poly[i - 1], poly[i])
                if mejor is None or d < mejor[1]:
                    mejor = (idx, d, q, acum[i - 1] + t * (acum[i] - acum[i - 1]))
        return mejor

    def proyeccion_cercana(self, punto, radio=RADIO_SNAP_KM):
        r = self.nodo_de_punto(punto, radio)
        return (r[1], r[2]) if r else (None, None)

    def punto_en_arco(self, idx, arco):
        poly, acum = self.polys[idx], self.acum[idx]
        arco = max(0.0, min(arco, self.largo[idx]))
        i = max(1, min(bisect.bisect_left(acum, arco), len(poly) - 1))
        a0, a1 = acum[i - 1], acum[i]
        t = 0.0 if a1 == a0 else (arco - a0) / (a1 - a0)
        return [poly[i - 1][0] + (poly[i][0] - poly[i - 1][0]) * t,
                poly[i - 1][1] + (poly[i][1] - poly[i - 1][1]) * t]

    def puntos_arco(self, idx, d0, d1):
        """Puntos de la polilínea idx desde el arco d0 hasta d1 (en cualquier sentido)."""
        acum = self.acum[idx]
        if d0 == d1:
            return [self.punto_en_arco(idx, d0)]
        inv = d1 < d0
        if inv:
            d0, d1 = d1, d0
        pts = [self.punto_en_arco(idx, d0)]
        for i in range(1, len(self.polys[idx]) - 1):
            if d0 < acum[i] < d1:
                pts.append(self.polys[idx][i])
        pts.append(self.punto_en_arco(idx, d1))
        return list(reversed(pts)) if inv else pts

    def _dijkstra(self, origen):
        dist = {origen: 0.0}
        prev = {}
        heap = [(0.0, origen)]
        ady, largo = self.ady, self.largo
        while heap:
            d, v = heapq.heappop(heap)
            if d > dist.get(v, float("inf")) + 1e-9:
                continue
            for (w, idx) in ady[v]:
                nd = d + largo[idx]
                if nd < dist.get(w, float("inf")) - 1e-9:
                    dist[w] = nd
                    prev[w] = (v, idx)
                    heapq.heappush(heap, (nd, w))
        return dist, prev

    def camino(self, ia, arco_a, ib, arco_b, sanity_D=None):
        """Ruta más corta en la red de (ia, arco_a) a (ib, arco_b). → {"largo", "puntos"} o None."""
        clave = (ia, ib, round(arco_a, 3), round(arco_b, 3))
        if clave in self._cache_camino:
            return self._cache_camino[clave]
        resultado = None
        pa, pb = self.polys[ia], self.polys[ib]
        if ia == ib:
            resultado = {"largo": abs(arco_b - arco_a), "puntos": self.puntos_arco(ia, arco_a, arco_b)}
        else:
            mejor = None
            for ea_n, ea_arco in ((self.nodos[self._clave(pa[0])], 0.0),
                                  (self.nodos[self._clave(pa[-1])], self.largo[ia])):
                dpa = abs(arco_a - ea_arco)
                dist, prev = self._dijkstra(ea_n)
                for eb_n, eb_arco in ((self.nodos[self._clave(pb[0])], 0.0),
                                      (self.nodos[self._clave(pb[-1])], self.largo[ib])):
                    if eb_n not in dist:
                        continue
                    total = dpa + dist[eb_n] + abs(arco_b - eb_arco)
                    if mejor is None or total < mejor[0]:
                        mejor = (total, ea_arco, eb_arco, prev, eb_n)
            if mejor:
                total, ea_arco, eb_arco, prev, eb_n = mejor
                pts = [self.punto_en_arco(ia, arco_a)]
                self._volcar(pts, self.puntos_arco(ia, arco_a, ea_arco))
                n = eb_n
                pasos = []
                while n in prev:
                    anterior, idx = prev[n]
                    pasos.append((anterior, idx))
                    n = anterior
                pasos.reverse()
                for (desde, idx) in pasos:
                    poly = self.polys[idx]
                    volcar = poly if desde == self.nodos[self._clave(poly[0])] else list(reversed(poly))
                    self._volcar(pts, volcar)
                self._volcar(pts, self.puntos_arco(ib, eb_arco, arco_b))
                resultado = {"largo": total, "puntos": pts}
        if resultado and sanity_D and resultado["largo"] > 2.5 * sanity_D:
            resultado = None  # rodeo implausible: los extremos no están en la misma línea
        self._cache_camino[clave] = resultado
        return resultado

    @staticmethod
    def _volcar(dest, src):
        for p in src:
            if dest and abs(dest[-1][0] - p[0]) < 1e-7 and abs(dest[-1][1] - p[1]) < 1e-7:
                continue
            dest.append(p)


# ---------------------------------------------------------------- descarga Overpass
def _overpass_post(host, consulta, timeout=100):
    cuerpo = urllib.parse.urlencode({"data": consulta}).encode()
    req = urllib.request.Request(host, data=cuerpo,
                                 headers={"User-Agent": UA_NAVEGADOR, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _celdas(w, s, e, n, paso_lon=1.0, paso_lat=2.6):
    """Rejilla ≤5° (aquí 1,0° de longitud para que ningún host se sature)."""
    out = []
    lat0 = s
    while lat0 < n - 1e-9:
        lat1 = min(lat0 + paso_lat, n)
        lon0 = w
        while lon0 < e - 1e-9:
            lon1 = min(lon0 + paso_lon, e)
            out.append((lon0, lat0, lon1, lat1))
            lon0 = lon1
        lat0 = lat1
    return out


def _vias_gacetilla(cc):
    """Respaldo si Overpass falla: une cada parada con su vecina más cercana (≤3,5 km)."""
    gaz = json.loads((RAIZ / "data" / "erail" / "_estaciones" / f"{cc}.json").read_text())
    sts = [(e["lat"], e["lng"]) for e in gaz
           if e.get("tipo") != "tram_stop" and e.get("lat") is not None]
    celdas = collections.defaultdict(list)
    PASO = 0.05
    for i, (la, ln) in enumerate(sts):
        celdas[(int(la / PASO), int(ln / PASO))].append(i)
    segs, vistos = [], set()
    for i, (la, ln) in enumerate(sts):
        cx, cy = int(la / PASO), int(ln / PASO)
        mejor = None
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for j in celdas.get((cx + dx, cy + dy), ()):
                    if j == i:
                        continue
                    d = haversine_km(sts[i], sts[j])
                    if d <= 3.5 and (mejor is None or d < mejor[0]):
                        mejor = (d, j)
        if mejor:
            k = tuple(sorted([tuple(sts[i]), tuple(sts[mejor[1]])]))
            if k not in vistos:
                vistos.add(k)
                segs.append([list(sts[i]), list(sts[mejor[1]])])
    return segs


def descargar(cc, intentos=6):
    """Red railway=rail del país → data/erail/_vias/<cc>.json (compacta, solo coordenadas).

    Reanudable: guarda un checkpoint ({cc}_raw_tmp.json, wid → polilínea) tras cada celda
    exitosa y reanuda de él si se relanza. Los 504 del host son transitorios (celda densa):
    se parte la celda o se reintenta, nunca se descarta el host por un 504.
    """
    w, s, e, n = BBOX[cc]
    DIR_VIAS.mkdir(parents=True, exist_ok=True)
    tmp_path = DIR_VIAS / f"{cc}_raw_tmp.json"
    vias = {}
    if tmp_path.exists():
        try:
            vias = {int(k): v for k, v in json.loads(tmp_path.read_text()).items()}
            print(f"reanudando desde checkpoint: {len(vias)} ways ya descargados", flush=True)
        except (json.JSONDecodeError, OSError):
            vias = {}
    meta_path = DIR_VIAS / f"{cc}_meta.json"
    if not tmp_path.exists() and meta_path.exists() and (DIR_VIAS / f"{cc}.json").exists():
        meta = json.loads(meta_path.read_text())
        if meta.get("fuente", "").startswith("overpass") and meta.get("ways"):
            print(f"ya descargado ({meta['ways']} ways, fuente={meta['fuente']}); nada que hacer", flush=True)
            return meta
    muertos = set()
    fallos = collections.Counter()
    usados = collections.Counter()
    exits = collections.Counter()
    consultas = 0

    def guardar_parcial():
        try:
            tmp_path.write_text(json.dumps(vias, separators=(",", ":")))
        except OSError as ex:
            print(f"  aviso: checkpoint no escrito: {ex}", flush=True)

    def pedir(celda, prof=0):
        nonlocal consultas
        lw, ls, le, ln = celda
        consulta = f'[out:json][timeout:180];way["railway"="rail"]({ls},{lw},{ln},{le});out geom;'
        for intento in range(intentos):
            consultas += 1
            vivos = [h for h in HOSTS_OVERPASS if h not in muertos]
            if vivos:
                host = vivos[intento % len(vivos)]
            else:  # todos descartados: se usa el host con más éxitos conocidos
                host = exits.most_common(1)[0][0] if exits else HOSTS_OVERPASS[-1]
            try:
                datos = _overpass_post(host, consulta)
                fallos[host] = 0
                usados[host] += 1
                exits[host] += 1
                nuevos = 0
                for el in datos.get("elements", []):
                    if el.get("type") != "way" or not el.get("geometry"):
                        continue
                    wid = el.get("id")
                    if wid in vias:
                        continue
                    pts = [[round(g["lat"], 5), round(g["lon"], 5)] for g in el["geometry"]]
                    comp = [pts[0]] + [pts[i] for i in range(1, len(pts)) if pts[i] != pts[i - 1]]
                    if len(comp) >= 2:
                        vias[wid] = comp
                        nuevos += 1
                print(f"  celda ({lw:.2f},{ls:.2f},{le:.2f},{ln:.2f}) vía {host.split('//')[1].split('/')[0]}:"
                      f" {nuevos} ways nuevos", flush=True)
                guardar_parcial()
                time.sleep(2)  # pausa entre celdas (cortesía con el host)
                return True
            except urllib.error.HTTPError as ex:
                if ex.code in (401, 403, 406):
                    muertos.add(host)
                    print(f"  {host}: HTTP {ex.code} → host descartado", flush=True)
                elif ex.code in (502, 503, 504):
                    # transitorio o celda densa: se parte si cabe; si no, se reintenta (nunca se
                    # descarta el host por un 5xx: suele ser saturación puntual del gateway)
                    if prof < 4 and (le - lw) > 0.45:
                        mid = (lw + le) / 2
                        print(f"  {host}: HTTP {ex.code} → celda densa, se parte en dos", flush=True)
                        ok1 = pedir((lw, ls, mid, ln), prof + 1)
                        ok2 = pedir((mid, ls, le, ln), prof + 1)
                        return ok1 and ok2
                    print(f"  {host}: HTTP {ex.code} (reintento {intento + 1}/{intentos})", flush=True)
                else:
                    fallos[host] += 1
                    if fallos[host] >= 2:
                        muertos.add(host)
                    print(f"  {host}: HTTP {ex.code}", flush=True)
            except (urllib.error.URLError, TimeoutError, OSError) as ex:
                fallos[host] += 1
                if fallos[host] >= 2:
                    muertos.add(host)
                print(f"  {host}: {type(ex).__name__} {str(ex)[:60]}", flush=True)
            time.sleep(6 * (intento + 1))
        return False

    t0 = time.time()
    ok = True
    for celda in _celdas(w, s, e, n):
        if not pedir(celda):
            ok = False
            print(f"  celda ({celda[0]:.2f},{celda[1]:.2f},{celda[2]:.2f},{celda[3]:.2f})"
                  f" FALLIDA tras {intentos} intentos", flush=True)
    if vias:
        fuente = "overpass_railway_rail" if ok else "overpass_railway_rail_parcial"
        polilineas = [vias[k] for k in sorted(vias)]
    else:
        fuente = "gacetilla_fallback"
        polilineas = _vias_gacetilla(cc)
        print("AVISO: Overpass falló en todas las celdas y todos los hosts;"
              " geometría de respaldo = paradas de la gacetilla unidas por cercanía", flush=True)
    texto = json.dumps(polilineas, ensure_ascii=False, separators=(",", ":"))
    (DIR_VIAS / f"{cc}.json").write_text(texto)
    meta = {"cc": cc, "fuente": fuente, "generado_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "ways": len(polilineas), "vertices": sum(len(p) for p in polilineas),
            "bytes": len(texto), "consultas_overpass": consultas, "hosts_usados": dict(usados),
            "bbox_wsen": [w, s, e, n]}
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=1))
    if fuente.startswith("overpass"):
        tmp_path.unlink(missing_ok=True)  # checkpoint ya volcado a CZ.json
    print(f"descargar {cc}: fuente={fuente} ways={meta['ways']} vertices={meta['vertices']}"
          f" {meta['bytes']/1e6:.1f} MB en {time.time()-t0:.0f}s → data/erail/_vias/{cc}.json", flush=True)
    return meta


# ---------------------------------------------------------------- gacetilla con abreviaturas
ABREVES = [
    (re.compile(r"\bhl\.?\s*n\.?\b", re.I), "hlavní nádraží"),
    (re.compile(r"\bžst\.?\b", re.I), "železniční stanice"),
    (re.compile(r"\bst\.?\s*hr\.?\b", re.I), "stanice hraniční"),
    (re.compile(r"\bzast\.?\b", re.I), "zastávka"),
]
DESCR = {"hlavni", "nadrazi", "stanice", "zastavka", "zast", "zeleznicni", "hranicni", "hl", "n", "st", "hr"}


def expandir(nombre):
    s = nombre or ""
    for rx, rep in ABREVES:
        s = rx.sub(rep, s)
    return s


def indexar_gacetilla(gaz):
    """Índice propio: nombre expandido + clave 'limpia' sin tokens descriptivos."""
    idx = {}
    for _toks, e in gaz.por_tokens:
        base = norm(expandir(e["nombre"]))
        if not base:
            continue
        idx.setdefault(" ".join(base), []).append(e)
        limpio = tuple(sorted(t for t in base if t not in DESCR))
        if limpio and len(limpio) < len(base):
            idx.setdefault("L|" + "|".join(limpio), []).append(e)
    return idx


def buscar_estacion(gaz, idx, nombre, texto=None):
    """Estación de la gacetilla con tolerancia a abreviaturas (hl. n., žst, zast.) y descriptores."""
    if not nombre or len(nombre.strip()) < 2:
        return None
    nombre = nombre.strip()
    variantes = [nombre]
    exp = expandir(nombre)
    if exp != nombre:
        variantes.append(exp)
    for v in variantes:
        toks = norm(v)
        if not toks:
            continue
        for clave in (" ".join(toks),):
            c = idx.get(clave)
            if c:
                if len(c) == 1:
                    return c[0]
                if len({(round(x["lat"], 2), round(x["lng"], 2)) for x in c}) == 1:
                    return c[0]
                e = gaz.elegir_entre(c, texto)
                if e:
                    return e
        limpio = tuple(sorted(t for t in toks if t not in DESCR))
        if limpio and len(limpio) < len(toks):
            c = idx.get("L|" + "|".join(limpio))
            if c:
                if len(c) == 1:
                    return c[0]
                if len({(round(x["lat"], 2), round(x["lng"], 2)) for x in c}) == 1:
                    return c[0]
                e = gaz.elegir_entre(c, texto)
                if e:
                    return e
    # subconjunto inverso: un nombre de la gacetilla contenido en el del informe;
    # gana el emparejamiento más largo (más tokens compartidos)
    toks_r = set()
    for v in variantes:
        toks_r |= set(norm(v))
    cands, vistos = [], set()
    for t, e in gaz.por_tokens:
        if t and t <= toks_r:
            k = (round(e["lat"], 2), round(e["lng"], 2), e["nombre"])
            if k not in vistos:
                vistos.add(k)
                cands.append((len(t), e))
    if not cands:
        return None
    maxl = max(l for l, _ in cands)
    cands = [e for l, e in cands if l == maxl]
    if len(cands) == 1:
        return cands[0]
    principales = [e for e in cands if e.get("tipo") == "station"]
    if len(principales) == 1:
        return principales[0]
    if len({(round(e["lat"], 2), round(e["lng"], 2)) for e in cands}) == 1:
        return cands[0]
    return None


# ---------------------------------------------------------------- parseo del informe
RE_TRANVIA = re.compile(r"tranv[ií]a|\btram\b|\bmetro\b|telef[ée]rico|funicular", re.I)
RE_CODIGO = re.compile(r"^(?:l[ií]nea|v[ií]a|tramo)\s+(?:n(?:[ºo°])?\.?\s*)?\d+[A-Za-z]?\s+", re.I)
RE_CODIGO_B = re.compile(r"^\d{2,3}[A-Z]\s+")


def parsear_pk(s):
    """'135,900' → 135.9; rangos '15,900–16,030' → punto medio."""
    if not s:
        return None
    matches = re.findall(r"(\d{1,4})\s*[,+.]\s*(\d{1,3})(?!\d)", str(s))
    if not matches:
        return None
    vals = [float(f"{a}.{b}") for a, b in matches]
    return sum(vals) / len(vals)


def limpiar_nombre(s):
    s = re.sub(r"^(?:las\s+estaciones\s+de\s+|la\s+estaci[oó]n\s+de\s+|estaci[oó]n\s+de\s+)",
               "", (s or "").strip(), flags=re.I)
    s = re.sub(r"\s+", " ", s.strip(" .,;:"))
    return s or None


def parsear_extremos(linea):
    """Dos extremos de la línea: 'tramo X – Y', 'entre X y Y' o primer/último guion largo."""
    if not linea:
        return None
    s = re.sub(r"\([^)]*\)", " ", linea)
    s = RE_CODIGO_B.sub("", s, count=1)
    s = RE_CODIGO.sub("", s, count=1)
    patrones = (
        re.compile(r"tramo\s+(?:en\s+)?(?:l[ií]nea\s+abierta\s+)?entre\s+(?:las\s+estaciones\s+de\s+)?"
                   r"(.+?)\s+y\s+(.+?)(?:\s*,|\s*$)", re.I),
        re.compile(r"entre\s+(?:las\s+estaciones\s+de\s+|los\s+|las\s+)?"
                   r"(.+?)\s+y\s+(.+?)(?:\s*,|\s*$)", re.I),
        re.compile(r"tramo\s+(.+?)\s+[–—]\s+(.+?)(?:\s*,|\s*$)", re.I),
    )
    for rx in patrones:
        m = rx.search(s)
        if m:
            a, b = limpiar_nombre(m.group(1)), limpiar_nombre(m.group(2))
            if a and b:
                return a, b
    partes = [p.strip() for p in re.split(r"\s+[–—]\s+|\s+-\s+", s) if p.strip()]
    if len(partes) >= 2:
        a, b = limpiar_nombre(partes[0]), limpiar_nombre(partes[-1])
        if a and b:
            return a, b
    return None


# ---------------------------------------------------------------- cascada
def interpolar(linea, pk, estaciones_pais, idx=None, red=None, estacion=None, texto=None,
               fuente_vias="overpass"):
    """Sitúa el pk de un informe sobre la vía. → dict(resuelto, lat, lng, metodo, confianza,
    nota, motivo). Ver docstring del módulo para la cascada y la dirección del pk."""
    out = {"resuelto": False, "lat": None, "lng": None, "metodo": None,
           "confianza": None, "nota": None, "motivo": None}
    if RE_TRANVIA.search(linea or ""):
        out["motivo"] = "linea_tranvria_metro"
        return out
    if pk is None:
        out["motivo"] = "sin_pk"  # sin pk pero con estación: el punto ya es la estación, no se toca
        return out
    ext = parsear_extremos(linea)
    if not ext:
        out["motivo"] = "sin_extremos"
        return out
    a = buscar_estacion(estaciones_pais, idx, ext[0], texto)
    b = buscar_estacion(estaciones_pais, idx, ext[1], texto)
    if not a or not b:
        out["motivo"] = "extremos_fuera_de_gacetilla"
        return out
    pa, pb = [a["lat"], a["lng"]], [b["lat"], b["lng"]]
    D = haversine_km(pa, pb)
    if D < 0.5:
        out["motivo"] = "extremos_degenerados"
        return out

    # ancla: la estación nominal del informe, si resuelve en la gacetilla
    ancla = None
    for parte in re.split(r"\s+[/]\s+|\s+[–—]\s+", estacion or ""):
        if len(parte.strip()) >= 3:
            ancla = buscar_estacion(estaciones_pais, idx, parte.strip(), texto)
            if ancla:
                break

    # ruta sobre la red OSM (si el pk es plausible para la recta extremos)
    ruta = None
    if red is not None:
        ia_info, ib_info = red.nodo_de_punto(pa), red.nodo_de_punto(pb)
        if ia_info and ib_info and pk <= 2.6 * D + 5.0:
            ruta = red.camino(ia_info[0], ia_info[3], ib_info[0], ib_info[3], sanity_D=D)
    D_via = ruta["largo"] if ruta else D

    recortado = False
    if pk > D_via:
        if pk <= TOLERANCIA_RECORTE * D_via:
            pk, recortado = D_via, True
        else:
            out["motivo"] = "pk_fuera_de_rango"
            return out
    frac = pk / D_via if D_via > 0.05 else 0.0

    def punto_desde(origen):
        if ruta:
            arco = frac * D_via if origen == "A" else (1.0 - frac) * D_via
            return punto_en_puntos(ruta["puntos"], arco)
        t = frac if origen == "A" else 1.0 - frac
        return [pa[0] + (pb[0] - pa[0]) * t, pa[1] + (pb[1] - pa[1]) * t]

    if ancla:
        pA, pB = punto_desde("A"), punto_desde("B")
        dA = haversine_km(pA, [ancla["lat"], ancla["lng"]])
        dB = haversine_km(pB, [ancla["lat"], ancla["lng"]])
        if dA <= dB:
            punto, dir_uso, d_ancla = pA, "A (primer extremo)", dA
        else:
            punto, dir_uso, d_ancla = pB, "B (segundo extremo)", dB
    else:
        punto, dir_uso, d_ancla = punto_desde("B"), "B supuesta (segundo extremo)", None

    # sin ruta OSM: proyección a la polilínea más cercana (≤1,5 km) o aproximado
    metodo, snap = "via_pk_osm", None
    if red is not None:
        d_snap, p_snap = red.proyeccion_cercana(punto, RADIO_SNAP_KM)
        if d_snap is not None and d_snap <= RADIO_SNAP_KM:
            punto, snap = p_snap, d_snap
        else:
            metodo = "via_pk_aprox"
    else:
        metodo = "via_pk_aprox"

    if ancla:
        if d_ancla <= 3.0:
            confianza = "alta"
        elif d_ancla <= 10.0:
            confianza = "baja"
        else:
            out["motivo"] = "ancla_inconsistente"  # el pk apunta a 10+ km de la estación nominal
            return out
    elif metodo == "via_pk_osm" and not recortado and 0.05 <= frac <= 0.95:
        confianza = "media"
    else:
        confianza = "baja"
    if fuente_vias == "gacetilla_fallback" and confianza == "alta":
        confianza = "media"  # geometría de respaldo: no es vía OSM real

    nota = (f"pk {pk:g} km en la línea {ext[0]}–{ext[1]} ({D_via:.1f} km de vía);"
            f" dirección {dir_uso}"
            + (f"; ancla {ancla['nombre']} a {d_ancla:.1f} km" if ancla else "; sin ancla")
            + ("; pk recortado al extremo" if recortado else "")
            + (f"; proyección a la vía a {snap:.2f} km" if snap is not None else ""))
    if fuente_vias == "gacetilla_fallback":
        nota += "; geometría de respaldo: paradas de la gacetilla (Overpass no disponible)"
    out.update(resuelto=True, lat=round(punto[0], 5), lng=round(punto[1], 5),
               metodo=metodo, confianza=confianza, nota=nota)
    return out


# ---------------------------------------------------------------- piloto y métricas
def pilot(cc):
    gaz_path = RAIZ / "data" / "erail" / "_estaciones" / f"{cc}.json"
    if not gaz_path.exists():
        sys.exit(f"No existe la gacetilla {gaz_path}")
    gaz = Gacetilla(cc)
    idx = indexar_gacetilla(gaz)
    vias_path = DIR_VIAS / f"{cc}.json"
    if not vias_path.exists():
        print(f"No hay geometría de vías en {vias_path}; descargando…", flush=True)
        meta = descargar(cc)
    else:
        meta_path = DIR_VIAS / f"{cc}_meta.json"
        meta = json.loads(meta_path.read_text()) if meta_path.exists() else {"fuente": "desconocida"}
    import gzip
    red = RedVias(json.loads(gzip.open(str(vias_path) + ".gz", "rt").read() if not vias_path.exists() else vias_path.read_text()))
    fuente = meta.get("fuente", "desconocida")
    print(f"red de vías: {len(red.polys)} polilíneas, {len(red.nodos)} nodos, fuente={fuente}", flush=True)

    archivos = sorted((DIR_JSON / cc).glob("*.json"))
    stats = collections.Counter()
    resueltos = []
    for f in archivos:
        try:
            d = json.loads(f.read_text())
        except json.JSONDecodeError:
            stats["json_roto"] += 1
            continue
        m = d.get("metodo_geo") or ""
        if m.startswith("estacion_osm") or m.startswith("via_pk"):
            stats["ya_resueltos_antes"] += 1  # España auditada / ya procesados: no se tocan
            continue
        u = d.get("ubicacion") or {}
        pk = parsear_pk(u.get("pk"))
        if m == "linea_entre" and pk is None:
            stats["linea_entre_sin_pk_no_tocado"] += 1
            continue
        if m not in ("sin_geo", "linea_entre"):
            stats[f"otros_metodos:{m or 'sin_clave'}"] += 1
            continue
        stats["objetivo"] += 1
        res = interpolar(u.get("linea"), pk, gaz, idx=idx, red=red,
                         estacion=u.get("estacion"), texto=u.get("texto"), fuente_vias=fuente)
        if res["resuelto"]:
            d["lat"], d["lng"] = res["lat"], res["lng"]
            d["metodo_geo"] = res["metodo"]
            d["geo_confianza"] = res["confianza"]
            d["geo_nota"] = res["nota"]
            f.write_text(json.dumps(d, ensure_ascii=False, indent=1, sort_keys=True))  # checkpoint
            stats[f"resuelto_{res['metodo']}_{res['confianza']}"] += 1
            resueltos.append({"id": d.get("id"), "metodo": res["metodo"],
                              "confianza": res["confianza"], "lat": res["lat"],
                              "lng": res["lng"], "nota": res["nota"]})
        else:
            stats[f"sin_geo:{res['motivo']}"] += 1

    print(f"\n=== pilot {cc} ===", flush=True)
    for k in sorted(stats):
        print(f"  {k}: {stats[k]}", flush=True)
    DIR_VIAS.mkdir(parents=True, exist_ok=True)
    (DIR_VIAS / f"pilot_{cc}.json").write_text(json.dumps(
        {"cc": cc, "fuente_vias": fuente, "stats": dict(stats), "resueltos": resueltos},
        ensure_ascii=False, indent=1))
    print(f"resumen → data/erail/_vias/pilot_{cc}.json", flush=True)


def medir(cc):
    archivos = sorted((DIR_JSON / cc).glob("*.json"))
    por_metodo, por_conf = collections.Counter(), collections.Counter()
    for f in archivos:
        d = json.loads(f.read_text())
        m = d.get("metodo_geo") or "sin_clave"
        por_metodo[m] += 1
        if m.startswith("via_pk"):
            por_conf[(m, d.get("geo_confianza") or "?")] += 1
    print(f"=== medir {cc} ({len(archivos)} informes) ===")
    for k, v in por_metodo.most_common():
        print(f"  {k}: {v}")
    print("  confianza via_pk:")
    for (m, c), v in sorted(por_conf.items()):
        print(f"    {m}/{c}: {v}")
    pilot_path = DIR_VIAS / f"pilot_{cc}.json"
    if pilot_path.exists():
        print("  resumen del pilot guardado:")
        for k, v in json.loads(pilot_path.read_text())["stats"].items():
            print(f"    {k}: {v}")


def main(argv):
    if len(argv) < 2 or argv[1] not in ("descargar", "pilot", "medir"):
        print(__doc__)
        return 2
    cc = (argv[2] if len(argv) > 2 else "CZ").upper()
    {"descargar": descargar, "pilot": pilot, "medir": medir}[argv[1]](cc)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))