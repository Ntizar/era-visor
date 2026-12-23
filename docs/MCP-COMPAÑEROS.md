# Habla con los datos: MCP de accidentes ferroviarios europeos

Un servidor **MCP** (Model Context Protocol) que conecta cualquier asistente con IA —Claude Desktop, ChatGPT, Cursor, Hermes, Copilot— a las 6.318 investigaciones de accidentes ferroviarios de eRAIL (29 países, informes en castellano), con **causas normalizadas, lecciones aprendidas y recomendaciones etiquetadas** por tema y destinatario.

El asistente es el que conversa; el MCP le da datos reales y citables (cada caso lleva su `id`). No hay ninguna cifra inventada por el modelo: todo sale de `data/db/`.

## Qué se puede preguntar

| Pregunta | Herramienta que usa el asistente |
|---|---|
| «¿Por qué descarrilan los trenes en Alemania?» | `por_que_ocurren` (causa directa con %, sistémicas, lecciones) |
| «¿España tiene más accidentes por factor humano que la media europea?» | `comparar_paises` (tabla país × causa en %) |
| «Dime casos de choques en pasos a nivel y qué se recomendó» | `incidentes_similares` |
| «Qué se ha aprendido de las roturas de carril» | `lecciones_aprendidas` |
| «Qué recomiendan los investigadores sobre señalización y a quién» | `recomendaciones_por_tema` |
| «Accidentes cerca de Lyon en los últimos 5 años» | `cercanos` |
| «Infografía: accidentes por país y año» | `estadisticas` |
| «Explícame el informe CZ-10784» | `informe` (con enlace al informe en castellano) |

## Cómo conectarlo

### Opción A — remoto, sin instalar nada (recomendada para compañeros)

El Worker (`mcp-http/worker.js`) está programado y probado en local; falta publicarlo (requiere un token de Cloudflare con permiso *Workers Scripts: Edit*). Una vez publicado, la URL será `https://era-visor-mcp.<cuenta>.workers.dev/mcp` (Streamable HTTP, solo lectura, sin clave). Hasta entonces, usa la opción B.

- **Claude Desktop / Claude web**: Conectores → «Añadir conector personalizado» → pegar la URL.
- **ChatGPT**: Ajustes → Conectores → Crear → pegar la URL como «Servidor MCP» (sin autenticación).
- **Cursor / Claude Code / Windsurf**: `mcp add --transport http era https://…/mcp`.
- **Hermes**: `hermes mcp add --transport http era-visor-remoto https://…/mcp`.

### Opción B — local, con el repo (misma lógica en Python, stdio)

```bash
git clone https://github.com/Ntizar/era-visor && cd era-visor
python3 scripts/mcp-era-visor.py --test          # 11 comprobaciones, debe terminar en «operativo ✅»
claude mcp add era-visor -- python3 "$PWD/scripts/mcp-era-visor.py"
```

Lee `data/db/erail.json` + `erail-detalle.json` directamente; no necesita red.

## Qué hay detrás de cada respuesta

- **Fuente**: Excel oficial de eRAIL (02.12.2026, 4.139 investigaciones) + 2.179 informes de autoridades nacionales sin registro en eRAIL, traducidos al castellano (`md-es/`) y estructurados a JSON con `qwen4-35b-a3b`.
- **Causa normalizada** (`causa`, 15 códigos): la asigna el modelo leyendo el informe, porque el Excel de eRAIL no trae categoría. Piloto validado a mano: 1 % «otro».
- **Recomendaciones**: 12.500 etiquetadas con tema (17) y destinatario (gestor de infraestructura, operador, autoridad de investigación, fabricante).
- **Lección aprendida**: frase de una línea extraída del informe.
- **Ubicación**: 82 % con coordenadas; las de confianza baja (lugar nombrado en el texto) van marcadas como tales.

Los porcentajes de causa se calculan solo sobre informes con causa clasificada (`analizados` en la respuesta).

## Mantenimiento (repo)

```bash
python3 scripts/erail_europa.py publicar          # regenera data/db/mcp.json (lo que lee el MCP remoto)
git add -A && git commit -m "datos" && git push   # GitHub Pages lo sirve; el Worker lo cachea 1 h
cd mcp-http && wrangler deploy                    # solo si cambia worker.js
curl https://…/health                             # {"ok":true,"registros":6318}
```

- Worker: `mcp-http/worker.js` (Cloudflare Worker, plan gratuito, sin estado). Datos desde GitHub Pages con `caches.default`.
- Local: `scripts/mcp-era-visor.py`, mismo catálogo de herramientas (`tools/list`), probado con `--test`.
- Para añadir una herramienta: implementarla en ambos ficheros y añadir un caso a `--test` y a `LISTA`.

## Límites honestos

- La causa la clasifica un modelo a partir del texto: útil para patrones y comparaciones, no como prueba en un expediente.
- 18 % de los registros no tiene coordenadas (informes que solo citan la línea) y Grecia no está geolocalizada.
- Las recomendaciones son de los investigadores; el MCP no evalúa si se implantaron.
