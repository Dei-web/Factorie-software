# Verificación al terminar

Cuando el agente da por terminada una petición en la que cambió código, el harness comprueba el
proyecto él mismo antes de entregarlo, en su máquina y como lo harías tú.

## Qué comprueba

1. **Docker, sin construir:** Compose y Dockerfile válidos, imágenes que existen en Docker Hub, archivos que se
   copian y comando de arranque que apunta a un módulo presente en la imagen.
2. **Servicios del Compose:** arranca los servicios de imagen (base de datos, Redis…) del Compose real del
   proyecto, con su nombre. Las migraciones y pruebas los usan por su puerto publicado: las URL con el nombre del
   servicio (`@postgres:5432`) se reescriben a `127.0.0.1:<puerto publicado>`.
3. **Python:** en una copia limpia (sin `.venv` ni `node_modules`), sintaxis, instalación desde cero de cada
   paquete, migraciones de Alembic (que de verdad lleguen a `head`), pruebas y arranque de cada aplicación. A
   FastAPI se le piden además las rutas GET sin parámetros: un error 500 es un fallo. De Django solo se ejecuta
   `manage.py check`.
4. **Node:** instalación, `build` y `test`. **Go y Rust:** solo si el compilador está instalado.
5. **Compose completo:** si todo lo anterior pasa, `docker compose up -d --build`, espera a que los servicios
   sigan en pie y llama a sus puertos. **Queda en marcha** para que lo uses; lo paras desde la pestaña Entorno.

Un puerto ocupado por otro programa o una imagen inexistente son fallos del proyecto y vuelven al agente. Lo
descargado y construido se conserva, así que la siguiente verificación no empieza de cero.

## Qué pasa con el resultado

- **Falla:** los errores vuelven al equipo, hasta `max_fix_rounds` veces (5 por defecto). Si sigue
  fallando, la respuesta empieza por «NO terminado» y la ejecución queda en error.
- **Sin verificar:** lo que no se pudo comprobar (sin red, descarga lenta, falta una herramienta) se
  muestra aparte; nunca cuenta como correcto.
- **Correcto:** el informe se añade al final de la respuesta.

Un proyecto que nunca se ha verificado se comprueba al acabar la siguiente petición, aunque no cambie nada.
Después no se verifica si solo cambió documentación, si la tarea se detuvo o si el agente está esperando una
respuesta tuya. Cada verificación dura como mucho unos 30 minutos, más 20 si construye el Compose. Dos
verificaciones del mismo proyecto no se pisan: la segunda espera. «Detener» también la corta, al acabar el
comando en curso.

Se configura en **Configuración → Verificación al terminar**. Los agentes disponen de la misma
comprobación con la herramienta `verify_project`.
