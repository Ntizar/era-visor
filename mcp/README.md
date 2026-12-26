# ERA Visor · MCP local

[Mapa europeo](https://ntizar.github.io/era-visor/frontend/index.html#europa)

Con Node.js 18 o posterior, ejecuta `node mcp/test.cjs` desde la raíz del repositorio. El servidor usa stdio y los índices del clon local. Para conectarlo a un cliente MCP, adapta la ruta absoluta en su configuración.

```json
{
  "mcpServers": {
    "era-visor": {
      "command": "node",
      "args": ["/ruta/era-visor/mcp/server.cjs"]
    }
  }
}
```

No necesita claves ni paquetes. Actualiza el clon y reinicia el proceso para incorporar nuevos datos. La primera ficha europea puede cargar en memoria todo `data/db/erail-detalle.json` si está disponible.

| Herramienta | Ejemplo de argumentos | Resultado |
| --- | --- | --- |
| buscar | `{"pais":"FR","desde":2018,"limite":10}` | Informes con ID y ubicación |
| ficha | `{"id":"SE-261"}` | Índice revisado y detalle original si existe |
| revisar | `{"geo":"pendiente","inicio":0,"limite":50}` | Candidatos con coordenadas separadas y justificación |
| estadisticas | `{"agrupar":"pais","desde":2010,"hasta":2024}` | Totales, cobertura y sumas con denominadores |

## Interpretación

- Solo lectura. La revisión proporciona una cola de trabajo. Las correcciones requieren contraste con el documento, línea, sentido y PK. Conserva el dato original.
- El visor y el MCP usan `frontend/geo-era.js`. Se prioriza CIAF en enlaces explícitos y se conserva la primera fila por ID. Varios informes pueden referirse a un mismo suceso.
- `bien` conserva la clasificación por PK del índice español. `duda` indica una referencia aproximada. `pendiente` se muestra en morado solo con el filtro de candidatos. `sin_coords` carece de punto válido. Las envolventes son un cribado amplio y pueden incluir otros países o excluir tramos fronterizos.
- Los valores ausentes quedan fuera de las sumas. Los ceros que ya existen en origen se conservan. La cobertura documental cuenta enlaces PDF o rutas Markdown declarados, sin comprobar su descarga.
- Las cifras describen informes disponibles. Para comparar riesgo entre países faltan denominadores de exposición como tren-km, cobertura de notificación y reglas de investigación comparables.
