// Node >=18, transporte MCP stdio. El protocolo usa stdout en exclusiva.
const fs = require('node:fs');
const {revisarES,unirERA,tienePunto} = require('../frontend/geo-era.js');
const db = __dirname + '/../data/db/';
const read = file => JSON.parse(fs.readFileSync(db+file,'utf8'));
const era = read('erail.json');
const es = read('index.json').map(revisarES);
const rows = unirERA(es,era.registros || era);
const byId = new Map(rows.map(r=>[r.id,r]));
let details;
const str = {type:'string'};
const filters = {pais:str,desde:{type:'integer'},hasta:{type:'integer'},tipo:str,
    geo:{type:'string',enum:['bien','duda','pendiente','sin_coords','mal']},texto:str};
const group = ['pais','anio','tipo','metodo_geo','geo_veredicto','tipo_informe','total'];
const page = {inicio:{type:'integer',minimum:0},limite:{type:'integer',minimum:1,maximum:100}};
function tool(name,description,properties,required=[]) {
    return {name,description,inputSchema:{type:'object',properties,required,additionalProperties:false},annotations:{readOnlyHint:true}};
}
const tools = [
    tool('buscar','Buscar informes por país (ISO del visor), años inclusivos, texto, tipo o calidad.',{...filters,...page}),
    tool('ficha','Informe completo por ID con su referencia geográfica revisada.',{id:str},['id']),
    tool('estadisticas','Recuentos de informes, cobertura y víctimas conocidas. No mide riesgo por tráfico.',{...filters,agrupar:{type:'string',enum:group}}),
    tool('revisar','Cola de candidatos y registros sin ubicación. Incluye la evidencia de geocodificación.',{...filters,...page})
];
function summary(rs) {
    const n=rs.length, puntos=rs.filter(tienePunto).length;
    const out={informes:n,puntos,cobertura_pct:n?+(100*puntos/n).toFixed(2):null,
        aproximados:rs.filter(r=>r.geo_veredicto==='duda').length,
        candidatos:rs.filter(r=>r.candidato).length,sin_coords:rs.filter(r=>r.geo_veredicto==='sin_coords').length,
        con_documento:rs.filter(r=>r.md_es||r.url_pdf).length};
    for (const k of ['fallecidos','heridos_graves','heridos_leves','n_recomendaciones']) {
        const vs=rs.map(r=>r[k]).filter(v=>Number.isFinite(v)&&v>=0);
        out[k]={suma:vs.length?vs.reduce((x,y)=>x+y,0):null,con_dato:vs.length,sin_dato:n-vs.length};
    }
    return out;
}
function run(name,a={}) {
    const schema=tools.find(t=>t.name===name)?.inputSchema;
    if (!schema || !a || typeof a!=='object' || Array.isArray(a)) throw Error('Solicitud inválida');
    for (const [k,v] of Object.entries(a)) {
        const p=Object.hasOwn(schema.properties,k) && schema.properties[k];
        if (!p || (p.type==='integer' ? !Number.isSafeInteger(v) : typeof v!=='string') ||
            v<p.minimum || v>p.maximum || (p.enum&&!p.enum.includes(v))) throw Error('Filtro inválido: '+k);
    }
    if (a.desde>a.hasta) throw Error('Intervalo invertido');
    if (name==='ficha') {
        const r=byId.get(a.id);
        if (!r) throw Error('ID desconocido');
        let d;
        if (r.origen==='es') {
            if (!/[\\/]/.test(r.id) && fs.existsSync(db+'detalle/'+r.id+'.json')) d=read('detalle/'+r.id+'.json');
        } else if (fs.existsSync(db+'erail-detalle.json')) {
            details ||= read('erail-detalle.json');
            d=details[r.id];
        }
        return {indice:r,detalle_original:d||null};
    }
    const rs=rows.filter(r=>(!a.pais||r.pais===a.pais.toUpperCase()) && (!a.tipo||a.tipo===r.tipo) &&
        (!a.geo||r.geo_veredicto===a.geo) && (a.desde===undefined||+r.anio>=a.desde) &&
        (a.hasta===undefined||(r.anio && +r.anio<=a.hasta)) &&
        (name!=='revisar'||!tienePunto(r)) &&
        (!a.texto||[r.id,r.titulo,r.titulo_original,r.estacion,r.ubicacion_nombre,r.linea,r.pk].join(' ').toLowerCase().includes(a.texto.toLowerCase())));
    if (name==='estadisticas') {
        const groups=new Map();
        for (const r of rs) {
            const key=a.agrupar && a.agrupar!=='total'?String(r[a.agrupar]||'sin dato'):'total';
            if (!groups.has(key)) groups.set(key,[]);
            groups.get(key).push(r);
        }
        return {generado:era.generado,unidad:'informes únicos por ID con enlaces CIAF resueltos, sin denominador de tráfico',
            total:summary(rs),grupos:Array.from(groups,([grupo,g])=>({grupo,...summary(g)}))};
    }
    const start=a.inicio||0;
    return {total:rs.length,resultados:rs.slice(start,start+(a.limite||20)).map(r=>Object.fromEntries(
        'id pais fecha tipo titulo lat lng geo_veredicto metodo_geo geo_motivo geo_nota candidato md_es url_pdf'.split(' ').map(k=>[k,r[k]])))};
}
const send = o=>console.log(JSON.stringify({jsonrpc:'2.0',...o}));
require('node:readline').createInterface({input:process.stdin}).on('line',line=>{
    let msg;
    try { msg=JSON.parse(line); } catch {return send({id:null,error:{code:-32700,message:'JSON inválido'}});}
    if (!msg || msg.jsonrpc!=='2.0'||typeof msg.method!=='string') return send({id:null,error:{code:-32600,message:'Petición inválida'}});
    const {id,method,params={}}=msg;
    if (id===undefined) return;
    if (method==='initialize') return send({id,result:{protocolVersion:['2024-11-05','2025-03-26','2025-06-18','2025-11-25'].includes(params?.protocolVersion)?params.protocolVersion:'2025-06-18',capabilities:{tools:{}},serverInfo:{name:'era-visor',version:'1.0.0'}}});
    if (method==='ping') return send({id,result:{}});
    if (method==='tools/list') return send({id,result:{tools}});
    if (method!=='tools/call') return send({id,error:{code:-32601,message:'Método desconocido'}});
    try {
        const v=run(params.name,params.arguments);
        send({id,result:{content:[{type:'text',text:JSON.stringify(v)}]}});
    } catch (e) {send({id,result:{isError:true,content:[{type:'text',text:e.message}]}});}
});
