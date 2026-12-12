import { it, expect } from "vitest";
import { count, matches, monday } from "./model";
it("counts Unicode code points after trimming", () =>
  expect(count("  🌊a ")).toBe(2));
it("rejects blank text", () => expect(count("\t\n")).toBe(0));
it("preserves internal newlines", () => expect(count("a\nb")).toBe(3));
it("filters status, date and text together", () =>
  expect(
    matches(
      "published",
      "2026-01-02",
      "Two",
      "published",
      "2026-01-02",
      " two",
    ),
  ).toBe(true));
it("does not match different days", () =>
  expect(matches("published", "2026-01-02", "Two", "", "2026-01-03", "")).toBe(
    false,
  ));
it("keeps uncertain distinct", () =>
  expect(matches("uncertain", "", "", "failed", "", "")).toBe(false));
it("starts on Monday across years", () =>
  expect(monday("2027-01-01")[0]).toBe("2026-12-28"));
it("includes leap day", () =>
  expect(monday("2024-03-01")).toContain("2024-02-29"));
it("moves backward from Sunday", () =>
  expect(monday("2026-12-13", -1)[6]).toBe("2026-12-06"));
