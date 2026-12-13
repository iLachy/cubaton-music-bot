# Cubaton Music Bot

Bot de Telegram que monitoriza lanzamientos de música urbana cubana y los publica automáticamente en [@Cubaton_Music](https://t.me/Cubaton_Music).

Deezer es la única fuente de detección de lanzamientos y la única autoridad para sus fechas (`release_date`). YouTube Music se utiliza exclusivamente para resolver el botón inline (YTM primero y Deezer como respaldo). Los previews conservan el orden Apple Music → Deezer.

## Funcionamiento

1. GitHub Actions ejecuta un ciclo automático cada 15 minutos desde la rama `main`.
2. El bot consulta los catálogos Deezer de los artistas configurados y detecta canciones nuevas usando exclusivamente la fecha de lanzamiento de Deezer.
3. Obtiene metadatos y portada de Deezer; intenta resolver un enlace YTM fiable para el botón inline y prepara el preview de audio (Apple Music → Deezer).
4. Publica cada canción de forma secuencial:
   - Mensaje principal con portada y caption.
   - Mensaje independiente con el preview y el botón de escucha, cuando hay preview.
5. Guarda el estado de cada mensaje y sincroniza los archivos de estado con GitHub.

Los workflows de producción son `.github/workflows/run-bot.yml` y `.github/workflows/run-bot-once.yml`:

- `run-bot.yml` ejecuta **un solo ciclo** por invocación, con un cron cada 15 minutos, en los minutos 03, 18, 33 y 48 de cada hora UTC. Cada ejecución valida estado, consulta Deezer, publica si corresponde, guarda el estado y termina. Comparte un bloqueo de concurrencia con el workflow manual.
- `run-bot-once.yml` permite iniciar manualmente un único ciclo, pero exige marcar la confirmación de producción.

El monitoreo automático está habilitado. El workflow programado solo se ejecuta desde `main` y comparte el bloqueo de concurrencia con el workflow manual. Para detener el monitoreo, deshabilita el workflow **Cubaton Music Bot** desde la pestaña Actions del repositorio; para reanudarlo, vuelve a habilitarlo.

## Recuperación y prevención de duplicados

El estado de detección y el estado de publicación se guardan por separado:

| Archivo | Contenido |
|---|---|
| `state/releases.json` | Versión anual: IDs de pistas Deezer del año vigente y caché de álbumes procesados por perfil de artista. |
| `state/telegram_messages.json` | Estado individual de portada y preview, con sus respectivos `message_id`. |

Cada canción conserva dos pasos independientes:

- `cover`: portada/caption o mensaje de texto alternativo.
- `preview`: audio preview o estado terminal `not_available` cuando no existe un preview utilizable.

Los estados de cada paso son `pending`, `sending`, `sent`, `failed`, `unknown` o, para el preview, `not_available`.

**Reanudación normal:** si la portada ya se publicó y el preview falló, el siguiente ciclo conserva el `message_id` de la portada y vuelve a intentar únicamente el preview. La canción no se incorpora al registro de canciones completadas hasta que ambos pasos estén resueltos.

**Envío ambiguo:** si el proceso se interrumpe durante una petición o se pierde la respuesta de Telegram, el paso pasa a `unknown`. No se reenvía automáticamente, porque Telegram podría haber recibido el mensaje. Antes de reintentar, hay que comprobar el canal y resolver manualmente ese registro. En `state/telegram_messages.json`, dentro de la canción y del paso afectado:

- Si el mensaje sí aparece en el canal, cambiar `status` a `"sent"` y escribir su `message_id` numérico en ese mismo objeto.
- Si se confirma que el mensaje no fue publicado, cambiar `status` a `"failed"`, dejar `message_id` en `null` y guardar una explicación en `error`. El bot podrá reintentarlo en el siguiente ciclo.

No cambiar un estado `unknown` sin comprobar primero el canal.

Ambos archivos se escriben mediante reemplazo atómico. Si un archivo de estado existente está corrupto o tiene una versión incompatible, el bot se detiene: no crea una línea base nueva ni sobrescribe el estado dudoso.

## Configuración

### Secrets de GitHub Actions

| Secret | Obligatorio | Descripción |
|---|---:|---|
| `TELEGRAM_BOT_TOKEN` | Sí | Token del bot de Telegram. |
| `TELEGRAM_ALERT_CHAT_ID` | No | Chat privado que recibe alertas de errores. |

Por compatibilidad, `config.py` también acepta `TELEGRAM_CHAT_ID` como nombre alternativo antiguo para el chat de alertas. El canal de publicación está fijado en `config.py` como `@Cubaton_Music`.

### Activación del monitoreo automático

El monitoreo automático está activo con un ciclo cada 15 minutos. Para pausarlo, abre **Actions → Cubaton Music Bot → … → Disable workflow**. Para reanudarlo, selecciona **Enable workflow**. El workflow manual de ejecución única permanece separado y sigue exigiendo confirmación explícita.

GitHub Actions usa UTC para el cron si no se configura una zona horaria. El calendario usa los minutos 03, 18, 33 y 48 para evitar el inicio exacto de cada hora, cuando suele haber más carga. Los eventos programados pueden retrasarse o perderse durante periodos de carga alta, así que 15 minutos es la frecuencia solicitada, no una garantía de ejecución puntual. Cada ciclo vuelve a consultar los catálogos actuales, por lo que no depende de que cada evento se ejecute exactamente a su hora.

### Variables de configuración

| Variable | Descripción | Valor actual |
|---|---|---|
| `MAX_ANTIGUEDAD_ANIOS` | Antigüedad máxima de las canciones publicables. | `1` |
| `PUBLICAR_SIN_PORTADA_SI_FALLA` | Permite publicar el mensaje de texto si no se consigue una portada. | `True` |
| `ENVIAR_PREVIEW_AUDIO` | Habilita la búsqueda y publicación de previews. | `True` |
| `BOTON_EN_POST` | Añade también el botón de escucha al mensaje principal. | `False` |
| `PAUSA_ENTRE_PUBLICACIONES` | Pausa entre canciones. | `2` segundos |
| `BUSCAR_EN_DEEZER` | Habilita el detector único Deezer. Deezer es la única fuente de detección; YTM no se usa como alternativa. | `True` |

## Estructura relevante

```
cubaton-music-bot/
├── bot.py
├── config.py
├── artists.py
├── logging_setup.py
├── telegram_message_state.py
├── state/
│   ├── releases.json
│   └── telegram_messages.json
├── tests/
│   ├── test_release_state.py
│   ├── test_telegram_message_state.py
│   ├── test_telegram_send_tracking.py
│   └── test_scheduled_workflow_safety.py
└── .github/
    └── workflows/
        ├── run-bot.yml
        ├── run-bot-once.yml
        └── test-publication-state.yml
```

Los módulos `telegram_publisher.py`, `telegram_formatter.py` y `publication_state.py` pertenecen a una implementación anterior. El flujo de producción actual está orquestado directamente por `bot.py` y utiliza `telegram_message_state.py` para el estado granular.

## Pruebas

Las pruebas automatizadas no envían mensajes a Telegram. Utilizan archivos temporales y respuestas simuladas.

Para ejecutarlas localmente:

```bash
pip install -r requirements.txt
python -m py_compile bot.py telegram_message_state.py
python -m unittest discover -s tests -v
```

El workflow `.github/workflows/test-publication-state.yml` ejecuta estas validaciones al actualizar ramas `fix/**` o `main`, al abrir o actualizar un pull request hacia `main`, o manualmente. Los commits que solo modifican `state/**` no disparan una reinstalación y auditoría completa de dependencias.

## Añadir un artista

Edita `artists.py` y añade un diccionario a `ARTISTAS`:

```python
{
    "nombre": "Nombre del Artista",
    "deezer_id": "123456789",
}
```

`deezer_id` es necesario para la detección automática. Un artista sin perfil Deezer verificado permanece en el roster y se marca para revisión manual; nunca se le asigna un perfil dudoso ni se usa YouTube Music como detector alternativo. Los antiguos campos de canal de YouTube Music no participan en la detección.

La versión 3 de `state/releases.json` conserva únicamente IDs de pistas Deezer del año vigente y una caché de IDs de álbum por perfil, para no volver a inspeccionar álbumes ya procesados. El estado de producción revisado en diciembre de 2026 conserva 592 IDs únicos de pistas Deezer para el año vigente. Los lanzamientos nuevos se incorporan al completar su publicación. Al cambiar el año UTC, el bot crea automáticamente una nueva línea base anual sin reutilizar IDs de años anteriores.

## Despliegue alternativo en FPS.ms

El repositorio incluye un punto de entrada independiente para ejecutar el bot
en un contenedor Python permanente con scheduler interno de 15 minutos y estado
SQLite. La modalidad actual de GitHub Actions permanece sin cambios.

Consulta [la guía de despliegue en FPS.ms](docs/fpsms-deployment.md) antes de
migrar. No ejecutes simultáneamente el scheduler de FPS.ms y el workflow de
producción de GitHub Actions: ambos comparten el mismo canal de Telegram.

## Logging y alertas

El nivel de logging se puede controlar mediante `LOG_LEVEL` (`DEBUG`, `INFO`, `WARNING` o `ERROR`). El valor predeterminado es `INFO`.

Las alertas privadas son opcionales. Si no se configura un chat de alertas, los errores siguen apareciendo en los logs de GitHub Actions.

## Licencia

Uso personal para el canal [@Cubaton_Music](https://t.me/Cubaton_Music).
