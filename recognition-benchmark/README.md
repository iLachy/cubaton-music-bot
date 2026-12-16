# Benchmark independiente de reconocimiento Cubatón

Este directorio no forma parte del bot ni modifica producción. El manifiesto de 30 previews se mantiene fuera del repositorio porque contiene URLs firmadas y potencialmente temporales; usa una copia privada del CSV de muestra al ejecutar el benchmark.

## Requisitos

- Python 3.10+
- `requests`
- `ffmpeg` disponible en PATH (solo para ejecución real)
- Para llamadas reales, variables de entorno:
  - `ACRCLOUD_ACCESS_KEY`
  - `ACRCLOUD_ACCESS_SECRET`
  - `ACRCLOUD_HOST`
  - `AUDD_API_TOKEN`

No guardes credenciales en archivos, CSV, logs ni Git.

## Modo seguro (predeterminado)

```bash
python recognition_benchmark.py --manifest /ruta/privada/cubaton-benchmark-sample-30.csv --limit 30
```

Este modo solo valida el manifiesto. No descarga audio ni consume solicitudes.

## Pruebas unitarias (sin red ni coste)

```bash
python -m unittest -v
```

## Ejecución real (NO ejecutar hasta autorizar y comprobar el entorno)

```bash
python recognition_benchmark.py \
  --manifest /ruta/privada/cubaton-benchmark-sample-30.csv \
  --providers acrcloud,audd \
  --limit 30 \
  --live --confirm-live
```

El programa recorta los primeros 12 segundos a MP3 mono antes de enviar el mismo clip a ambos proveedores. Cada intento AudD se reserva de antemano en `audd-usage-ledger.json`; también los errores/interrupciones cuentan de forma conservadora. El contador bloquea repeticiones por número de canción y no permite superar 300 intentos.

**Importante sobre la evaluación:** el CSV contiene metadatos del candidato asociado al preview, no una verdad-terreno acústica verificada de forma independiente. La clasificación `match/mismatch` es provisional; ISRC concordante es una señal más fuerte. Las discrepancias deben revisarse manualmente antes de publicar métricas definitivas.

El manifiesto contiene URLs de preview firmadas. Mantén el CSV privado y evita subirlo al repositorio. Las URLs pueden expirar; renueva el manifiesto antes de una ejecución real.

## Notas de implementación

- ACRCloud se firma con HMAC-SHA1 según su protocolo de identificación V1.
- AudD usa el endpoint estándar y recibe un archivo local recortado.
- Ambos proveedores reciben el mismo clip MP3 mono de 12 segundos.
- El contador `audd-usage-ledger.json` es deliberadamente conservador: una vez reservado, el intento se considera consumido incluso si hay timeout o error. No borres ni restaures ese archivo si quieres que el límite local sea fiable.
- No se guardan URLs firmadas ni tokens en el informe JSON.
