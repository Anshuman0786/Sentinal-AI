import { describe, expect, it } from "vitest";
import { formatBytes, formatDuration, formatNumber, formatPercent, formatRate, signalLabel, signalValue } from "./format";

describe("formatting", () => {
  it("never invents a value for missing data", () => {
    for (const fn of [formatDuration, formatPercent, formatNumber, formatBytes, formatRate]) {
      expect(fn(null)).toBe("—");
      expect(fn(undefined)).toBe("—");
    }
    expect(signalValue("error_rate", null)).toBe("—");
  });

  it("formats durations across magnitudes", () => {
    expect(formatDuration(0.42)).toBe("0.42 ms");
    expect(formatDuration(8.25)).toBe("8.3 ms");
    expect(formatDuration(240)).toBe("240 ms");
    expect(formatDuration(1500)).toBe("1.50 s");
    expect(formatDuration(120000)).toBe("2.0 min");
  });

  it("formats ratios, counts and rates", () => {
    expect(formatPercent(0.4567)).toBe("45.7%");
    expect(formatPercent(0.0004)).toBe("0.04%");
    expect(formatNumber(12500)).toBe("12.5k");
    expect(formatNumber(3_000_000)).toBe("3.0M");
    expect(formatBytes(1536)).toBe("1.5 KB");
    expect(formatRate(2.5)).toBe("2.5/s");
    expect(formatRate(0.5)).toBe("30/min");
  });

  it("labels signals for people", () => {
    expect(signalLabel("error_rate")).toBe("Error rate");
    expect(signalLabel("metric:db_pool_active_connections")).toBe("db_pool_active_connections");
    expect(signalLabel("log_signature:abc")).toBe("New error message");
    expect(signalValue("error_rate", 0.25)).toBe("25.0%");
    expect(signalValue("latency_p95", 1500)).toBe("1.50 s");
  });
});
