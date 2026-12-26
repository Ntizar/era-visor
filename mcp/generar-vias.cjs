// Desde la raíz del repositorio, node mcp/generar-vias.cjs
const fs=require('node:fs');
const src=require('../data/db/reports/ES.json');
const norm=x=>String(x||'').normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
function tags(s,rules) {
    return Object.entries(rules).filter(([,re])=>re.test(s)).map(([k])=>k).join(' + ')||null;
}
function extract(r) {
    const i=r.v3?.infraestructura||{};
    const via=norm(i.tipo_via), elec=norm(i.electrificacion), ancho=norm(i.ancho);
    const s=norm([i.senalizacion,i.tipo_via,i.otro].join(' '));
    const raw=String(i.velocidad_maxima||'').trim();
    const m=norm(raw).match(/^(?:(?:velocidad )?maxima(?: de la linea)?\s*[:=]?\s*)?(\d{1,3})\s*km\s*\/\s*h\.?$/);
    const vmax=m&&+m[1]>0&&+m[1]<=400?+m[1]:null;
    const neg=/\b(?:sin|no (?:dispone de |dotad[ao] de |tiene )?)\s*(?:ctc|control de trafico centralizado)\b/.test(s);
    return {
        via:tags(via,{'Única':/via unica|unica via|^unica\b/,'Doble':/via doble(?! ancho)|doble via|^doble(?! ancho)\b/,'Múltiple':/via (multiple|triple|cuadruple)|(?:triple|cuadruple) via/}),
        banalizacion:/no banaliz|sin banaliz/.test(via)?'No banalizada':/banaliz/.test(via)?'Banalizada':null,
        ancho:tags(ancho,{'Ibérico':/iberic|1[. ]?668/,'Estándar':/estandar|uic|1[. ]?435|internacional/,'Métrico':/\bmetric|1[. ]?000\s*mm/,'Mixto':/mixto|doble ancho|tres carriles/}),
        energia:/no electrific|sin electrific|sin catenaria/.test(elec)?'Sin electrificar':/electrificad|catenaria|\d\s*k?v\b/.test(elec)?'Electrificada':null,
        tension:tags(elec,{'3 kV':/\b(?:3[. ]?000\s*v|3\s*kv)\b/,'25 kV':/\b(?:25[. ]?000\s*v|25\s*kv)\b/,'1,5 kV':/\b(?:1[. ]?500\s*v|1[.,]5\s*kv)\b/}),
        gestion:neg?'Sin CTC explícito':tags(s,{'CTC':/\bctc\b|control de trafico centralizado/,'Mando local':/mando local/,'Telemando':/telemando/}),
        bloqueo:tags(s,{BAB:/\bbab\b|bloqueo automatico banalizado/,BAD:/\bbad\b|bloqueo automatico (?:de |en )?via doble/,BAU:/\bbau\b|bloqueo automatico (?:de |en )?via unica/,BLAU:/\bblau\b/,BLAD:/\bblad\b/,BLAB:/\bblab\b/,BT:/\bbt\b|bloqueo telefonico/,BSL:/\bbsl\b|bloqueo de senalizacion lateral/,BCA:/\bbca\b|bloqueo de control automatico/}),
        enclavamiento:tags(s,{'Electrónico':/enclavamiento\w* electronico/,'Eléctrico o relés':/enclavamiento\w* (?:electrico|de reles)/,'Mecánico':/enclavamiento\w* mecanico/}),
        radio:tags(s,{'Tren-Tierra':/tren[- ]tierra/,'GSM-R':/gsm[- ]?r\b/}),
        lugar:r.v3?.lugar?.tipo||null,
        servicio:tags(norm((r.v3?.trenes||[]).map(t=>t.tipo).join(' ')),{'Mercancías':/mercanc|carga/,'Viajeros':/viajero|pasajero|cercania|regional|larga distancia|media distancia|\bave\b/,'Obras':/obra|mantenimiento|trabajo/,'Maniobras':/maniobra/}),
        vmax,limite:vmax?(vmax<=40?'01 · ≤40':vmax<=80?'02 · 41–80':vmax<=120?'03 · 81–120':vmax<=160?'04 · 121–160':vmax<=200?'05 · 161–200':vmax<=250?'06 · 201–250':'07 · >250'):null,
        velocidad_texto:raw||null
    };
}
const result=Object.fromEntries(src.map(r=>[r.id,extract(r)]));
fs.writeFileSync(__dirname+'/../frontend/vias-datos.js','const datosViasERA = '+JSON.stringify(result)+';\nif(typeof module!=="undefined") module.exports=datosViasERA;\n');
