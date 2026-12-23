#!/usr/bin/env bash
# Descarga la red ferroviaria de OSM de cada país, sitúa por pk los informes sin punto y
# comprime la geometría (el disco de la VM está al 96 %). Reanudable: salta países ya hechos.
set -u
cd ~/Projects/era-visor
ORDEN="SE LT LV EE IE LU PT RO EL RS"
for cc in $ORDEN; do
  [ -f "data/erail/_vias/pilot_${cc}.json" ] && continue
  echo "=== $cc $(date +%H:%M) ==="
  python3 scripts/localizar.py descargar "$cc" 2>&1 | tail -1
  rm -f "data/erail/_vias/${cc}_raw_tmp.json"
  if [ -f "data/erail/_vias/${cc}.json" ]; then
    python3 scripts/localizar.py pilot "$cc" 2>&1 | tail -1
    gzip -f "data/erail/_vias/${cc}.json"
  fi
  df -h / | tail -1
done
echo "FIN $(date +%H:%M)"
