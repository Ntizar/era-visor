// MCP remoto «ERA — accidentes ferroviarios europeos» (Cloudflare Worker, sin servidor propio).
// Protocolo: MCP Streamable HTTP, sin estado. Datos: data/db/mcp.json publicado en GitHub Pages
// (se regenera con `python scripts/erail_europa.py publicar`), cacheado 1 h en la edge.
// Las mismas 12 herramientas que scripts/mcp-era-visor.py (versión local stdio), sin Python.

const DATOS = 'https://ntizar.github.io/era-visor/data/db/mcp.json';
const REPO = 'https://github.com/Ntizar/era-visor/blob/main/';
const CAUSA_ES = { factor_humano: 'Factor humano', via: 'Vía y estructura', agujas: 'Agujas y desvíos',
  material_rodante: 'Material rodante', senalizacion: 'Señalización', terceros: 'Terceros', paso_a_nivel: 'Paso a nivel',
  carga: 'Carga', meteo: 'Meteorología', mantenimiento: 'Mantenimiento', gestion: 'Gestión',
  suicidio: 'Comportamiento intencionado', catenaria: 'Catenaria', otro: 'Otro', sin_causa: 'Sin causa' };
const PAIS_ES = { AT: 'Austria', BE: 'Bélgica', BG: 'Bulgaria', CH: 'Suiza', CZ: 'Chequia', DE: 'Alemania', DK: 'Dinamarca',
  EE: 'Estonia', EL: 'Grecia', ES: 'España', FI: 'Finlandia', FR: 'Francia', GB: 'Reino Unido', HR: 'Croacia', HU: 'Hungría',
  IE: 'Irlanda', IT: 'Italia', LT: 'Lituania', LU: 'Luxemburgo', LV: 'Letonia', NL: 'Países Bajos', NO: 'Noruega',
  PL: 'Polonia', PT: 'Portugal', RO: 'Rumanía', RS: 'Serbia', SE: 'Suecia', SI: 'Eslovenia', SK: 'Eslovaquia' };
const FUENTE = 'eRAIL (Excel 02.12.2026) + informes en castellano estructurados y normalizados con qwen4';
const NOTA_CAUSA = 'causa: taxonomía propia de 15 códigos asignada por modelo a partir del texto del informe';
const TEMAS = ['via', 'agujas', 'material_rodante', 'senalizacion', 'factor_humano', 'formacion', 'procedimientos', 'velocidad',
  'paso_a_nivel', 'carga', 'meteo', 'mantenimiento', 'gestion', 'comunicacion', 'diseno', 'catenaria', 'otro'];

// ------------------------------------------------------------------ datos
async function cargar(ctx) {
  const c = caches.default;
  const req = new Request(DATOS);
  let res = await c.match(req);
  if (!res || !res.ok) {
    res = await fetch(DATOS, { cf: { cacheTtl: 3600, cacheEverything: true } });
    if (!res.ok) throw new Error('no se pudo descargar mcp.json (' + res.status + ')');
    ctx.waitUntil(c.put(req, res.clone()));
  }
  return (await res.json()).registros;
}
const norm = (s) => (s || '').normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
const filtrar = (regs, a) => {
  const pais = (a.pais || '').toUpperCase(), nd = norm(a.texto);
  return regs.filter((r) =>
    (!pais || r.pais === pais) &&
    (a.anio == null || r.anio === +a.anio) &&
    (a.anio_desde == null || (r.anio || 0) >= +a.anio_desde) &&
    (a.anio_hasta == null || (r.anio || 0) <= +a.anio_hasta) &&
    (!a.tipo || r.tipo === a.tipo) &&
    (!a.causa || r.causa === a.causa) &&
    (!a.solo_con_coordenadas || r.lat) &&
    (a.fallecidos_min == null || (r.fallecidos || 0) >= +a.fallecidos_min) &&
    (!nd || norm(r.titulo + ' ' + r.estacion + ' ' + r.resumen).includes(nd)));
};
const contador = (vals, top) => {
  const c = {};
  for (const v of vals.flat()) if (v) c[v] = (c[v] || 0) + 1;
  const items = Object.entries(c).sort((x, y) => y[1] - x[1]);
  return top ? items.slice(0, top) : items;
};
const totales = (regs) => {
  const con = regs.filter((r) => r.lat).length;
  return { registros: regs.length, fallecidos: regs.reduce((s, r) => s + (r.fallecidos || 0), 0),
    heridos_graves: regs.reduce((s, r) => s + (r.heridos_graves || 0), 0),
    recomendaciones: regs.reduce((s, r) => s + (r.n_recomendaciones || 0), 0),
    con_coordenadas: con, pct_coordenadas: regs.length ? +(con / regs.length * 100).toFixed(1) : null };
};
const conCausa = (regs) => regs.filter((r) => r.causa && r.causa !== 'sin_causa' && r.causa !== 'otro');
const fuente = (regs) => ({ analizados: regs.length, fuente: FUENTE, nota_causa: NOTA_CAUSA });
const ficha = (r) => ({ id: r.id, pais: PAIS_ES[r.pais] || r.pais, fecha: r.fecha, tipo: r.tipo, titulo: r.titulo,
  estacion: r.estacion, lat: r.lat, lng: r.lng, fallecidos: r.fallecidos, heridos_graves: r.heridos_graves,
  causa: r.causa ? CAUSA_ES[r.causa] || r.causa : null, sistemicas: (r.sistemicas || []).map((c) => CAUSA_ES[c] || c),
  leccion: r.leccion, resumen: r.resumen,
  recomendaciones: (r.recomendaciones || []).map((x) => `[${x.tema} → ${x.destinatario}] ${x.resumen}`),
  informe_es: r.md_es ? REPO + r.md_es : null });

// ------------------------------------------------------------------ herramientas
const H = {
  estado: (regs) => ({
    registros: regs.length, paises: Object.keys(PAIS_ES).length, con_coordenadas: regs.filter((r) => r.lat).length,
    con_causa_normalizada: regs.filter((r) => r.causa).length, con_recomendaciones_etiquetadas: regs.filter((r) => r.recomendaciones.length).length,
    anio_min: Math.min(...regs.map((r) => r.anio || 9999)), anio_max: Math.max(...regs.map((r) => r.anio || 0)),
    fuente: FUENTE, visor: 'https://ntizar.github.io/era-visor/',
    como_empezar: 'Usa `por_que_ocurren` con un país (ES, DE, CZ…) o `comparar_paises`; para casos concretos, `incidentes_similares` o `buscar_informes`.' }),
  tipos: () => ({ paises: PAIS_ES, causas: CAUSA_ES, temas_recomendacion: TEMAS,
    tipos_de_suceso: contador(regs0().map((r) => r.tipo)) }),
  estadisticas: (regs, a) => {
    const sel = filtrar(regs, a), por = a.agrupar_por || 'pais';
    const g = {};
    for (const r of sel) {
      const k = por === 'pais' ? PAIS_ES[r.pais] || r.pais : por === 'causa' ? CAUSA_ES[r.causa] || 'sin clasificar' : String(r[por] ?? '');
      (g[k] = g[k] || []).push(r);
    }
    return { agrupado_por: por, total: totales(sel),
      grupos: Object.entries(g).sort((x, y) => y[1].length - x[1].length).map(([k, v]) => ({ grupo: k, ...totales(v) })) };
  },
  por_que_ocurren: (regs, a) => {
    const sel = filtrar(conCausa(regs), a), n = sel.length, fal = {};
    for (const r of sel) fal[r.causa] = (fal[r.causa] || 0) + (r.fallecidos || 0);
    const porTipo = {};
    for (const [t] of contador(sel.map((r) => r.tipo), 6)) porTipo[t] = contador(sel.filter((r) => r.tipo === t).map((r) => CAUSA_ES[r.causa]), 3);
    return { ...fuente(sel),
      causa_directa: contador(sel.map((r) => r.causa)).map(([k, v]) => ({ codigo: k, nombre: CAUSA_ES[k] || k, incidentes: v, pct: n ? +(v / n * 100).toFixed(1) : null, fallecidos: fal[k] || 0 })),
      causas_sistemicas: contador(sel.map((r) => r.sistemicas), 8).map(([k, v]) => ({ codigo: k, nombre: CAUSA_ES[k] || k, incidentes: v })),
      lecciones_mas_repetidas: contador(sel.map((r) => r.leccion), 8).map(([k, v]) => ({ leccion: k, veces: v })),
      por_tipo_de_suceso: porTipo };
  },
  incidentes_similares: (regs, a) => {
    const sel = filtrar(conCausa(regs), a).sort((x, y) => (y.fallecidos - x.fallecidos) || String(y.fecha).localeCompare(String(x.fecha)));
    return { ...fuente(sel), ejemplos: sel.slice(0, Math.min(a.limite || 10, 30)).map(ficha) };
  },
  lecciones_aprendidas: (regs, a) => {
    let sel = filtrar(conCausa(regs), a);
    if (a.tema_recomendacion) sel = sel.filter((r) => r.recomendaciones.some((x) => x.tema === a.tema_recomendacion));
    const c = {};
    for (const r of sel) if (r.leccion) {
      const e = (c[r.leccion] = c[r.leccion] || { veces: 0, paises: new Set(), ejemplo_id: r.id });
      e.veces++; e.paises.add(PAIS_ES[r.pais] || r.pais); e.ejemplo_id = r.id;
    }
    return { ...fuente(sel), lecciones: Object.entries(c).sort((x, y) => y[1].veces - x[1].veces).slice(0, a.limite || 15)
      .map(([leccion, e]) => ({ leccion, veces: e.veces, paises: [...e.paises], ejemplo_id: e.ejemplo_id })) };
  },
  recomendaciones_por_tema: (regs, a) => {
    let sel = filtrar(conCausa(regs), a);
    const temas = {}, dest = {}, paises = {}, ej = [];
    for (const r of sel) for (const x of r.recomendaciones) {
      if (a.tema && x.tema !== a.tema) continue;
      temas[x.tema] = (temas[x.tema] || 0) + 1; dest[x.destinatario] = (dest[x.destinatario] || 0) + 1;
      const p = (paises[x.tema] = paises[x.tema] || {}); p[PAIS_ES[r.pais] || r.pais] = (p[PAIS_ES[r.pais] || r.pais] || 0) + 1;
      ej.push({ tema: x.tema, destinatario: x.destinatario, resumen: x.resumen, causa: CAUSA_ES[r.causa] || r.causa, pais: PAIS_ES[r.pais] || r.pais, id: r.id });
    }
    return { ...fuente(sel), total_recomendaciones: Object.values(temas).reduce((s, v) => s + v, 0),
      por_tema: Object.entries(temas).sort((x, y) => y[1] - x[1]), por_destinatario: Object.entries(dest).sort((x, y) => y[1] - x[1]),
      paises_por_tema: Object.fromEntries(Object.entries(paises).map(([t, p]) => [t, Object.entries(p).sort((x, y) => y[1] - x[1]).slice(0, 6)])),
      ejemplos: ej.slice(0, a.limite || 10) };
  },
  comparar_paises: (regs, a) => {
    const dim = a.dimension || 'causa', ps = a.paises ? a.paises.split(',').map((p) => p.trim().toUpperCase()) : null;
    const sel = conCausa(regs).filter((r) => (a.anio_desde == null || r.anio >= +a.anio_desde) && (a.anio_hasta == null || r.anio <= +a.anio_hasta) && (!ps || ps.includes(r.pais)));
    const cats = contador(sel.map((r) => dim === 'causa' ? r.causa : dim === 'sistemica' ? r.sistemicas : r.recomendaciones.map((x) => x.tema)), a.top || 8).map(([k]) => k);
    const porPais = {};
    for (const r of sel) (porPais[r.pais] = porPais[r.pais] || []).push(r);
    const tabla = {};
    for (const [pais, rs] of Object.entries(porPais).sort((x, y) => y[1].length - x[1].length).slice(0, a.max_paises || 15)) {
      const fila = { incidentes: rs.length, fallecidos: rs.reduce((s, r) => s + (r.fallecidos || 0), 0) };
      for (const k of cats) {
        const v = rs.filter((r) => dim === 'causa' ? r.causa === k : dim === 'sistemica' ? r.sistemicas.includes(k) : r.recomendaciones.some((x) => x.tema === k)).length;
        fila[dim === 'tema' ? k : CAUSA_ES[k] || k] = { n: v, pct: rs.length ? +(v / rs.length * 100).toFixed(1) : null };
      }
      tabla[PAIS_ES[pais] || pais] = fila;
    }
    return { dimension: dim, categorias: cats.map((k) => dim === 'tema' ? k : CAUSA_ES[k] || k), orden: 'países por nº de incidentes analizados', tabla, ...fuente(sel) };
  },
  buscar_informes: (regs, a) => {
    const sel = filtrar(regs, a).sort((x, y) => String(y.fecha || '').localeCompare(String(x.fecha || '')));
    return { total: sel.length, ...fuente(sel), informes: sel.slice(0, a.limite || 20).map((r) => ({ id: r.id, pais: PAIS_ES[r.pais] || r.pais, fecha: r.fecha, tipo: r.tipo, titulo: r.titulo, estacion: r.estacion, fallecidos: r.fallecidos, causa: r.causa ? CAUSA_ES[r.causa] : null })) };
  },
  informe: (regs, a) => {
    const r = regs.find((x) => x.id.toLowerCase() === String(a.id || '').toLowerCase());
    if (!r) throw new Error('id no encontrado: ' + a.id);
    return { ...ficha(r), visor: 'https://ntizar.github.io/era-visor/?id=' + encodeURIComponent(r.id) };
  },
  cercanos: (regs, a) => {
    const R = 6371, rad = +(a.radio_km || 10), la = (+a.lat) * Math.PI / 180, lo = (+a.lng) * Math.PI / 180;
    const sel = regs.filter((r) => r.lat).map((r) => {
      const d = R * Math.acos(Math.sin(la) * Math.sin(r.lat * Math.PI / 180) + Math.cos(la) * Math.cos(r.lat * Math.PI / 180) * Math.cos(lo - r.lng * Math.PI / 180));
      return { r, d };
    }).filter((x) => x.d <= rad).sort((x, y) => x.d - y.d);
    return { centro: { lat: +a.lat, lng: +a.lng, radio_km: rad }, total: sel.length,
      informes: sel.slice(0, a.limite || 20).map(({ r, d }) => ({ distancia_km: +d.toFixed(1), ...ficha(r) })) };
  },
};
let _regs = null;
const regs0 = () => _regs || [];

const LISTA = [
  { name: 'estado', description: 'Qué contiene la base (registros, países, años, cobertura) y cómo empezar.', inputSchema: { type: 'object', properties: {} } },
  { name: 'tipos', description: 'Valores admisibles de los filtros: países, tipos de suceso, causas y temas de recomendación.', inputSchema: { type: 'object', properties: {} } },
  { name: 'por_que_ocurren', description: 'POR QUÉ ocurren los accidentes: causas directas (nº, %, fallecidos), causas sistémicas, lecciones más repetidas y causa dominante por tipo de suceso. Responde a «¿por qué descarrilan los trenes en Alemania?».', inputSchema: F({ tema_recomendacion: S }) },
  { name: 'incidentes_similares', description: 'Casos reales con una misma causa (y tipo/país si se piden), por gravedad, con lección y recomendaciones. Responde a «dame ejemplos de choques en pasos a nivel y qué se recomendó».', inputSchema: F({ limite: N('Máx. 30 (por defecto 10)') }) },
  { name: 'lecciones_aprendidas', description: 'Lecciones aprendidas que más se repiten (veces, países, informe de ejemplo), filtrables por causa, tema, país y años.', inputSchema: F({ tema_recomendacion: S, limite: N() }) },
  { name: 'recomendaciones_por_tema', description: 'Mejoras propuestas: total, por tema y destinatario, países que más las emiten y ejemplos. Responde a «qué recomiendan sobre señalización y a quién».', inputSchema: F({ tema: S, limite: N() }) },
  { name: 'comparar_paises', description: 'Tabla países × categorías (causa | sistemica | tema) con nº y % dentro de cada país. Responde a «¿España tiene más accidentes por factor humano que la media europea?».', inputSchema: { type: 'object', properties: { dimension: { type: 'string', enum: ['causa', 'sistemica', 'tema'] }, paises: { type: 'string', description: 'Códigos separados por comas, ej. ES,DE,FR' }, anio_desde: N(), anio_hasta: N(), top: N(), max_paises: N() } } },
  { name: 'buscar_informes', description: 'Busca informes por texto (título, estación, resumen) y filtros; devuelve lista con id, fecha, título y causa.', inputSchema: F({ texto: S, solo_con_coordenadas: { type: 'boolean' }, fallecidos_min: N(), limite: N() }) },
  { name: 'informe', description: 'Ficha completa de un informe por su id: resumen, causa, sistémicas, lección, recomendaciones y enlace al informe en castellano.', inputSchema: { type: 'object', properties: { id: S }, required: ['id'] } },
  { name: 'cercanos', description: 'Investigaciones situadas a menos de X km de un punto (lat, lng), ordenadas por distancia.', inputSchema: { type: 'object', properties: { lat: N(), lng: N(), radio_km: N(), limite: N() }, required: ['lat', 'lng'] } },
  { name: 'estadisticas', description: 'Agrega los registros por pais, anio, tipo o causa (conteo, fallecidos, heridos graves, recomendaciones).', inputSchema: F({ agrupar_por: { type: 'string', enum: ['pais', 'anio', 'tipo', 'causa'] } }) },
];
function S(d) { return { type: 'string', description: d }; }
function N(d) { return { type: 'integer', description: d }; }
function F(extra) {
  return { type: 'object', properties: { pais: S('Código ISO (ES, DE, CZ, FR, GB…); ver `tipos`'), anio: N(), anio_desde: N(), anio_hasta: N(),
    tipo: S('Tipo de suceso; ver `tipos`'), causa: S('Código de causa: ' + Object.keys(CAUSA_ES).join(', ')), ...extra } };
}

// ------------------------------------------------------------------ JSON-RPC sobre HTTP
export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    const hdr = { 'Content-Type': 'application/json; charset=utf-8', 'Access-Control-Allow-Origin': '*',
      'Access-Control-Allow-Methods': 'GET, POST, OPTIONS', 'Access-Control-Allow-Headers': 'Content-Type, Accept, MCP-Protocol-Version, Authorization' };
    if (request.method === 'OPTIONS') return new Response(null, { status: 204, headers: hdr });
    if (url.pathname === '/health') {
      try { const n = (await cargar(ctx)).length; return Response.json({ ok: true, registros: n }, { headers: hdr }); }
      catch (e) { return Response.json({ ok: false, error: String(e) }, { status: 503, headers: hdr }); }
    }
    if (url.pathname !== '/mcp') return new Response('MCP ERA: usa POST /mcp (Streamable HTTP). Documentación en ' + REPO + 'docs/MCP-COMPAÑEROS.md', { status: 404, headers: hdr });
    if (request.method !== 'POST') return new Response('MCP «ERA — accidentes ferroviarios europeos». Conecta este URL como servidor MCP remoto (Streamable HTTP, sin autenticación).', { status: 405, headers: { ...hdr, Allow: 'POST' } });

    let msg;
    try { msg = await request.json(); } catch { return new Response(JSON.stringify(jsonRpc(null, null, -32700, 'JSON no válido')), { status: 400, headers: hdr }); }
    const respuestas = (await Promise.all((Array.isArray(msg) ? msg : [msg]).map((m) => manejar(m, ctx)))).filter((x) => x !== null);
    if (!respuestas.length) return new Response(null, { status: 202, headers: hdr });
    const cuerpo = Array.isArray(msg) ? respuestas : respuestas[0];
    return new Response(JSON.stringify(cuerpo), { headers: { ...hdr, 'MCP-Protocol-Version': request.headers.get('MCP-Protocol-Version') || '2025-06-18' } });
  },
};

function jsonRpc(id, result, code, message) { return result !== undefined ? { jsonrpc: '2.0', id, result } : { jsonrpc: '2.0', id, error: { code, message } }; }

async function manejar(m, ctx) {
  const { id, method, params } = m || {};
  if (!method) return jsonRpc(id ?? null, undefined, -32600, 'Petición no válida');
  if (method.startsWith('notifications/')) return null; // sin estado: no hay nada que inicializar
  if (method === 'initialize') return jsonRpc(id, { protocolVersion: params?.protocolVersion || '2025-06-18',
    capabilities: { tools: { listChanged: false } }, serverInfo: { name: 'era-visor', version: '2.0.0' },
    instructions: 'Base de investigaciones de accidentes ferroviarios europeos (eRAIL, ' + Object.keys(PAIS_ES).length + ' países) con causas, lecciones y recomendaciones normalizadas. Empieza por `por_que_ocurren` o `comparar_paises`; cita siempre el id del informe al afirmar un caso.' });
  if (method === 'ping') return jsonRpc(id, {});
  if (method === 'tools/list') return jsonRpc(id, { tools: LISTA });
  if (method === 'tools/call') {
    const h = LISTA.find((t) => t.name === params?.name);
    if (!h) return jsonRpc(id, undefined, -32602, 'herramienta desconocida: ' + params?.name);
    try {
      _regs = await cargar(ctx);
      const out = H[h.name](_regs, params.arguments || {});
      return jsonRpc(id, { content: [{ type: 'text', text: JSON.stringify(out) }], structuredContent: out, isError: false });
    } catch (e) { return jsonRpc(id, { content: [{ type: 'text', text: 'Error: ' + e }], isError: true }); }
  }
  return jsonRpc(id, undefined, -32601, 'método no soportado: ' + method);
}
