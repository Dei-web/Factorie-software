#!/bin/sh
# PostgreSQL de usar y tirar dentro del contenedor del proyecto, sin root ni contraseña.
#   factorie-postgres [--fresh] [usuario] [base]     arranca si hace falta y crea usuario y base
set -eu
fresh=
[ "${1:-}" = "--fresh" ] && { fresh=1; shift; }
user=${1:-postgres}
database=${2:-$user}
bin=$(ls -d /usr/lib/postgresql/*/bin | tail -1)
data=/tmp/factorie-postgres
if ! "$bin/pg_isready" -q -h 127.0.0.1; then
    [ -f "$data/PG_VERSION" ] || "$bin/initdb" -D "$data" -U postgres -A trust -E UTF8 --locale=C.UTF-8 >/dev/null
    rm -f "$data/postmaster.pid"
    "$bin/pg_ctl" -D "$data" -w -t 40 -l "$data/server.log" \
        -o "-c listen_addresses=127.0.0.1 -c unix_socket_directories=/tmp -c fsync=off" start >/dev/null
fi
sql() { "$bin/psql" -h 127.0.0.1 -U postgres -qAt -v ON_ERROR_STOP=1 "$@"; }
[ "$(sql -c "select 1 from pg_roles where rolname = '$user'")" ] || sql -c "create role \"$user\" superuser login"
if [ "$fresh" ] && [ "$database" != postgres ]; then
    sql -c "drop database if exists \"$database\" with (force)"
fi
[ "$(sql -c "select 1 from pg_database where datname = '$database'")" ] || sql -c "create database \"$database\" owner \"$user\""
echo "postgresql://$user@127.0.0.1:5432/$database"
