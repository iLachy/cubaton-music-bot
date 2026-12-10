# Procedimiento de activación controlada del detector Deezer

> Estado: preparación documental. Este procedimiento no activa el detector ni autoriza publicaciones.

## Objetivo y límites

Activar el detector único Deezer únicamente después de una autorización explícita para cada cambio/ejecución que pueda afectar producción.

- Deezer es la única autoridad para detectar lanzamientos y determinar elegibilidad mediante `release_date`.
- YouTube Music se usa exclusivamente para resolver el botón inline (YTM primero si la coincidencia es fiable; Deezer como respaldo).
- Los previews conservan el orden Apple Music → Deezer.
- Un artista sin ID de perfil Deezer verificado permanece en revisión manual. Dj Honda no debe recibir un ID inferido ni un fallback de detección.
- No usar el workflow de auditoría como sustituto del workflow de producción.

## Estado de partida verificado

- PR #61 integrado; guardas fail-closed del preflight activas.
- El preflight completo de 39 artistas terminó correctamente: 621 apariciones, 554 IDs únicos, 0 candidatos nuevos, 0 pistas sin ID.
- 38 perfiles Deezer válidos; Dj Honda permanece sin ID verificado.
- La auditoría no contactó Telegram ni escribió estado.
- `BUSCAR_EN_DEEZER = False` en `config.py`.

Estos resultados son una fotografía de la auditoría, no una garantía de que el catálogo siga idéntico al iniciar producción.

## Bloqueos previos obligatorios

No avanzar si cualquiera de estas condiciones falla:

1. Ejecutar de nuevo `.github/workflows/source-integration-preview.yml` en `main`, con `artist` vacío y `max_resolver_candidates=40`.
2. Esperar a que termine el workflow y revisar el artefacto JSON completo.
3. Confirmar que los 38 perfiles Deezer verificados responden sin errores transitorios no resueltos.
4. Confirmar que no hay candidatos nuevos inesperados. Si aparecen, revisar título, artista, fecha Deezer y atribución antes de cualquier publicación.
5. Confirmar que Dj Honda continúa marcado como revisión manual; no bloquear a los demás artistas por asignarle un perfil no verificado.
6. Confirmar que el estado anual v3 corresponde al año UTC vigente, es válido y contiene la línea base esperada.
7. Confirmar que no hay pasos de publicación `unknown` pendientes en `state/telegram_messages.json`. Un estado `unknown` requiere inspección manual del canal antes de reintentar.
8. Revisar el diff que se pretende desplegar y confirmar que no modifica `state/releases.json`, `state/telegram_messages.json` ni secretos.
9. Obtener autorización explícita del propietario para el cambio de configuración y, por separado, para iniciar el workflow de producción/publicar.

## Secuencia de activación (solo tras las autorizaciones)

1. Preparar un cambio aislado que habilite `BUSCAR_EN_DEEZER`. No mezclarlo con cambios de estado, listas de artistas o lógica de publicación.
2. Revisar el diff y ejecutar CI completo; esperar a que todos los checks terminen y revisar su conclusión.
3. Solicitar autorización explícita para fusionar ese cambio. La autorización para preparar este documento o fusionar otros PR no cubre este paso.
4. Tras la fusión y una nueva comprobación de la configuración efectiva, solicitar autorización explícita para ejecutar `.github/workflows/run-bot.yml`. Este workflow es de producción: valida el token con Telegram, consulta catálogos, puede publicar mensajes y persiste cambios en los archivos de estado.
5. Antes de pulsar Run workflow, confirmar que el propietario entiende que la ejecución puede publicar inmediatamente cualquier candidato nuevo elegible y que el workflow realiza ciclos repetidos durante unas 5 h 35 min.
6. Vigilar el primer ciclo y revisar logs, publicaciones, previews y estado. No declarar éxito hasta comprobar tanto el resultado del workflow como el canal.

## Criterios de parada

Cancelar la ejecución de producción y no reintentar automáticamente si ocurre cualquiera de estos casos:

- El estado v3 falta, está corrupto, tiene versión/año incorrectos o no puede leerse.
- Hay un error de catálogo Deezer que impide verificar un artista.
- Aparece un candidato dudoso, una fecha no fiable o una atribución ambigua.
- Se detecta una publicación parcial o un paso con estado `unknown`.
- El workflow cambia configuración o estado de forma inesperada.
- Se contacta Telegram antes de que exista autorización para la ejecución de producción.

Los estados `unknown` no se reenvían automáticamente: primero hay que comprobar el canal y reconciliar el `message_id`.

## Reversión

1. Cancelar el workflow de producción activo desde GitHub Actions.
2. No borrar ni reconstruir los archivos de estado.
3. Preparar un cambio revisado que vuelva a dejar `BUSCAR_EN_DEEZER = False`, sujeto a autorización explícita.
4. Si hubo publicaciones parciales, reconciliar cada paso con el canal antes de reanudar.
5. Ejecutar el preflight de solo lectura y verificar que configuración y estados están estables.

## Lo que este documento NO autoriza

- Cambiar `config.py` o activar `BUSCAR_EN_DEEZER`.
- Ejecutar `run-bot.yml`.
- Enviar mensajes, previews o alertas a Telegram.
- Escribir o corregir los estados de producción.
- Asignar un ID Deezer a Dj Honda sin verificación.
- Fusionar este PR o cualquier PR futuro sin autorización explícita.
