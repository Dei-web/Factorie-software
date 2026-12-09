# Aislamiento de los proyectos

Cada proyecto se ejecuta en su propio contenedor Docker, que todos los agentes comparten. El harness corre fuera y es el único que controla Docker.

La primera tarea construye la imagen (Python 3.12, uv, Node 24, git y Chromium; unos 2 GB). El contenedor se para con `/nuevo` o al cerrar el harness, y se reutiliza después. Si se borra, el proyecto no se pierde: está en `generated_projects/`.

## Desde el panel

En la pestaña **Entorno** de cada ejecución:

- **Contenedor:** estado, consumo y límites, con botones para pararlo o recrearlo. Recrear conserva los archivos del proyecto y descarta lo instalado fuera de su carpeta. Ninguno de los dos está disponible mientras el agente del panel trabaja en ese proyecto.
- **Aplicación:** ejecuta el proyecto, muestra su registro y lo abre en tu navegador. El comando se propone según los archivos y se puede cambiar.
- **Dominios bloqueados:** lo que el proxy ha rechazado, con un botón para autorizarlo en todos los proyectos.

## Permisos

Se cambian en **Configuración → Contenedor**. Se guardan en la sección `sandbox` de `data/factorie_config.json`, que los contenedores no ven. Si el archivo no existe, se usan estos valores:

```json
{
  "sandbox": {
    "mode": "docker",
    "network": "controlled",
    "memory": "4g",
    "cpus": 2.0,
    "pids": 512,
    "env_passthrough": []
  }
}
```

| Opción | Significado |
| --- | --- |
| `mode` | `docker`, o `local` para ejecutar en tu máquina **sin aislamiento** |
| `network` | `controlled` (solo dominios permitidos), `open` (Internet sin filtro) o `none` (sin red) |
| `allowed_domains` | Dominios de la red `controlled`; si no se indica, la lista por defecto |
| `memory`, `cpus`, `pids` | Límites de recursos |
| `env_passthrough` | Variables del harness visibles en el contenedor; ninguna por defecto |

Al cambiar algo, el contenedor se recrea en el siguiente mensaje. Si Docker falla, la tarea da error: nunca se pasa a `local` por su cuenta.

Además, siempre: usuario sin root, sin capabilities, `no-new-privileges`, solo la carpeta del proyecto montada y sin comunicación entre proyectos. La política de terminal del panel sigue aplicándose.

## Red controlada

El contenedor no tiene red. Su única salida es un socket hacia otro contenedor, el proxy, que solo acepta HTTPS (puerto 443) a los dominios permitidos y rechaza los que apunten a direcciones privadas. Por eso no alcanza tu red local, el host ni tus otras bases de datos.

Por defecto permite PyPI, npm, Node.js, GitHub, Google Fonts y los CDN habituales (`DEFAULT_DOMAINS` en `src/harness/execution/policy.py`). Para cambiar la lista, escríbela **completa**: sustituye a la de por defecto.

```json
{
  "sandbox": {
    "allowed_domains": ["pypi.org", "files.pythonhosted.org", "registry.npmjs.org", "*.ejemplo.com"]
  }
}
```

`ejemplo.com` permite solo ese dominio; `*.ejemplo.com`, solo sus subdominios.

Lo bloqueado aparece en la pestaña Entorno. Desde la terminal, con el harness en marcha:

```bash
docker logs $(docker ps -q --filter label=factorie.proxy=true)
```

## Ver la app desde la terminal

```bash
uv run harness-preview <proyecto> 'uv run uvicorn main:app --port 8000'
uv run harness-preview <proyecto> --port 5173 'npm run dev'
```

Arranca el servidor dentro del contenedor y muestra la dirección para tu navegador, accesible solo desde tu máquina. `--port` es el puerto del contenedor (8000 por defecto) y `--listen` fija el de tu máquina. Ctrl+C lo para todo.

## Servidores MCP

Los `stdio` corren dentro del contenedor del proyecto, con su misma red. El botón «Probar» del panel usa un contenedor temporal con la misma política. El MCP de Playwright ya viene configurado para el Chromium de la imagen.

- Si un servidor necesita su propia API, añade el dominio a `allowed_domains`.
- El código del proyecto podría leer las variables `env` de un MCP que corre a su lado. Si usa un token importante, elige «Mi máquina» en Configuración → MCP: correrá en tu equipo, **sin aislamiento**, así que hazlo solo con servidores de confianza.
- Los MCP por HTTP y SSE se conectan desde el harness y no pasan por el proxy.

## Límites

- La lista de dominios reduce las fugas, no las impide: quien puede escribir en GitHub, por ejemplo, puede enviar datos allí.
- Solo salen por el proxy los programas que respetan `HTTPS_PROXY` (uv, pip, npm, git, curl, `fetch` de Node). Una conexión directa, como la de un cliente de base de datos remota, no funciona en red controlada.
- Con `network: open`, el contenedor alcanza tu red local y **los puertos del host abiertos en `0.0.0.0`**, incluidas otras bases de datos. En ese modo no ejecutes `harness-web --host 0.0.0.0`: el panel no tiene contraseña y un contenedor podría cambiar sus propios permisos.
- El panel rechaza peticiones de otras páginas, incluida la app que abras desde él. Si entras por un nombre de red en vez de por IP o `localhost`, arráncalo con `--host <ese nombre>`.
- Un contenedor comparte el kernel con tu sistema: no es una barrera suficiente para código deliberadamente hostil.
- Si ejecutas un proyecto directamente en tu máquina, pierdes el aislamiento.

## Limpieza

Al cambiar la imagen se construye otra y la anterior queda en disco. `docker images factorie-sandbox` las muestra y `docker rmi <imagen>` las borra.

## Pruebas

```bash
uv run pytest      # necesita Docker, PostgreSQL e Internet
```

## Modo local

Con `mode: local` (**Configuración → Contenedor → Mi máquina**) los agentes ejecutan comandos con tu usuario y tu
Docker. Pueden leer y cambiar cualquier archivo tuyo y los contenedores de otros proyectos. Las reglas de la terminal
deniegan `sudo` y piden permiso para borrar o parar contenedores y volúmenes, pero comparan el texto del comando: evitan
accidentes, no un comando escrito de otra forma o dentro de un script. Haz copia de lo que no quieras perder.
