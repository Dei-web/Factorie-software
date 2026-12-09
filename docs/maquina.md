# La máquina de los proyectos

Los agentes trabajan directamente en la máquina, como un desarrollador o como Claude Code: terminal, archivos
y Docker, sin contenedor ni proxy de por medio. Construyen y levantan cada proyecto con su propio
`docker compose up -d --build`, y la verificación hace lo mismo.

Hoy la única máquina es **este equipo** (`"machine": {"kind": "local"}` en `data/factorie_config.json`).

## Qué pueden hacer y qué no

Usan tu usuario: pueden leer y cambiar tus archivos y ven los contenedores de tus otros proyectos. El control
lo ponen las **reglas de la terminal** (**Configuración → Terminal**): cada comando se permite, se pregunta en el
panel o se deniega. Las reglas por defecto:

| Regla | Acción |
|---|---|
| `sudo` y `rm -rf /…` | Denegar |
| `git push` | Preguntar |
| `docker … prune`, `docker volume rm`, `docker rm`, `docker stop`, `docker kill` | Preguntar |
| `… down … -v` (borra los volúmenes de un Compose) | Preguntar |

Las reglas comparan el texto del comando: evitan accidentes, no un comando escrito de otra forma o dentro de un
script. Además, el prompt les prohíbe tocar otros proyectos, usar bases de datos ajenas o fijar `localhost` en
el código. Haz copia de lo que no quieras perder.

## Pestaña Entorno

- **Docker Compose:** servicios del proyecto con su estado y sus puertos (enlaces para abrirlos). «Levantar»
  ejecuta `docker compose up -d --build` y «Parar», `docker compose down`, que conserva los volúmenes.
- **Aplicación:** lanza un comando en la carpeta del proyecto (p. ej. `npm run dev`) y muestra su registro y
  su dirección, `http://localhost:<puerto>`.

## Servidores MCP

Los `stdio` se lanzan en la máquina, desde la carpeta del proyecto. `npx` y `uvx` los descargan la primera vez.

## Añadir otra máquina

El harness habla con la máquina a través del protocolo `Machine` (`src/harness/execution/machine.py`):

| Método | Para qué |
|---|---|
| `run(command, timeout)` | Ejecutar un comando en la carpeta del proyecto |
| `start_server(command, log)` | Lanzar un servidor y poder pararlo |
| `fetch(url)` | Pedir una URL desde la máquina |
| `run_browser(args, target)` | Capturas con Chromium |
| `sandbox` | Archivos y terminal de las tools `shell`, `read`, `write` y `edit` |

Una máquina remota (por ejemplo un equipo en casa) implementa esos métodos con su transporte, SSH o un pequeño
servicio, y se da de alta como otro `kind` en `MachineConfig`. Agentes, verificación y panel no cambian.
