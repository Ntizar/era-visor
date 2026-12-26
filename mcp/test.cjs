const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {spawnSync} = require('node:child_process');
const {unirERA,revisarES,tienePunto} = require('../frontend/geo-era.js');
const es = require('../data/db/index.json').map(revisarES);
const rows = unirERA(es,require('../data/db/erail.json').registros);
assert.equal(new Set(rows.map(r=>r.id)).size,rows.length);
assert.ok(tienePunto({lat:41,lng:0}));
assert.ok(!tienePunto({lat:null,lng:3}));
assert.ok(rows.every(r=>!r.candidato||!tienePunto(r)));
const html=fs.readFileSync(__dirname+'/../frontend/index.html','utf8');
const src=html.split('<script>')[1].split('</script>')[0];
new vm.Script(src);
for (const geo of ['','pendiente','duda','sin_coords','bien']) {
    const VISTA=rows.filter(r=>!geo||r.geo_veredicto===geo);
    let count=0;
    const context={VISTA,tienePunto,document:{getElementById:()=>({value:geo})},
        referenciasES:{},METODO_GEO_ES:{},tituloIF:()=>'',etiquetaPais:()=>'',cluster:{clearLayers(){}},
        L:{circleMarker(p){assert.ok(p.every(Number.isFinite));return {bindPopup(){return this},addTo(){count++}}}}};
    vm.runInNewContext(src.slice(src.indexOf('function colorPunto'),src.indexOf('/* ===== FILTROS ====='))+';pintarMapa()',context);
    assert.equal(count,geo==='pendiente'?VISTA.length:VISTA.filter(tienePunto).length);
    console.log(geo||'todos',VISTA.length,count);
}
const calls=[['initialize'],['tools/list'],...[
    ['estadisticas',{agrupar:'pais'}],['buscar',{pais:'fr',limite:1}],['ficha',{id:es[0].id}],
    ['revisar',{limite:2}],['buscar',{limite:-1}]
].map(([name,args])=>['tools/call',{name,arguments:args}])];
const input=calls.map(([method,params],id)=>JSON.stringify({jsonrpc:'2.0',id,method,params})).join('\n')+'\n';
const res=spawnSync(process.execPath,[__dirname+'/server.cjs'],{input,encoding:'utf8'});
assert.equal(res.status,0,res.stderr);
const results=res.stdout.trim().split('\n').map(l=>JSON.parse(l).result);
assert.equal(results[1].tools.length,4);
const read=i=>JSON.parse(results[i].content[0].text);
const stats=read(2);
assert.equal(stats.total.informes,rows.length);
assert.equal(stats.total.puntos,rows.filter(tienePunto).length);
assert.equal(stats.grupos.reduce((n,g)=>n+g.informes,0),rows.length);
assert.equal(read(3).resultados[0].pais,'FR');
assert.equal(read(4).indice.id,es[0].id);
assert.equal(read(5).resultados.length,2);
assert.ok(results[6].isError);
console.log('MCP OK');

const ferro=require('../frontend/ferro.js');
const all=rows.map(ferro.enrich);
assert.ok(Object.keys(ferro.summary(all)).length>=70);
assert.equal(ferro.summary([])['Fallecidos'],null);
for(const k of Object.keys(ferro.dims)){
 const groups=ferro.groups(all,k,'gestion');
 assert.equal(groups.reduce((a,g)=>a+g.informes,0),rows.length);
 assert.equal(groups.reduce((a,g)=>a+g.velocidad.n,0),all.filter(r=>r.vmax).length);
}
const args={pais:'ES',agrupar:'via',cruzar:'bloqueo',dimension:'gestion',valor:'CTC'};
const query=JSON.stringify({jsonrpc:'2.0',id:10,method:'tools/call',params:{name:'estadisticas',arguments:args}});
const output=spawnSync(process.execPath,[__dirname+'/server.cjs'],{input:query+'\n',encoding:'utf8'});
const result=JSON.parse(JSON.parse(output.stdout).result.content[0].text);
const selected=all.filter(r=>r.pais==='ES' && r.gestion==='CTC');
assert.ok(selected.length);
assert.equal(result.total.informes,selected.length);
assert.deepEqual(result.indicadores,ferro.summary(selected));
assert.equal(result.n_grupos,ferro.groups(selected,'via','bloqueo').length);
console.log('Cruces y cobertura OK');
