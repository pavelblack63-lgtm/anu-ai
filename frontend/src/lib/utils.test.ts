import { describe, expect, it } from "vitest";

import { cn, formatDate, formatNumber, shortId } from "./utils";

describe("utils", () => {
  it("cn merges conflicting tailwind classes", () => {
    expect(cn("px-2", "px-4")).toBe("px-4");
    expect(cn("text-sm", false, undefined, "font-bold")).toContain("font-bold");
  });

  it("formatDate returns dash for empty or invalid values", () => {
    expect(formatDate(null)).toBe("—");
    expect(formatDate("")).toBe("—");
    expect(formatDate("not-a-date")).toBe("—");
  });

  it("formatDate formats an ISO timestamp", () => {
    expect(formatDate("2026-12-18T10:30:00Z")).toMatch(/\d{2}\.\d{2}\.\d{4}/);
  });

  it("formatNumber groups digits and handles empty values", () => {
    expect(formatNumber(null)).toBe("—");
    expect(formatNumber(1234567).replace(/\s/g, "")).toBe("1234567");
    expect(formatNumber(1234567).length).toBeGreaterThan(7);
  });

  it("shortId returns 8 chars or a dash", () => {
    expect(shortId("6ffc757e-12c3-4e44")).toBe("6ffc757e");
    expect(shortId(null)).toBe("—");
    expect(shortId("")).toBe("—");
  });
});
