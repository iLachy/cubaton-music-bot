# Renovación de previews aprobados

Ejecutar manualmente el workflow **Refresh approved previews (read-only)**. Por defecto usa el manifiesto aprobado de 51 canciones.

El workflow genera un artefacto con:
- manifiesto-51-previews-renovados.csv: copia de trabajo con URLs renovadas y estado por canción.
- preview-refresh-report.json: resumen y detalle de errores.

No sobrescribe el manifiesto versionado. No llama a Telegram, no importa bot.py/config.py, no lee ni escribe el estado de producción y no publica. Las URL firmadas se regeneran en cada ejecución y no deben guardarse como enlaces permanentes.

Las selecciones manuales con ID de candidato consultan exactamente ese ID. Si falla, la canción queda pendiente_revision; no se cambia a otro candidato ni a otra fuente. Las selecciones automáticas de Apple Music pueden usar Deezer como respaldo exacto del track Deezer original cuando Apple no ofrece una coincidencia fiable.

La validación comprueba HTTPS, HTTP, tamaño y MIME/firma del recurso. No realiza huella acústica, por lo que no demuestra por sí sola que el audio sea exactamente la grabación esperada. El resultado del workflow no autoriza la publicación.
