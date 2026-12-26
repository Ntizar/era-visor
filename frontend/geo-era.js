// Revisión de expedientes CIAF. Se conservan los originales para auditoría.
// Geometría data/vias-adif.geojson, detalles v3 y ficha Renfe FichaEstacion62103.pdf.
const referenciasES = {
    "ES-ES 12.01.2015 160223-150112-IF-CIAF": [
        41.394587,
        2.184486,
        "Bif. Vilanova, extremo de la línea 220 en ADIF. Referencia de enlace, señal sin localizar.",
        "364+859",
        "266 Bif. Glorias – Bif. Vilanova"
    ],
    "ES-ES 18.11.2014 151124-141118-IF-CIAF": [
        41.110757,
        1.216744,
        "ADIF 622. Interpolación de 571 m desde la aguja sobre el trazado simplificado.",
        "0+571"
    ],
    "ES-ES 22.10.2015 160927151022IFCIAF": [
        41.603105,
        -0.884904,
        "Estación de Río Huerva. Referencia del visor para la misma estación y PK, sin posición de la señal.",
        "16+973",
        "214 La Cartuja a Zaragoza CIM"
    ],
    "ES-ES 25.01.2016 170331-160125-IF-CIAF": [
        38.2726,
        -0.691861,
        "Estación Elx-Parc, ficha Renfe 62103. El PK corresponde a la señal E1, la estación está en el 20+596.",
        "20+094"
    ],
    "ES-ES IF_260913_281014_CIAF": [
        41.55233,
        -4.760316,
        "ADIF 080. Distancia acumulada desde Chamartín sobre trazado simplificado, sin calibrar. Señal E1, puesto de bloqueo en el 168+800.",
        "167+867",
        "080 Madrid Chamartín – Valladolid Campo Grande"
    ],
    "ES-IF-060910-290711-CIAF": [
        39.1539,
        -6.3384,
        "Centro de Carmonita (OpenStreetMap). Paso a nivel provisional pendiente de localizar."
    ],
    "ES-IF-240608-281108-CIAF": [
        41.517059,
        2.418706,
        "Vértice ADIF 276 del tramo Vilassar–Mataró. Pendiente de confirmar el inicio del viaducto de la Riera d’Argentona."
    ]
};
function revisarES(r) {
    const ref = referenciasES[r.id];
    if (ref && ['mal','sin_coords'].includes(r.geo_veredicto)) {
        const [lat,lng,geo_motivo,pk=r.pk,linea=r.linea] = ref;
        return {...r,lat,lng,pk,linea,geo_motivo,geo_dist_m:null,metodo_geo:'Referencia aproximada',geo_veredicto:'duda',reubicado:true};
    }
    const motivo = {poblacion:'Centro de población',via_pkteorico:'PK teórico sobre la vía',estacion_ign:'Estación IGN',estacion_adif:'Estación ADIF'}[r.metodo_geo];
    if (motivo && r.geo_veredicto === 'bien')
        return {...r,geo_veredicto:'duda',geo_motivo:motivo + '. La cercanía a la vía no confirma el punto del suceso.'};
    return r;
}
function tienePunto(r) {
    return Number.isFinite(r.lat) && Number.isFinite(r.lng) && Math.abs(r.lat)<=90 && Math.abs(r.lng)<=180 && (r.lat!==0 || r.lng!==0);
}

// Envolventes amplias para cribado. No certifican pertenencia al país.
const limitesERA = {
 AT:[46,49.2,9,17.4],BE:[49.3,51.7,2.4,6.6],BG:[41,44.4,22.2,28.8],
 CH:[45.7,48,5.8,10.7],CZ:[48.4,51.2,12,19],DE:[47,55.2,5.7,15.2],
 DK:[54.4,58,7.9,15.3],EE:[57.4,60,21.6,28.4],EL:[34,42,19,30],
 ES:[35.8,44,-9.6,4.5],FI:[59.5,70.2,19,31.7],FR:[41,51.3,-5.3,9.7],
 GB:[49.8,61,-8.7,2],HR:[42,46.7,13.3,19.6],HU:[45.6,48.7,16,23],
 IE:[51.3,55.5,-11,-5.8],IT:[35,47.3,6.5,19],LT:[53.8,56.6,20.8,27],
 LU:[49.4,50.3,5.6,6.6],LV:[55.5,58.2,20.8,28.4],NL:[50.6,53.7,3.2,7.4],
 NO:[57.8,71.5,4,31.3],PL:[48.9,55,14,24.3],PT:[36.8,42.3,-9.6,-6],
 RO:[43.5,48.4,20,30],RS:[41.8,46.3,18.7,23.2],SE:[55.2,69.2,10.8,24.3],
 SI:[45.3,47,13.2,16.7],SK:[47.6,49.7,16.7,22.7],XT:[50,52,0,3]
};
function revisarERA(row) {
    const r = {...row, origen:'erail'};
    if (!tienePunto(r)) return {...r,lat:null,lng:null,geo_veredicto:'sin_coords',geo_motivo:'Sin coordenadas válidas'};
    const [s,n,w,e] = limitesERA[r.pais] || [-90,90,-180,180];
    const fuera = r.lat<s || r.lat>n || r.lng<w || r.lng>e;
    if (fuera || r.geo_confianza==='baja' || r.geo_veredicto==='mal' || r.metodo_geo==='lugar_texto') {
        return {...r,candidato:[r.lat,r.lng],lat:null,lng:null,geo_veredicto:'pendiente',
            geo_motivo:fuera?'Fuera del entorno del país':'Coincidencia pendiente de revisión'};
    }
    return {...r,geo_veredicto:'duda',geo_motivo:'Referencia aproximada · '+r.metodo_geo};
}
function unirERA(es, filas) {
    const ids = new Set(es.map(r=>r.id));
    const resultado = es.map(r=>({...r,origen:'es'}));
    for (const r of filas) {
        if (ids.has(r.id) || (r.pais==='ES' && ids.has(r.visor_id))) continue;
        ids.add(r.id);
        resultado.push(revisarERA(r));
    }
    return resultado;
}
if (typeof module !== 'undefined') module.exports={revisarES,unirERA,tienePunto};
