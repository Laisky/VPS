#!/bin/sh
set -eu

# Existing file/flag-based invocation remains unchanged.
if [ "${GLIDER_CONFIG+x}" != x ]; then
    exec /app/glider "$@"
fi

# An explicitly selected configuration file has higher precedence.
for arg in "$@"; do
    case "$arg" in
        -config|--config|-config=*|--config=*)
            unset GLIDER_CONFIG
            exec /app/glider "$@"
            ;;
    esac
done

if [ -z "$GLIDER_CONFIG" ]; then
    echo "GLIDER_CONFIG must not be empty" >&2
    exit 1
fi

# Docker Compose copies environment-backed secrets into the writable image
# layer. Materialize the credential-bearing configuration only in tmpfs.
config_dir=/run/glider
if [ ! -d "$config_dir" ] || [ "$(stat -f -c '%T' "$config_dir")" != tmpfs ]; then
    echo "GLIDER_CONFIG requires a tmpfs mount at /run/glider" >&2
    exit 1
fi

umask 077
tmp=$(mktemp "$config_dir/glider.conf.XXXXXX")
trap 'rm -f "$tmp"' EXIT
printf '%s' "$GLIDER_CONFIG" > "$tmp"
mv -f "$tmp" "$config_dir/glider.conf"
trap - EXIT
unset GLIDER_CONFIG

exec /app/glider -config "$config_dir/glider.conf" "$@"
