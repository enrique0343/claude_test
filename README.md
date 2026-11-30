# Onda

Onda recoge las grabaciones del **Plaud Note Pro** en el MacBook, las transcribe y genera análisis con la **API de Claude**. Funciona sin intervención: detecta cada audio nuevo, lo procesa y deja los documentos en una carpeta.

## Cómo funciona

| Etapa | Componente | Dónde se ejecuta |
| --- | --- | --- |
| 1. Transferencia | Plaude Archiver recibe el audio por Bluetooth y lo guarda como OGG | MacBook |
| 2. Detección | Onda revisa la carpeta, descarta descargas incompletas y duplicados | MacBook |
| 3. Voz a texto | Whisper produce el borrador con marcas de tiempo | MacBook, sin costo por minuto |
| 4. Corrección | Claude corrige ortografía, puntuación y términos mal reconocidos | API de Claude |
| 5. Análisis | Claude aplica las plantillas: resumen, puntos de mejora, acta, tareas | API de Claude |

**Por qué la etapa 3 es local.** La API de Claude recibe texto, imágenes y PDF. No recibe audio. Por eso Whisper convierte la voz en texto dentro del Mac y Claude se encarga de todo lo que requiere criterio: corregir la transcripción y producir los análisis. El audio nunca sale del equipo. El texto sí se envía a Anthropic.

## Instalación

Requiere Python 3.10 o posterior y una clave de la API de Claude ([platform.claude.com](https://platform.claude.com)). La clave de API se factura por uso y es independiente de la suscripción de Claude Desktop.

```sh
git clone https://github.com/enrique0343/claude_test.git onda && cd onda
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
cp .env.example .env        # abra .env y pegue su ANTHROPIC_API_KEY
onda verificar --api
```

`onda verificar --api` comprueba carpetas, dependencias y clave, y hace una llamada mínima a Claude. En la primera transcripción Whisper descarga su modelo desde Hugging Face (alrededor de 1,6 GB para `large-v3-turbo`).

## Uso diario

```sh
onda vigilar                 # queda en ejecución y procesa cada grabación que llegue
onda procesar                # procesa lo pendiente una vez y termina
onda listar                  # grabaciones, etapa y errores
onda mostrar ID              # transcripción
onda mostrar ID --plantilla resumen-ejecutivo
onda analizar ID --plantilla acta-de-reunion     # análisis adicional a demanda
onda analizar ID --todas
onda importar ~/Desktop/audio.m4a                # audio fuera de la carpeta vigilada
onda procesar --reintentar   # reinicia las que quedaron en error
onda costos                  # consumo acumulado de la API
```

El ID puede abreviarse a sus primeros caracteres.

Para que Onda arranque sola al iniciar sesión, edite las rutas de `despliegue/com.avante.onda.plist` y ejecute:

```sh
cp despliegue/com.avante.onda.plist ~/Library/LaunchAgents/
launchctl load ~/Library/LaunchAgents/com.avante.onda.plist
```

## Qué produce

```
Onda Biblioteca/
├── onda.db                      registro de grabaciones, etapas y consumo
├── glosario.txt                 opcional: nombres, siglas y términos de la institución
├── plantillas/                  opcional: plantillas propias
└── grabaciones/
    └── 2026-11-30_reunion-almacen_3f9a1c2b7d10/
        ├── transcripcion.md     texto corregido con marcas de tiempo
        ├── transcripcion.json   segmentos con tiempos, texto corregido y borrador original
        └── analisis/
            ├── resumen-ejecutivo.md
            └── puntos-de-mejora.md
```

El JSON conserva el borrador de Whisper junto al texto corregido. Cualquier corrección de Claude puede auditarse contra el original.

## Plantillas

| ID | Contenido | Automática |
| --- | --- | --- |
| `resumen-ejecutivo` | Idea central, temas, decisiones, próximos pasos y asuntos abiertos | Sí |
| `puntos-de-mejora` | Hallazgos con causa, desperdicio Lean, propuesta, prioridad, riesgos y supuestos frágiles | Sí |
| `acta-de-reunion` | Acta formal con acuerdos, responsables y lista de datos a verificar antes de firmar | No |
| `seguimiento-de-tareas` | Tabla de tareas con responsable, fecha y dependencias | No |

Las automáticas se definen en `ONDA_PLANTILLAS`. Para crear una plantilla propia, guarde un archivo `.md` en `Onda Biblioteca/plantillas/`:

```markdown
---
id: visita-proveedor
nombre: Visita de proveedor
descripcion: Condiciones ofrecidas, compromisos y riesgos.
esfuerzo: high
---
Describa aquí el documento que Claude debe producir y su estructura.
```

Una plantilla propia con el mismo `id` que una incluida la sustituye. Todas las plantillas obligan a Claude a trabajar solo con lo que consta en el audio, a citar la marca de tiempo y a escribir «No consta en la grabación» cuando falta un dato.

`glosario.txt` mejora la corrección. Escriba una línea por término: nombres de personas, áreas, proveedores, equipos y siglas que Whisper suele confundir.

## Robustez

- **Archivos incompletos.** Se ignoran los `.part` y todo archivo modificado en los últimos 20 segundos.
- **Duplicados.** Cada audio se identifica por su huella SHA-256. Renombrarlo o moverlo no lo procesa dos veces.
- **Reanudación.** Cada etapa se guarda en disco antes de avanzar. Un fallo en el análisis no repite la transcripción.
- **Reintentos.** El SDK reintenta límites de uso, errores 5xx y cortes de red. Cada grabación admite tres intentos; los errores definitivos (clave inválida, petición rechazada) no se reintentan.
- **Aislamiento.** Un audio dañado queda en error y los demás continúan.
- **Corrección segura.** Si la respuesta de Claude no devuelve exactamente los mismos segmentos, ese tramo conserva el borrador de Whisper. No se pierde ni se reordena contenido.
- **Escritura atómica y candado.** No quedan archivos a medias y no pueden correr dos procesos sobre la misma biblioteca.
- **Costo.** La transcripción se envía con caché de prompts: la segunda plantilla sobre la misma grabación cuesta una fracción de la primera.

## Configuración

Todas las opciones están en `.env.example`. Las principales:

| Variable | Valor inicial | Función |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | (obligatoria) | Clave de la API de Claude |
| `ONDA_CARPETA_AUDIO` | `~/Downloads/Plaude Recordings` | Carpeta de Plaude Archiver |
| `ONDA_BIBLIOTECA` | `~/Documents/Onda Biblioteca` | Destino de los documentos |
| `ONDA_WHISPER_MODELO` | `large-v3-turbo` | `small` o `base` si el Mac va lento |
| `ONDA_MODELO` | `claude-opus-5-5` | Modelo de Claude |
| `ONDA_REFINAR` | `1` | `0` omite la corrección con Claude |
| `ONDA_PLANTILLAS` | `resumen-ejecutivo,puntos-de-mejora` | Análisis automáticos |

Si Claude declina una petición, la API la reejecuta en un modelo de respaldo (`ONDA_FALLBACKS=0` lo desactiva).

## Privacidad y cumplimiento

El texto de cada grabación se envía a la API de Anthropic. Antes de procesar conversaciones con datos de pacientes o de personal, confirme con la institución la base legal, el consentimiento de los participantes para ser grabados y las condiciones de retención de datos de la cuenta de API. No use Onda con información clínica identificable hasta tener esa validación.

## Límites conocidos

- No identifica hablantes. Whisper no separa voces y Claude solo nombra a quien se menciona en el audio.
- La transferencia desde el Note Pro depende de Plaude Archiver y de Bluetooth. Onda parte del archivo ya descargado.
- Los análisis son borradores. Revise cifras, nombres y fechas contra el audio antes de firmar o distribuir.

## Desarrollo

```sh
pip install -e ".[dev]"
pytest
```

Las pruebas usan Whisper y Claude simulados. No requieren red ni clave.

| Archivo | Responsabilidad |
| --- | --- |
| `src/onda/ingesta.py` | Detección de audios, huella y registro |
| `src/onda/transcripcion.py` | Whisper local y formato con marcas de tiempo |
| `src/onda/claude.py` | Llamadas a la API: corrección por lotes y análisis |
| `src/onda/flujo.py` | Etapas, reanudación, escritura de archivos y candado |
| `src/onda/plantillas/` | Plantillas incluidas |
| `src/onda/db.py` | Esquema SQLite |
| `src/onda/cli.py` | Comandos |
