# Verificación al terminar

Cuando el agente da por terminada una petición en la que cambió código, el harness comprueba el
proyecto él mismo antes de entregarlo. Lo hace en el contenedor del proyecto, sobre una copia limpia
(sin `.venv` ni `node_modules`), y no modifica el proyecto.

## Qué comprueba

- **Docker:** Compose y Dockerfile válidos, imágenes que existen en Docker Hub, archivos que se copian
  y comando de arranque que apunta a un módulo presente en la imagen. En modo `docker` no levanta el stack,
  porque dentro del contenedor no hay Docker. En modo `local`, si lo demás pasa, lo construye y lo levanta en tu
  máquina con nombres, volúmenes y puertos propios, llama a sus rutas y lo borra todo al acabar.
- **Python:** sintaxis, instalación desde cero de cada paquete, migraciones de Alembic, pruebas y arranque
  de cada aplicación. A FastAPI se le piden además las rutas GET sin parámetros: un error 500 es un fallo.
  De Django solo se ejecuta `manage.py check`.
- **Node:** instalación, `build` y `test`. **Go y Rust:** solo si el compilador está instalado.

PostgreSQL y Redis son reales y arrancan dentro del contenedor. También con `mode: local`: las pruebas de la
verificación van siempre a un contenedor, para no tocar bases de datos de tu equipo.

## Qué pasa con el resultado

- **Falla:** los errores vuelven al equipo, hasta `max_fix_rounds` veces (5 por defecto). Si sigue
  fallando, la respuesta empieza por «NO terminado» y la ejecución queda en error.
- **Sin verificar:** lo que no se pudo comprobar (sin red, descarga lenta, falta una herramienta) se
  muestra aparte; nunca cuenta como correcto.
- **Correcto:** el informe se añade al final de la respuesta.

Un proyecto que nunca se ha verificado se comprueba al acabar la siguiente petición, aunque no cambie nada.
Después no se verifica si solo cambió documentación, si la tarea se detuvo o si el agente está esperando una
respuesta tuya. Cada verificación dura como mucho unos 30 minutos, más
25 si levanta el Compose. «Detener» también la corta, al acabar el comando en curso.

Se configura en **Configuración → Verificación al terminar**. Los agentes disponen de la misma
comprobación con la herramienta `verify_project`.
