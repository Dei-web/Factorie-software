#!/bin/sh
# En red controlada el contenedor no tiene red: este puente lleva 127.0.0.1:3128 al socket del proxy.
if [ -n "$FACTORIE_PROXY_SOCKET" ]; then
    while :; do
        socat TCP-LISTEN:3128,bind=127.0.0.1,fork,reuseaddr "UNIX-CONNECT:$FACTORIE_PROXY_SOCKET"
        sleep 1
    done </dev/null >/dev/null 2>&1 &
fi
exec "$@"
