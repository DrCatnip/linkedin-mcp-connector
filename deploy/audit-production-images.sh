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
printf '::notice title=Grype database %s::%s\n' "$architecture" "$(jq -c 'del(.path)' "$output/grype-database.json")"
date -u +%FT%TZ > "$output/scanned-at-utc.txt"

# The historical workflow retained counts in annotations, but no raw reports.
# Reconstruct its recipe using the pinned current resolution of the old tags.
baseline=d125e5516849d6171c73eea19ec1ec4da2633c48
baseline_python=python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
baseline_db=postgres:17-bookworm@sha256:1eff563f6c868b9b433566e9f3cf6e5c79fbd3b95bf70ec7277d376cdbfc50d7
baseline_caddy=caddy:2.11-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0
mkdir "$scratch/baseline"
git -C "$root" archive "$baseline" | tar -x -C "$scratch/baseline"
sed -i "1s|^FROM .*|FROM $baseline_python|" "$scratch/baseline/Dockerfile"
printf '%s\n' "$baseline" "$baseline_python" "$baseline_db" "$baseline_caddy" > "$output/baseline-sources.txt"
docker build --pull -t linkedin-publisher:reconstructed-stage9 "$scratch/baseline"
docker pull "$baseline_db"
docker pull "$baseline_caddy"

audit_image() {
    local label=$1 image=$2 image_arch image_id
    image_arch=$(docker image inspect --format '{{.Architecture}}' "$image")
    image_id=$(docker image inspect --format '{{.Id}}' "$image")
    test "$image_arch" = "$architecture"
    printf '%s\t%s\t%s\t%s\n' "$label" "$image" "$image_arch" "$image_id" >> "$output/images.tsv"
    printf '::notice title=Audited image %s %s::%s\n' "$architecture" "$label" "$image_id"
    docker save "$image" -o "$scratch/image.tar"
    "$scratch/syft" scan "docker-archive:$scratch/image.tar" \
        -o "syft-json=$scratch/catalog.json" -o "cyclonedx-json=$output/$label.cdx.json"
    "$scratch/grype" "sbom:$scratch/catalog.json" --by-cve -o json > "$output/$label.grype.json"
    jq -e '.matches | type == "array"' "$output/$label.grype.json" >/dev/null
    rm -f -- "$scratch/image.tar" "$scratch/catalog.json"
}

printf 'scan\treference\tarchitecture\timage_config_digest\n' > "$output/images.tsv"
audit_image baseline-application linkedin-publisher:reconstructed-stage9
audit_image baseline-postgresql "$baseline_db"
audit_image baseline-caddy "$baseline_caddy"
audit_image final-application "${PUBLISHER_SMOKE_IMAGE:?Set the tested application tag}"
audit_image final-postgresql "$(sed -n 's/^x-postgres-image: &postgres-image //p' "$root/compose.production.yaml")"
audit_image final-caddy "${PUBLISHER_SMOKE_CADDY_IMAGE:?Set the tested Caddy tag}"
python3 "$root/deploy/summarize-image-audit.py" "$output" "$architecture"
