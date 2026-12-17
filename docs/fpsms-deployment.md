# Despliegue de Cubatón en FPS.ms

Esta modalidad ejecuta el bot en un contenedor Python permanente. El scheduler
vive dentro del proceso y dispara un ciclo en los límites de 15 minutos UTC.
No se usa la pestaña Schedules de FPS.ms ni GitHub Actions para programar ciclos.

## 1. Preparar la base SQLite

Desde la raíz del repositorio, con los dos estados JSON actuales:

```bash
python scripts/migrate_state_to_sqlite.py
```

El script crea `state/cubaton.sqlite3`, importa los documentos `releases` y
`telegram_messages` en una sola transacción y verifica que ambos se puedan leer
sin cambios. No modifica ni elimina los JSON originales. Se detiene si detecta
envíos de Telegram en estado `sending` o `unknown`, o si el archivo SQLite ya
contiene datos.

Copia el archivo SQLite resultante a la misma ruta del contenedor FPS.ms.
Mantén también una copia de seguridad descargada fuera de FPS.ms.

## 2. Crear el contenedor

En FPS.ms:

1. Deploy → Containers → Python.
2. Selecciona Python 3.11.
3. Sube el proyecto mediante el gestor de archivos o SFTP.
4. Instala las dependencias de `requirements.txt`.
5. En Startup, establece `fpsms_app.py` como archivo de inicio.

El plan gratuito no incluye despliegue automático desde GitHub; esta guía usa
subida manual de archivos.

## 3. Variables de entorno

Configura estas variables en Environment:

| Variable | Valor |
|---|---|
| `STATE_BACKEND` | `sqlite` |
| `SQLITE_STATE_PATH` | `state/cubaton.sqlite3` |
| `FPSMS_ENABLE_PUBLICATION` | `false` inicialmente |
| `TELEGRAM_BOT_TOKEN` | Token privado de BotFather; obligatorio solo al activar publicaciones |
| `TELEGRAM_ALERT_CHAT_ID` | Opcional: chat privado para alertas |\n| `FPSMS_ENABLE_AUDIO_INTAKE` | `false` por defecto; activa el listener ligero de comandos cuando sea `true` |\n| `TELEGRAM_PRIVATE_INTAKE_USER_ID` | ID numérico del único usuario autorizado; obligatorio al activar la recepción |
| `LOG_LEVEL` | `INFO` |

No guardes el token en archivos del repositorio ni lo compartas en capturas.

## 4. Cómo funciona el scheduler

- El proceso espera al siguiente límite de 15 minutos UTC (minutos 00, 15, 30 y 45).
- No ejecuta una publicación inmediata al arrancar.
- Cada ciclo llama al flujo de producción existente de `bot.py`.
- Como el ciclo es síncrono, nunca se solapan dos ejecuciones.
- Si un ciclo dura más de 15 minutos, se omite el intervalo perdido y se espera
  al siguiente límite futuro; no se acumulan ejecuciones atrasadas.
- Si FPS.ms reinicia el contenedor, el scheduler vuelve a iniciarse y espera
  al siguiente límite de cuarto de hora.
- Si SQLite falta, está corrupta, tiene un año incorrecto o contiene un envío
  ambiguo, el proceso se detiene antes de iniciar el ciclo de producción.

## 5. Migración y vuelta atrás

La primera versión conserva el esquema completo de los JSON actuales dentro
de dos documentos SQLite. Así no se reescriben las reglas de detección ni el
seguimiento granular de portada y preview.

Los JSON originales se conservan como respaldo. No ejecutes a la vez el bot
productivo de GitHub Actions y el contenedor FPS.ms: ambos podrían publicar
el mismo lanzamiento. Mantén GitHub Actions sin cambios durante la prueba
y desactiva su workflow de producción únicamente al realizar el corte
controlado a FPS.ms.

El archivo SQLite es persistente dentro del contenedor, pero el plan gratuito
no incluye backups. Crea una copia consistente con:

```bash
python scripts/backup_sqlite_state.py
```

El script utiliza la API de backup de SQLite y verifica la integridad de la
copia. Descarga periódicamente el archivo generado fuera de FPS.ms. No copies
solo el archivo principal mientras SQLite esté escribiendo.

## 6. Prueba segura y activación

1. Sube el proyecto y la base SQLite.
2. Configura `FPSMS_ENABLE_PUBLICATION=false`. No hace falta introducir aún
   el token de Telegram.
3. Inicia el contenedor y comprueba que registra el siguiente límite UTC y,
   cada 15 minutos, indica que omitió el ciclo por estar en modo seguro. En
   este modo no llama a `bot.main()` ni publica en Telegram.
4. Para el corte definitivo, espera a que no haya ninguna ejecución productiva
   de GitHub Actions en curso y deshabilita el workflow **Cubaton Music Bot**.
5. Añade `TELEGRAM_BOT_TOKEN` y cambia `FPSMS_ENABLE_PUBLICATION=true`.
   Reinicia el contenedor. No publica al arrancar: espera al siguiente límite
   de 15 minutos UTC.
6. Comprueba el primer ciclo y el estado persistido antes de considerar
   completada la migración.

Nunca mantengas habilitados simultáneamente el workflow de producción de
GitHub Actions y `FPSMS_ENABLE_PUBLICATION=true` en FPS.ms. Si necesitas
volver a GitHub Actions:

1. Cambia `FPSMS_ENABLE_PUBLICATION=false` y comprueba en los logs que el
   contenedor dejó de publicar.
2. Ejecuta `python scripts/export_sqlite_state.py` y descarga los dos JSON
   generados.
3. Sustituye los archivos `state/releases.json` y
   `state/telegram_messages.json` del repositorio por esos estados exportados.
4. Confirma los cambios en `main` y verifica que el preflight de GitHub Actions
   los acepta antes de reactivar el workflow.

No reactives GitHub Actions usando los JSON antiguos: perderías la deduplicación
de los lanzamientos publicados mientras Cubatón estuvo en FPS.ms.


## 7. Recepción temporal de audio completo (opt-in)

La recepción está desactivada por defecto. Para habilitar el listener de control
en una futura actualización del contenedor, configura:

- `FPSMS_ENABLE_AUDIO_INTAKE=true`
- `TELEGRAM_PRIVATE_INTAKE_USER_ID=<ID numérico autorizado>`

El listener comparte el proceso FPS.ms y utiliza un único `getUpdates` con
long polling de 10 segundos para atender comandos, botones y mensajes privados.
No mantiene un segundo consumidor ni descarga audios cuando no hay una sesión
activa. El usuario autorizado envía `/recibir_audio` y confirma el botón
«Iniciar sesión de 10 minutos». Puede detenerla con `/detener_audio` o con el
botón correspondiente. La expiración se guarda en el documento SQLite
`telegram_audio_intake`; tras un reinicio, una sesión vencida no se reactiva.

El listener valida al iniciar que no exista webhook, que el destino sea el canal
configurado y que el bot sea administrador. Nunca ejecuta `deleteWebhook` ni
cambia la configuración de Telegram. Si hay webhook, otro consumidor de polling
o una segunda instancia que comparte el archivo SQLite, el listener se detiene
sin cambiar la configuración existente.

Los MP3 se limitan a 20 MiB, se procesan solo desde el DM del usuario autorizado,
y se eliminan los temporales. La coincidencia debe ser única y la publicación
debe tener IDs confirmados y estructura Rich Message disponible cuando aplique.
No se edita ningún mensaje arbitrario. La activación de esta variable debe
hacerse manualmente en FPS.ms después de completar pruebas y revisar el PR;
este cambio de código no activa la recepción en producción.
