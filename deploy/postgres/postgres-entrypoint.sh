#!/usr/bin/env bash
set -euo pipefail

# Docker mounts the issuer's server files read-only. Only postgres can read the
# copy of the private key, which lives in a container-local tmpfs.
install -d -o postgres -g postgres -m 0750 /run/publisher-tls
install -o postgres -g postgres -m 0644 /run/publisher-tls-source/server.crt /run/publisher-tls/server.crt
install -o postgres -g postgres -m 0600 /run/publisher-tls-source/server.key /run/publisher-tls/server.key
exec /usr/local/bin/docker-entrypoint.sh "$@"
