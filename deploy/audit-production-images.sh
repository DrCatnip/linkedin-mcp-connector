#!/usr/bin/env bash
set -euo pipefail

# Download official release binaries and compare against the release digests
# pinned here. Scan images already built/pulled by the isolated smoke test.
version=0.122.1
case "$(uname -m)" in
    x86_64) architecture=amd64; expected=f1ba7e2917ee1395618de20a98da0aa7c0fb1788927797651047c50502a37538 ;;
    aarch64) architecture=arm64; expected=819e5be3d9516432fedb7b6b56df7306c3a16607606dfc05826eefbb00e471da ;;
    *) echo 'This image audit requires native Linux AMD64 or ARM64.' >&2; exit 1 ;;
esac
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
archive="grype_${version}_linux_${architecture}.tar.gz"
curl --disable --fail --silent --show-error --location --proto '=https' --retry 3 \
    "https://github.com/anchore/grype/releases/download/v${version}/${archive}" -o "$scratch/$archive"
printf '%s  %s\n' "$expected" "$scratch/$archive" | sha256sum --check
tar -xzf "$scratch/$archive" -C "$scratch" grype
export GRYPE_CHECK_FOR_APP_UPDATE=false
docker run --rm --network none --entrypoint python linkedin-publisher:ci-stage9 -m pip check
for tag in linkedin-publisher:ci-stage9 postgres:17-bookworm caddy:2.11-alpine; do
    image_id=$(docker image inspect --format '{{.Id}}' "$tag")
    image_arch=$(docker image inspect --format '{{.Architecture}}' "$tag")
    test "$image_arch" = "$architecture"
    printf 'Scanning %s (%s, %s)\n' "$tag" "$architecture" "$image_id"
    docker save "$tag" -o "$scratch/image.tar"
    "$scratch/grype" "docker-archive:$scratch/image.tar" --by-cve -o json > "$scratch/report.json"
    jq -e '.matches | type == "array"' "$scratch/report.json" >/dev/null
    summary=$(jq -cr '
        def counts: group_by(.) | map({(.[0]): length}) | add // {};
        {total: ([.matches[].vulnerability.severity] | counts),
         python: ([.matches[] | select(.artifact.type == "python") |
             [.vulnerability.id,.artifact.name,.vulnerability.severity,.vulnerability.fix.state] | join(":")] | unique),
         critical: ([.matches[] | select(.vulnerability.severity == "Critical") |
             [.vulnerability.id,.artifact.name,.vulnerability.fix.state] | join(":")] | unique),
         fixed_high: ([.matches[] | select(.vulnerability.severity == "High" and .vulnerability.fix.state == "fixed") |
             [.vulnerability.id,.artifact.name] | join(":")] | unique | .[:16])}
    ' "$scratch/report.json")
    printf '::notice title=Image audit %s %s::%s %s %s\n' "$tag" "$architecture" "$tag" "$architecture" "$summary"
    jq -r '
        "Cataloged distribution: \(.source.distro // .distro // {} | .name // "unknown OS")",
        "Total vulnerability matches: \(.matches | length)",
        "Severity counts: \(.matches | group_by(.vulnerability.severity) |
            map({(.[0].vulnerability.severity): length}) | add // {})",
        (.matches[] | select(.vulnerability.severity == "High" or .vulnerability.severity == "Critical") |
          [.vulnerability.id, .vulnerability.severity, .artifact.name, .artifact.version,
           .vulnerability.fix.state, (.vulnerability.fix.versions | join(","))] | @tsv)
    ' "$scratch/report.json"
    rm -f -- "$scratch/image.tar"
done
