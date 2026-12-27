/** SYNTHETIC data for the end-to-end test. Seeded, so every run uses the same values. */
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

export const dir = mkdtempSync(join(tmpdir(), "modelpulse-e2e-"));

function rng(seed: number) {
  return () => {
    seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** `shift` moves the income feature and leaves the true outcome alone. */
export function rows(n: number, seed: number, shift = 0) {
  const r = rng(seed);
  return Array.from({ length: n }, () => {
    const z = Math.sqrt(-2 * Math.log(1 - r())) * Math.cos(2 * Math.PI * r());
    const plan = r() < 0.6 ? "basic" : "pro";
    const actual = z + (plan === "pro" ? 0.5 : -0.5) + (r() - 0.5) > 0 ? "yes" : "no";
    return { income: 50 + 10 * (z + shift), age: 20 + Math.floor(r() * 50), plan, actual };
  });
}

/** Two simple scorers standing in for two released model versions. */
export const scorers = {
  "1.0.0": (income: number, plan: string) => (income - 50) / 10 + (plan === "pro" ? 0.5 : -0.5),
  "2.0.0": (income: number) => (income - 50) / 10,
};

export function save(name: string, records: Record<string, unknown>[]) {
  const head = Object.keys(records[0]!);
  const path = join(dir, name);
  writeFileSync(path, [head, ...records.map((x) => head.map((h) => x[h]))].join("\n"));
  return path;
}

export function production(
  version: keyof typeof scorers,
  data: ReturnType<typeof rows>,
  prefix: string,
  start: Date,
) {
  return data.map(({ income, age, plan }, i) => {
    const p = 1 / (1 + Math.exp(-3 * scorers[version](income, plan)));
    return {
      prediction_id: `${prefix}${i}`,
      timestamp: new Date(start.getTime() + i * 1000).toISOString(),
      prediction: p > 0.5 ? "yes" : "no",
      confidence: Math.max(p, 1 - p),
      latency_ms: version === "1.0.0" ? 4 : 2,
      income,
      age,
      plan,
    };
  });
}
