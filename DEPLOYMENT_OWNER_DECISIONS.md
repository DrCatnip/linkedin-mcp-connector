# Deployment owner decision sheet

Reviewed 12 December 2026 (IST). **Production clearance remains blocked.**
Security approval for exact image IDs and Oracle provisioning approval are
separate decisions. The production feature gates remain closed.

## Image security

The application and PostgreSQL use Debian OpenSSL `3.5.10-1~deb13u1`.
PostgreSQL also uses glibc and locale packages `2.41-12+deb13u6`.
The app already used that glibc release. PostgreSQL and disposable restore
share one image. The [Stage 9.5 tracker](STAGE9_5_PROGRESS.md) records the
unchanged upstream index digests for Python 3.12.16 Trixie, PostgreSQL
17.12 Trixie, and Caddy 2.11.9 Alpine.
[Debian OpenSSL advisory](https://security-tracker.debian.org/tracker/DSA-6682-1) ·
[Debian glibc advisory](https://security-tracker.debian.org/tracker/DSA-6693-1)

Native CI compares the patched images with the Stage 9.5 recipe using the
same Grype database for each before-and-after pair. It records raw Grype
reports, CycloneDX SBOMs, native image IDs, Go imports, per-package
dispositions, and removed Critical/High matches. Any finding marked
**Insufficient evidence** still needs investigation. Such a finding does
not qualify for acceptance based on scanner severity or an unverified
assumption about reachability.

| CVE | Component | Disposition and evidence |
| --- | --- | --- |
| CVE-2025-68121 | PostgreSQL `gosu`, Go 1.24.6 | Verified non-applicable to the inspected Linux binaries. Neither architecture contains `crypto/tls`. |
| CVE-2026-78663 | PostgreSQL `gosu`, Go 1.24.6 | Verified non-applicable to the inspected Linux binaries. Neither architecture contains the HTTP server packages affected by the advisory. |
| CVE-2026-56857 | PostgreSQL `gosu`, Go 1.24.6 | Verified non-applicable. The advisory is restricted to Windows junctions. |
| CVE-2026-6653 | PostgreSQL `libxml2` | Applicable without a supported Trixie fix. Authenticated clients can invoke XML parsing through SQL, including `XMLPARSE` and XML casts. |
| CVE-2026-116591 | Caddy zstd decoder | Insufficient evidence of production reachability. Both binaries contain decoder code and `klauspost/compress` v1.20.2 provides a fix. |
| CVE-2026-78661 | Caddy Go HTML parser | Insufficient evidence of production reachability. Both binaries contain HTML parser code and `golang.org/x/net` v0.62.0 provides a fix. |
| CVE-2026-116587 | Caddy Go JOSE v3 | Insufficient evidence of production reachability. Go JOSE v4.1.6 fixes JWK parsing in v4. The Caddy binary also includes v3.0.5 and a supported v3 fix was not identified. |

[Debian libxml2 advisory](https://security-tracker.debian.org/tracker/CVE-2026-6653) ·
[PostgreSQL XML type](https://www.postgresql.org/docs/17/datatype-xml.html) ·
[Caddy 2.11.9](https://github.com/caddyserver/caddy/releases/tag/v2.11.9) ·
[Go JOSE advisory](https://github.com/go-jose/go-jose/security/advisories/GHSA-mgcc-cww5-fp2q) ·
[zstd advisory](https://github.com/klauspost/compress/security/advisories/GHSA-fpmh-frq8-7rj8) ·
[Go HTML parser advisory](https://pkg.go.dev/vuln/GO-2026-6860)

The application SQL and migrations have no identified XML use. The sitemap
is rendered in Python. The PostgreSQL runtime role has scoped table and
sequence grants and uses verified TLS and SCRAM on an internal network.
The production smoke test exercises a benign XML query under that runtime
role to verify that limited table grants alone cannot remove the parser
surface. Revoking selected XML function grants would leave SQL casts and
syntax to assess, so that partial ACL change is not the mitigation.

Caddy 2.11.9 is the latest supported upstream release reviewed. The
configured proxy does not explicitly decode request zstd, parse response
HTML, or accept user-supplied JWKs. The presence of the compiled packages
leaves ancillary paths to check. Rebuilding with the two compatible Go
dependency updates is technically possible, but it would create a separate
proxy release requiring a locked Go toolchain and module graph, native smoke
verification, and ongoing release review. That build would still require
independent disposition of the v3 JOSE dependency. Wait for a supported
upstream update or review a narrowly scoped downstream build if a reachable
path is established.

### Exception for owner review

**CVE-2026-6653 only.** The affected component is `libxml2`
`2.12.7+dfsg+really2.9.14-2.1+deb13u3` in PostgreSQL 17.12 on Trixie.
An authenticated database client capable of submitting arbitrary SQL may
reach the XML parser and cause database denial of service. Debian's vendor
tracker lists Trixie as affected with no fixed supported package. The
internal PostgreSQL network, verified TLS, SCRAM, separate migration and
runtime roles, and scoped runtime grants reduce access. A compromised
database client can still reach the parser. A proposed exception would
cover only the reviewed native image and expire within 30 days of the
owner's written approval, with immediate review if a supported fix ships.
**Owner decision pending.** Remaining insufficient-evidence findings
require their own disposition before clearance.

## Oracle Mumbai capacity and cost

A read-only capacity report at **13:18:34 IST on 12 December 2026** returned
`OUT_OF_HOST_CAPACITY` in `AP-MUMBAI-1-AD-1` for all four A1 Flex sizes
(2 OCPUs / 12 GB, 1 / 6 GB, 2 / 8 GB, and 1 / 4 GB). The account home
region is Mumbai. The renewed browser session was valid for the check.
The prior monitor was stopped and the capacity result came from a
one-time report.

The account reports an active Free Trial, 41 available A1 OCPUs and
277 GB available A1 memory, with zero observed compute instances and
volumes. Those service limits describe trial account capacity. The
published permanent A1 allowance is 1,500 OCPU-hours and 9,000 GB-hours
per month in the home region. A single 2 OCPU / 12 GB VM uses at most
1,488 OCPU-hours and 8,928 GB-hours in a 31-day month. Home-region storage
is 200 GB combined for boot and block volumes and five volume backups,
and the published outbound transfer allowance is 10 TB per month.
The proposed 50 GB boot volume fits the documented allowance based on
the empty inventory. The 1 GB E2 Micro is listed by the account, but is
below the full stack's sizing target. Recheck physical capacity, the
Always Free image and shape, networking, backup storage, and the displayed
₹0 estimate before requesting provisioning approval.
[Oracle Always Free resources](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)

## Hosting contingency

No alternative reviewed could be verified to meet the full stack's
₹0 recurring budget and continuous worker requirement with sufficient
resources, persistent PostgreSQL, and public HTTPS for remote MCP.

| Provider | Verified terms and reason the current stack does not qualify |
| --- | --- |
| Google Compute Engine | One US-region `e2-micro`, 30 GB-months of standard persistent disk and 1 GB/month qualifying outbound traffic. PostgreSQL and the worker could be self-hosted, but the small VM is below the sizing target, a normal public IPv4 costs USD 0.005/hour after one free hour per month, and public NAT also costs extra. [Free tier](https://docs.cloud.google.com/free/docs/free-cloud-features) · [Network pricing](https://cloud.google.com/vpc/network-pricing) |
| Fly.io | The new Free plan offers USD 5 of monthly usage with a card, covering compute, volumes, Postgres and transfer. Shared IPv4, IPv6 and basic certificates have free allowances. A 1 GB machine starts at USD 6.70/month in the lowest example before storage or traffic, and the USD 4 Developer database can pause. The smaller machines within the allowance do not meet the full stack's documented sizing. [Free plan](https://fly.io/changelog/introducing-the-free-plan/) · [Resource pricing](https://docs.fly.io/about/pricing) |
| Render | Free web service includes public HTTPS, 750 workspace hours and included bandwidth subject to suspension or charges when exhausted. Web sleeps after 15 idle minutes, free PostgreSQL expires after 30 days, and a continuous worker and persistent disk require paid compute. [Free terms](https://render.com/docs/free) · [Docker hosting](https://render.com/hosting/docker) |
| Koyeb | Free HTTPS compute has 512 MB RAM, 0.1 vCPU and 2 GB local SSD. It scales to zero after an hour without traffic. Free PostgreSQL is limited to five active hours and 1 GB. The published free outbound allowance is 100 GB/month. [Instances](https://www.koyeb.com/docs/reference/instances) · [Pricing FAQ](https://www.koyeb.com/docs/faqs/pricing) |
| AWS | The new-account Free plan runs up to six months or until credits expire. EC2, persistent EBS, outbound bandwidth and public IPv4 need a billable plan for ongoing use. [Free plan](https://aws.amazon.com/free/) · [Single-instance cost example](https://aws.amazon.com/elasticbeanstalk/pricing/) |
