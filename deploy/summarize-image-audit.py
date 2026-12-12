"""Summarize native image scans without suppressing matches."""

import base64
import csv
import json
import os
import sys
import zlib
from collections import Counter
from pathlib import Path


def exposure(image, package_type, component, identifier):
    if identifier == "CVE-2025-7458" and component.startswith("libsqlite3"):
        return "Impact requires arbitrary SQLite SQL. Production uses PostgreSQL. Assess SQLite use separately."
    if identifier == "CVE-2026-6653" and image == "postgresql" and component == "libxml2":
        return "PostgreSQL XML parsing needs XML input. No application XML path identified. DB clients remain in scope."
    if identifier == "CVE-2026-4738" and component == "zlib":
        return "Alpine tracks the affected compression code. Verify Caddy and native consumer exposure."
    if component == "pip" and package_type == "python":
        return "Package installation occurs during build. The final runtime does not invoke an installer."
    if image == "caddy":
        return "Internet-facing TLS and proxy. Verify whether a request reaches the affected code."
    if image == "postgresql":
        return "Private database with TLS, SCRAM and separated roles. Verify SQL, client and operational exposure."
    return "Web, worker and migration share the package. Verify affected code against request, job and operational inputs."


def review(directory, architecture):
    findings = []
    summary = {}
    for report in sorted(directory.glob("*.grype.json")):
        name, _ = report.name.split(".", 1)
        _, image = name.split("-", 1)
        matches = json.loads(report.read_text(encoding="utf-8"))["matches"]
        counts = Counter(match["vulnerability"]["severity"] for match in matches)
        unique = {"Critical": set(), "High": set()}
        for match in matches:
            vulnerability = match["vulnerability"]
            artifact = match["artifact"]
            severity = vulnerability["severity"]
            if severity in unique:
                identifier = vulnerability["id"]
                unique[severity].add(identifier)
                fix = vulnerability.get("fix", {})
                state = fix.get("state", "unknown")
                advisories = [vulnerability.get("dataSource"), *(vulnerability.get("urls") or [])]
                findings.append((
                    architecture, name, severity, identifier, artifact["name"], artifact["type"],
                    artifact["version"], state, ", ".join(fix.get("versions") or []),
                    ", ".join(dict.fromkeys(filter(None, advisories))), "Cataloged in runtime",
                    exposure(image, artifact["type"], artifact["name"], identifier),
                    "Verify vendor fix and rebuild" if state == "fixed" else "Check advisory and compensating controls",
                    "Review required before production",
                ))
        summary[name] = {"matches": counts, "unique_ids_by_severity": {
            severity: sorted(identifiers) for severity, identifiers in unique.items()
        }}

    if len(summary) != 6:
        raise ValueError("Expected three baseline and three final image reports")
    with (directory / "critical-high-review.tsv").open("w", encoding="utf-8", newline="") as output:
        rows = csv.writer(output, delimiter="\t")
        rows.writerow(("Architecture", "Scan", "Severity", "ID", "Package", "Package type", "Installed",
                       "Fix state", "Fixed versions", "Advisories", "Presence", "Exposure to verify",
                       "Remediation", "Disposition"))
        rows.writerows(sorted(set(findings)))

    with (directory / "summary.json").open("w", encoding="utf-8") as output:
        json.dump(summary, output, indent=2, sort_keys=True)
        output.write("\n")
    details = []
    for name, image in summary.items():
        unique = image["unique_ids_by_severity"]
        message = (f"{json.dumps(image['matches'], sort_keys=True)} "
                   f"(unique Critical {len(unique['Critical'])}, High {len(unique['High'])})")
        print(f"::notice title=Image audit {architecture} {name}::{message}")
        details.append(f"{name}: {message}")
    db = json.loads((directory / "grype-database.json").read_text(encoding="utf-8"))
    print(f"::notice title=Grype DB {architecture}::{db['built']}")
    images = (directory / "images.tsv").read_text(encoding="utf-8").splitlines()
    for line in images[1:]:
        name, _, _, image_id = line.split("\t")
        if name.startswith("final-"):
            # One annotation per image keeps the CVE/package review available
            # through the public Checks view even without artifact access.
            packages = sorted({row[2:5] + row[6:9] for row in findings if row[1] == name})
            raw_findings = json.dumps(packages, separators=(",", ":")).encode("utf-8")
            compressed = base64.b64encode(zlib.compress(raw_findings, level=9)).decode("ascii")
            payload = json.dumps({"image_id": image_id, "zlib_base64_findings": compressed}, separators=(",", ":"))
            if len(payload) > 4096:
                payload = json.dumps({"image_id": image_id, "findings": "See retained audit artifact"})
            print(f"::notice title=Audited image {architecture} {name}::{payload}")

    # GitHub limits annotations per step. Keep the full final package list in
    # the public job summary and all baseline/final details in the artifacts.
    job_summary = os.getenv("GITHUB_STEP_SUMMARY")
    if job_summary:
        final_findings = sorted({" | ".join((row[1], *row[2:5], row[6], row[7], row[8]))
                                 for row in findings if row[1].startswith("final-")})
        with Path(job_summary).open("a", encoding="utf-8") as output:
            output.write(f"## Production image audit for linux/{architecture}\n\n")
            output.write(f"Grype database built {db['built']}.\n\n")
            output.write("```text\n" + "\n".join((*details, "", *images)) + "\n```\n\n")
            output.write("### Final Critical and High package matches\n\n```text\n")
            output.write("Image | Severity | ID | Package | Installed | Fix state | Fixed versions\n")
            output.write("\n".join(final_findings) + "\n```\n")


if __name__ == "__main__":
    review(Path(sys.argv[1]), sys.argv[2])
