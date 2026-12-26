const FerroERA = (() => {
const db=typeof module==='undefined'?datosViasERA:require('./vias-datos.js');
const dims={via:'Tipo de vía',gestion:'Gestión del tráfico',bloqueo:'Bloqueo',limite:'Velocidad máxima (km/h)',ancho:'Ancho',energia:'Electrificación',tension:'Tensión',banalizacion:'Banalización',enclavamiento:'Enclavamiento',radio:'Radiocomunicación',sistema_proteccion:'Protección del tren',tipo_red:'Red',explotacion:'Explotación',servicio:'Servicio',lugar:'Lugar',subsistema:'Subsistema',mencion:'Sistema citado en título',pais:'País',provincia:'Provincia',anio:'Año',mes:'Mes',dia:'Día de semana',franja:'Franja horaria',tipo:'Tipo de suceso',tipo_informe:'Clase de informe',geo_veredicto:'Calidad geográfica',metodo_geo:'Método geográfico',severidad:'Víctimas',documento:'Documento',recomendaciones:'N.º de recomendaciones'};
const missing='Sin dato';
function enrich(r) {
 const d=/^\d{4}-\d\d-\d\d$/.test(r.fecha)?new Date(r.fecha+'T00:00:00Z'):null;
 const h=/^([01]?\d|2[0-3]):[0-5]\d/.exec(r.hora||'');
 const n=r.n_recomendaciones;
 const systems=[...new Set(((r.titulo||'')+' '+(r.titulo_original||'')).toUpperCase().match(/\b(?:ETCS|ERTMS|ASFA|PZB|LZB|KVB|TVM|AWS|TPWS|ATB|SCMT|CTC)\b/g)||[])].sort();
 return Object.assign(r,db[r.id]||{},{
  lugar:db[r.id]?.lugar||r.lugar_tipo||null,
  mencion:systems.join(' + ')||null,
  mes:d&&Number.isFinite(+d)?r.fecha.slice(5,7):null,
  dia:d?['Domingo','Lunes','Martes','Miércoles','Jueves','Viernes','Sábado'][d.getUTCDay()]:null,
  franja:h?['00–05','06–11','12–17','18–23'][Math.floor(+h[1]/6)]:null,
  severidad:r.fallecidos>0?'Con fallecidos':r.heridos_graves>0?'Con graves, sin fallecidos confirmados':r.fallecidos===0&&r.heridos_graves===0?'Sin muertos ni graves':null,
  documento:r.md_es?'Texto disponible':r.url_pdf?'Enlace PDF':'Sin enlace',
  recomendaciones:Number.isFinite(n)?n===0?'0':n<=3?'1–3':n<=9?'4–9':'10+':null
 });
}
const key=(r,k)=>String(r[k]??missing).trim()||missing;
function summary(rs) {
 const n=rs.length, out={'Informes':n};
 const count=fn=>rs.filter(fn).length;
 const pct=(x,y)=>y?+(100*x/y).toFixed(2):null;
 const sum=v=>v.reduce((a,b)=>a+b,0);
 const round=v=>+v.toFixed(2);
 for(const [k,l] of Object.entries({pais:'Países y ámbitos',anio:'Años',tipo:'Tipos de suceso',provincia:'Provincias'})) out[l]=new Set(rs.map(r=>r[k]).filter(Boolean)).size;
 for(const [k,l] of Object.entries({fallecidos:'Fallecidos',heridos_graves:'Heridos graves',heridos_leves:'Heridos leves',n_recomendaciones:'Recomendaciones'})){
  const v=rs.map(r=>r[k]).filter(x=>Number.isFinite(x)&&x>=0);
  out[l]=v.length?sum(v):null;
  out[l+' · informes con dato']=v.length;
  out[l+' · informes con ≥1']=v.length?v.filter(x=>x>0).length:null;
  out[l+' · % con ≥1 entre conocidos']=pct(v.filter(x=>x>0).length,v.length);
  out[l+' · media por informe con dato']=v.length?round(sum(v)/v.length):null;
  out[l+' · máximo']=v.length?v.reduce((a,b)=>Math.max(a,b)):null;
 }
 const v=rs.map(r=>r.vmax).filter(Number.isFinite).sort((a,b)=>a-b);
 function q(p){if(!v.length)return null;const t=(v.length-1)*p,i=Math.floor(t);return round(v[i]+(v[Math.ceil(t)]-v[i])*(t-i));}
 out['V. máx. · valores únicos por ficha']=v.length;
 out['V. máx. · texto sin valor único']=count(r=>r.velocidad_texto&&!r.vmax);
 out['V. máx. · media (km/h)']=v.length?round(sum(v)/v.length):null;
 for(const [p,l] of [[0,'mínimo'],[.25,'P25'],[.5,'mediana'],[.75,'P75'],[.9,'P90'],[.95,'P95'],[1,'máximo']])out['V. máx. · '+l+' (km/h)']=q(p);
 for(const [k,l] of Object.entries(dims))out['Cobertura · '+l+' (%)']=pct(count(r=>key(r,k)!==missing),n);
 out['Informes con enlace o texto']=count(r=>r.url_pdf||r.md_es);
 out['Puntos visibles']=count(r=>Number.isFinite(r.lat)&&Number.isFinite(r.lng));
 out['Candidatos']=count(r=>r.candidato);
 out['Informes en fin de semana']=count(r=>['Sábado','Domingo'].includes(r.dia));
 return out;
}
function groups(rs,k,k2) {
 const m=new Map();
 for(const r of rs){const label=key(r,k)+(k2?' · '+key(r,k2):'');if(!m.has(label))m.set(label,[]);m.get(label).push(r);}
 return [...m].sort((a,b)=>b[1].length-a[1].length).map(([grupo,g])=>{
 const metric=k=>{const v=g.map(r=>r[k]).filter(Number.isFinite);return {total:v.length?v.reduce((a,b)=>a+b,0):null,n:v.length}};
 return {grupo,informes:g.length,porcentaje:+(100*g.length/rs.length).toFixed(2),fallecidos:metric('fallecidos'),graves:metric('heridos_graves'),recomendaciones:metric('n_recomendaciones'),velocidad:metric('vmax')};
 });
}
return {dims,key,summary,enrich,groups,missing};
})();
if(typeof module!=='undefined')module.exports=FerroERA;
