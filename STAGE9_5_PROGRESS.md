# Stage 9.5 production image security

Reviewed 12 December 2026 (IST). **Deployment clearance is blocked.**
Each remaining Critical or High match requires a concrete disposition for the
selected architecture. Approval to checkpoint the code is separate from
production clearance.

## Reviewed image sources

The digests below are multi-architecture index digests, with native
`linux/amd64` and `linux/arm64` manifests verified in the official registry.
CI records Docker's image ID for each native runtime
image separately in `images.tsv`.

| Service | Official base | Immutable index digest |
| --- | --- | --- |
| App and worker | `python:3.12.16-slim-trixie` | `sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016` |
| PostgreSQL and restore | `postgres:17.12-trixie` | `sha256:97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9` |
| Caddy | `caddy:2.11.9-alpine` | `sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0` |

[Python](https://hub.docker.com/_/python) · [PostgreSQL](https://hub.docker.com/_/postgres) · [Caddy](https://hub.docker.com/_/caddy)

## Findings and changes

Stage 9 reported the following scanner package matches on **each**
architecture. A CVE can match multiple binary packages. The original run
did not retain raw scan artifacts. Its public annotations supply the
historical counts. The reconstructed comparison builds the old commit
against pinned current resolutions of the old tags, using the same scanner
database as the final images. Treat those comparison rows as a new scan
of the old recipe. [Stage 9 run](https://github.com/DrCatnip/linkedin-mcp-connector/actions/runs/48851628622)

| Image | Stage 9 Critical matches | Stage 9 High matches |
| --- | ---: | ---: |
| Application | 3 | 66 |
| PostgreSQL | 6 | 121 |
| Caddy | 1 | 24 |

The [verified native CI run](https://github.com/DrCatnip/linkedin-mcp-connector/actions/runs/48946923718)
used Grype 0.122.1, Syft 1.57.2 and the Grype database built 12 December
2026 at 06:22:59 UTC. The counts below were identical on AMD64 and ARM64.

| Image | Reconstructed Stage 9 Critical / High | Stage 9.5 Critical / High | Stage 9.5 unique Critical / High IDs |
| --- | ---: | ---: | ---: |
| Application | 3 / 66 | 0 / 85 | 0 / 26 |
| PostgreSQL | 9 / 153 | 4 / 157 | 4 / 69 |
| Caddy | 1 / 24 | 0 / 3 | 0 / 3 |

The move to Trixie eliminated the known SQLite and glibc Critical matches
in the application. The final PostgreSQL image has four distinct Critical
findings. Application and PostgreSQL High match counts increased, so
the overall scan results require further review before promotion.

- **CVE-2025-7458, SQLite.** An integer overflow can cause denial of
  service or disclose process memory when an attacker can submit arbitrary
  SQLite SQL. Production uses PostgreSQL. The selected
  Trixie base ships fixed SQLite `3.46.1-7+deb13u2` and retains SQLite
  support. [Debian advisory](https://security-tracker.debian.org/tracker/CVE-2025-7458)
- **CVE-2026-5450 and CVE-2026-136270, glibc.** Affected glibc binaries
  are present in the former Bookworm images. The application installs
  `libc6` and `libc-bin` at `2.41-12+deb13u6`. The PostgreSQL base
  starts at `2.41-12+deb13u5`, which includes the fix for CVE-2026-5450.
  Verify any separate PostgreSQL glibc match and affected call path against
  the Debian advisory. [CVE-2026-5450](https://security-tracker.debian.org/tracker/CVE-2026-5450) · [CVE-2026-136270](https://security-tracker.debian.org/tracker/CVE-2026-136270)
- **CVE-2026-6653, PostgreSQL libxml2.** Debian tracks the Trixie package
  as affected without a published fixed Trixie package at review. The
  application has no identified SQL XML input path. PostgreSQL can process XML
  through database clients and operational SQL, so review these paths before
  clearance. Controls include the internal database network, verified TLS,
  SCRAM and separated migration/runtime roles. If a vendor fix remains
  unavailable, the owner may review temporary acceptance for the exact
  native image with a 30-day expiry and recheck when Debian publishes a
  fix. That acceptance is pending. [Debian advisory](https://security-tracker.debian.org/tracker/CVE-2026-6653)
- **CVE-2025-68121, CVE-2026-78663 and CVE-2026-56857, PostgreSQL Go
  standard library.** The pinned AMD64 registry image catalogs Go 1.24.6
  in `/usr/local/bin/gosu`. Gosu changes UNIX user and group and then
  executes the service. Its normal entry point does not run an HTTP/2
  server or TLS handshake, the affected paths for the first two advisories.
  The third advisory applies to Windows junctions and is inapplicable to
  these Linux images. The Go fixes require an upstream gosu build against a
  patched Go toolchain or a separately reviewed replacement. No Go findings
  were excluded from the counts. [Gosu 1.20 source](https://github.com/tianon/gosu/tree/1.20) ·
  [TLS advisory](https://groups.google.com/g/golang-announce/c/K09ubi9FQFk) ·
  [HTTP/2 fix](https://go.dev/cl/847187) · [Windows fix](https://go.dev/cl/847305)
- **CVE-2026-4738, Alpine zlib.** The stock base ships zlib `1.3.2-r1`.
  The Caddy image installs the Alpine fix `1.4-r0` on both architectures.
  Alpine's signed repository also supplies the pinned BusyBox and OpenSSL
  updates. The OS zlib update does not change compiled Go dependencies.
  [Alpine advisory](https://security.alpinelinux.org/vuln/CVE-2026-4738)
- **Runtime pip.** CVE-2025-8869, CVE-2026-13346, CVE-2026-3219,
  CVE-2026-6357, CVE-2026-8643 and CVE-2026-1703 affected the former image's
  installer. Production wheels are version- and hash-locked, and checked
  by pip 26.3.1 in the builder. The final filesystem contains neither pip
  nor ensurepip. Native smoke verifies absence while running the application,
  migration, worker and recovery paths. [pip release](https://pypi.org/project/pip/26.3.1/)

## Review evidence and clearance

The two native CI jobs retain Grype JSON, CycloneDX SBOMs, scanner
versions/database metadata, image IDs and a Critical/High triage TSV as
`production-image-audit-x86_64` and `production-image-audit-aarch64`.
The TSV lists distinct package matches by image and CVE with installed and
fixed versions, advisories and the exposure path to evaluate. Entries
marked for review remain open. A match disappearing between scans does
not establish a fix by itself. Verify the advisory and installed vendor
package version, including any distribution backport.

Before deployment, review the selected native images and record a
CVE-specific disposition for every Critical/High finding. Check vendor
updates, application reachability and compensating controls. A proposed
exception needs the CVE, exact package and image, technical evidence, controls,
expiry and explicit owner approval. See [security clearance](SECURITY.md#production-image-clearance)
and [launch readiness](LAUNCH_READINESS.md). No owner approvals are recorded.

The most recent locally available OCI monitor result was 9 December 2026
at 23:48:14 IST. Mumbai reported `OUT_OF_HOST_CAPACITY` for A1 Flex
2 OCPUs / 12 GB and 1 OCPU / 6 GB. This is a historical observation and
needs fresh verification before any provisioning decision.
