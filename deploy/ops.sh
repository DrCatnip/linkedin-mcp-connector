#!/usr/bin/env bash
set -euo pipefail
umask 077

if [[ $# -lt 2 || $1 != /* || ! -r $1 ]]; then
    printf '%s\n' 'Usage: bash deploy/ops.sh /absolute/production.env COMMAND [ARGS]' \
        'Commands: validate build clearance-check db bootstrap passwords migrate start stop verify backup restore-test prune' >&2
    exit 2
fi
env_file=$1
action=$2
shift 2
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
compose=(docker compose --env-file "$env_file" -f "$root/compose.production.yaml" -p "${PUBLISHER_PROJECT:-linkedin-production}")
maintenance=("${compose[@]}" exec -T --user postgres db)

usage_error() {
    printf '%s\n' "$1" >&2
    exit 2
}

require_image_clearance() {
    local evidence=${PUBLISHER_IMAGE_CLEARANCE_FILE:-} approved image id service
    local error='Production image security clearance is required. See SECURITY.md.'
    [[ $evidence == /* && -f $evidence && -r $evidence ]] || usage_error "$error"
    command -v jq >/dev/null || usage_error 'Install jq to verify production image security clearance.'
    approved=$(jq -ers --argjson now "$(date -u +%s)" '
        select(length == 1) | .[0]
        | select((.approval_reference | type == "string" and test("[^[:space:]]")) and
                 (.expires_at_utc | fromdateiso8601 > $now))
        | .images
        | select(type == "object" and keys == ["application", "caddy", "postgresql"])
        | select(all(.[]; type == "string" and test("^sha256:[0-9a-f]{64}$")))
    ' "$evidence" 2>/dev/null) || usage_error "$error"
    local services
    services=$("${compose[@]}" --profile tools config --format json | jq -er '
        .services | select(.web.image == .worker.image and .web.image == .migrate.image and .db.image == .restore.image)
        | [.web.image, .db.image, .caddy.image] | .[]
    ') || usage_error "$error"
    local -a images
    mapfile -t images <<< "$services"
    local index=0
    for service in application postgresql caddy; do
        image=${images[index]}
        id=$(docker image inspect --format '{{.Id}}' "$image" 2>/dev/null) || usage_error "$error"
        [[ $id == "$(jq -r --arg key "$service" '.[$key]' <<< "$approved")" ]] || usage_error "$error"
        if [[ $action == migrate && $service == postgresql ]]; then
            local running_db
            running_db=$("${compose[@]}" ps --quiet db) || usage_error "$error"
            [[ -n $running_db && $(docker inspect --format '{{.Image}}' "$running_db") == "$id" ]] ||
                usage_error 'Start the cleared PostgreSQL image before migrating.'
        fi
        index=$((index + 1))
    done
}

case $action in
    validate)
        "${compose[@]}" config --quiet
        "${compose[@]}" run --rm --no-deps --pull never caddy caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
        ;;
    build)
        "${compose[@]}" build --pull web caddy
        "${compose[@]}" --profile tools pull db restore
        ;;
    clearance-check)
        require_image_clearance
        ;;
    db)
        require_image_clearance
        "${compose[@]}" up -d --no-build --pull never --wait db
        ;;
    bootstrap)
        "${maintenance[@]}" psql -X -w -v ON_ERROR_STOP=1 -U postgres -d publisher -f /opt/publisher/bootstrap.sql
        ;;
    passwords)
        for role in publisher_owner publisher_app; do
            "${compose[@]}" exec --user postgres db psql -X -w -v ON_ERROR_STOP=1 \
                -U postgres -d publisher -c "\password $role"
        done
        ;;
    migrate)
        require_image_clearance
        "${compose[@]}" run --rm --no-deps --pull never migrate
        "${maintenance[@]}" psql -X -w -v ON_ERROR_STOP=1 -U postgres -d publisher -f /opt/publisher/grant-runtime.sql
        ;;
    start)
        require_image_clearance
        "${compose[@]}" up -d --no-build --pull never --wait db web worker caddy
        ;;
    stop)
        "${compose[@]}" stop caddy worker web
        ;;
    verify)
        [[ $# == 1 && $1 =~ ^[a-zA-Z0-9][a-zA-Z0-9.-]*[.]?[a-zA-Z0-9]$ ]] ||
            usage_error 'verify requires the public DNS hostname.'
        "${compose[@]}" ps
        "${compose[@]}" exec -T worker python publish_worker.py --healthcheck
        curl --proto '=https' --fail --silent --show-error --max-time 10 "https://$1/health/ready"
        ;;
    backup)
        [[ $# == 2 && $1 == /* && $2 == age1* ]] ||
            usage_error 'backup requires an absolute destination directory and a native age recipient.'
        mkdir -p -m 700 -- "$1"
        destination=$(cd -- "$1" && pwd -P)
        [[ $destination != / && $destination != "$root" && $destination != "$root/"* ]] ||
            usage_error 'Use a private backup directory outside this repository.'
        [[ $(stat -c '%a' -- "$destination") == 700 ]] ||
            usage_error 'The backup directory must have permissions 0700.'
        archive=$(mktemp "$destination/.publisher-$(date -u +%Y%m%dT%H%M%SZ)-XXXXXXXX")
        trap 'rm -f -- "$archive"' EXIT
        "${maintenance[@]}" pg_dump -w -U postgres -Fc --dbname publisher |
            age -r "$2" > "$archive"
        final="$destination/${archive##*/.}.dump.age"
        # A hard link publishes the completed file without overwriting an
        # existing backup. The trap then removes the temporary name.
        ln -- "$archive" "$final"
        printf '%s\n' "$final"
        ;;
    restore-test)
        [[ $# == 2 && $1 == /* && $2 == /* && -f $1 && -f $2 ]] ||
            usage_error 'restore-test requires absolute paths to an encrypted dump and an age identity.'
        age --decrypt -i "$2" "$1" |
            "${compose[@]}" run --rm --no-deps -T restore
        ;;
    prune)
        [[ $# == 2 && $1 == /* && $2 =~ ^[1-9][0-9]{0,2}$ && -d $1 ]] ||
            usage_error 'prune requires an absolute backup directory and a retention interval of 1–999 days.'
        destination=$(cd -- "$1" && pwd -P)
        [[ $destination != / && $destination != "$root" && $destination != "$root/"* ]] ||
            usage_error 'Use a private backup directory outside this repository.'
        find "$destination" -maxdepth 1 -type f -name 'publisher-*.dump.age' -mtime "+$2" -print -delete
        ;;
    *)
        usage_error 'Unknown deployment command.'
        ;;
esac
