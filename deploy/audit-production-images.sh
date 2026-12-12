#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
output=${1:?Supply an absolute directory for the audit evidence}
[[ $output = /* ]]
mkdir -p -- "$output"
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT

case "$(uname -m)" in
    x86_64)
        architecture=amd64
        grype_sha=f1ba7e2917ee1395618de20a98da0aa7c0fb1788927797651047c50502a37538
        syft_sha=ad92bd3ec1b94a3df01d4d0aec199afa9c42b72e86da436ff5f837914d32706b ;;
    aarch64)
        architecture=arm64
        grype_sha=819e5be3d9516432fedb7b6b56df7306c3a16607606dfc05826eefbb00e471da
        syft_sha=8efe605309c98798e1ee0cffdcf8c05ca26819b4cd44c0b03650f1e963e9bdb6 ;;
    *) echo 'This image audit requires native Linux AMD64 or ARM64.' >&2; exit 1 ;;
esac

install_scanner() {
    local name=$1 version=$2 checksum=$3 archive
    archive="${name}_${version}_linux_${architecture}.tar.gz"
    curl --disable --fail --silent --show-error --location --proto '=https' --retry 3 \
        "https://github.com/anchore/$name/releases/download/v$version/$archive" -o "$scratch/$archive"
    printf '%s  %s\n' "$checksum" "$scratch/$archive" | sha256sum --check
    tar -xzf "$scratch/$archive" -C "$scratch" "$name"
    "$scratch/$name" version >> "$output/scanner-versions.txt"
}

export GRYPE_CHECK_FOR_APP_UPDATE=false SYFT_CHECK_FOR_APP_UPDATE=false
install_scanner grype 0.122.1 "$grype_sha"
install_scanner syft 1.57.2 "$syft_sha"
"$scratch/grype" db update
export GRYPE_DB_AUTO_UPDATE=false
"$scratch/grype" db status -o json > "$output/grype-database.json"
date -u +%FT%TZ > "$output/scanned-at-utc.txt"

# Rebuild the Stage 9.5 application recipe with its existing immutable base
# and wheel hashes. The Caddy image is the same before and after this batch.
baseline=9afe7318a4eb38a09315c8845e4a396d152b44d5
baseline_db=postgres:17.12-trixie@sha256:97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9
caddy_image=${PUBLISHER_SMOKE_CADDY_IMAGE:?Set the tested Caddy tag}
mkdir "$scratch/baseline"
git -C "$root" archive "$baseline" | tar -x -C "$scratch/baseline"
printf '%s\n' "$baseline" "$baseline_db" "$caddy_image" > "$output/baseline-sources.txt"
docker build --pull -t linkedin-publisher:clearance-baseline "$scratch/baseline"
docker pull "$baseline_db"

audit_image() {
    local label=$1 image=$2 image_arch image_id
    image_arch=$(docker image inspect --format '{{.Architecture}}' "$image")
    image_id=$(docker image inspect --format '{{.Id}}' "$image")
    test "$image_arch" = "$architecture"
    printf '%s\t%s\t%s\t%s\n' "$label" "$image" "$image_arch" "$image_id" >> "$output/images.tsv"
    docker save "$image" -o "$scratch/image.tar"
    SYFT_GOLANG_CAPTURE_SYMBOLS=all "$scratch/syft" scan "docker-archive:$scratch/image.tar" \
        -o "syft-json=$scratch/catalog.json" -o "cyclonedx-json=$output/$label.cdx.json"
    jq '[.artifacts[] | select(.type == "go-module") |
        {name,version,locations,imports: ((.metadata.symbols // {}) | keys)}]' \
        "$scratch/catalog.json" > "$output/$label.go-imports.json"
    # Retain all version matches and report symbol-based applicability
    # separately. The raw counts stay comparable to the Stage 9.5 scans.
    jq 'del(.artifacts[].metadata.symbols)' "$scratch/catalog.json" > "$scratch/version-catalog.json"
    "$scratch/grype" "sbom:$scratch/version-catalog.json" --by-cve -o json > "$output/$label.grype.json"
    jq -e '.matches | type == "array"' "$output/$label.grype.json" >/dev/null
    rm -f -- "$scratch/image.tar" "$scratch/catalog.json" "$scratch/version-catalog.json"
}

printf 'scan\treference\tarchitecture\tdocker_image_id\n' > "$output/images.tsv"
audit_image baseline-application linkedin-publisher:clearance-baseline
audit_image baseline-postgresql "$baseline_db"
audit_image baseline-caddy "$caddy_image"
audit_image final-application "${PUBLISHER_SMOKE_IMAGE:?Set the tested application tag}"
audit_image final-postgresql "${PUBLISHER_SMOKE_POSTGRES_IMAGE:?Set the tested PostgreSQL tag}"
audit_image final-caddy "$caddy_image"
python3 "$root/deploy/summarize-image-audit.py" "$output" "$architecture"
