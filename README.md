# Factorie-IA

Agente de desarrollo autónomo. Le das una tarea en lenguaje natural y trabaja en un loop (entender, cambiar, verificar) hasta dejarla resuelta: compila, corre los tests, levanta el servidor y revisa la interfaz.

Construido sobre [`strands-harness`](https://pypi.org/project/strands-harness/) con un modelo de NVIDIA.

## Características

- **Un proyecto por conversación:** cada tarea nueva se crea en su propia carpeta dentro de `generated_projects/`.
- **Conversaciones continuas:** el historial se guarda en disco, así que puedes pedir cambios sobre lo ya hecho o reiniciar y seguir donde quedaste.
- **Verificación real:** ejecuta tests, prueba servidores y toma capturas de las interfaces web para revisarlas.
- **CLI y Telegram** como canales de entrada.

## Requisitos

- Python 3.12+ y [`uv`](https://docs.astral.sh/uv/)
- Una API key de [NVIDIA](https://build.nvidia.com/)
- Opcional: Chromium/Chrome headless para las capturas (o define `HARNESS_BROWSER=/ruta/al/navegador`)
- Opcional: un token de bot de Telegram

## Instalación

```bash
git clone git@github.com:Dei-web/Factorie-software.git
cd Factorie-software
uv sync
cp .env.example .env
```

Rellena `.env`:

```env
NVIDIA_API_KEY=...
TELEGRAM_BOT_TOKEN=...   # solo si usas Telegram
```

## Uso

```bash
uv run harness
```

```
Factorie> crea una API REST en FastAPI para gestionar usuarios
Factorie> agrégale autenticación con JWT
```

| Comando              | Descripción                                              |
| -------------------- | -------------------------------------------------------- |
| `/nuevo`             | Empieza una conversación y un proyecto nuevos             |
| `/proyecto <nombre>` | Trabaja sobre un proyecto existente de `generated_projects/` |
| `/proyecto`          | Muestra el proyecto actual                                |
| `exit`               | Sale                                                      |

### Panel web (flujo de agentes)

Panel en React para seguir en vivo cómo interactúan el orquestador y sus subagentes: mapa de delegaciones, línea de tiempo por agente (modelo, tools, esperas), fallos, tokens, tareas (`todo_write`) y archivos del proyecto. También permite enviar tareas y responder cuando el agente pregunta.

```bash
cd frontend && npm install && npm run build && cd ..
uv run harness-web          # http://127.0.0.1:8765
```

Los eventos se guardan en `data/harness.db`, así que el panel muestra también en vivo lo que lances desde la CLI o Telegram. En desarrollo: `uv run harness-web` y, en otra terminal, `cd frontend && npm run dev` (http://localhost:5173).

**Modo equipo (por defecto):** el orquestador no escribe código; planifica y delega en especialistas (`spec_writer`, `ux_ui_agent`, `coding_agent`, `testing_agent`), cada uno con su prompt (`src/harness/prompts/`), sus tools y, si se quiere, su propio modelo. Cada delegación espera el informe del especialista, y las aprobaciones o preguntas de un especialista llegan al panel y a la CLI. En Configuración → Equipo se puede volver al modo **agente único**, que gasta menos llamadas al modelo.

En **Configuración** (pestaña del panel) se cambian sin tocar código el modelo y la API key, el prompt del orquestador, las reglas, los permisos de terminal (permitir / preguntar / bloquear por patrón), las tools, los servidores MCP y los hooks. Se guarda en `data/factorie_config.json`, también lo usan la CLI y Telegram, y se aplica en el siguiente mensaje sin perder el historial.

Para usar Telegram, cambia `run_cli()` por `run_telegram_bot()` en `src/harness/main.py`.

## Estructura

```
src/harness/
├── adapters/inbound/   # CLI y Telegram
├── aplication/         # servicio de tareas y conversaciones
├── agents/             # construcción del agente
├── prompts/            # instrucciones del agente
├── tools/              # sandbox, capturas y prueba de servidores
├── memory/             # persistencia en SQLite
└── config/             # modelo y rutas
```

## Aviso

El agente ejecuta comandos en tu máquina con tus permisos. Úsalo en un entorno de desarrollo y solo con tareas de confianza.
