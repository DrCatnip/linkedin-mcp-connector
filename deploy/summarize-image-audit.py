"""Summarize native image scans without suppressing matches."""

import csv
import json
import sys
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
    for name, image in summary.items():
        unique = image["unique_ids_by_severity"]
        details = json.dumps(image["matches"], sort_keys=True)
        print(f"::notice title=Image audit {architecture} {name}::{details} "
              f"(unique Critical {len(unique['Critical'])}, High {len(unique['High'])})")
        if name.startswith("final-"):
            for severity, identifiers in unique.items():
                for offset in range(0, len(identifiers), 14):
                    group = ", ".join(identifiers[offset:offset + 14])
                    print(f"::notice title={architecture} {name} {severity}::{group}")
    for name in summary:
        if name.startswith("final-"):
            packages = sorted({f"{row[3]} {row[4]} {row[6]} -> {row[8] or row[7]}"
                               for row in findings if row[1] == name})
            for offset in range(0, len(packages), 8):
                group = " | ".join(packages[offset:offset + 8])
                print(f"::notice title={architecture} {name} package review::{group}")


if __name__ == "__main__":
    review(Path(sys.argv[1]), sys.argv[2])
