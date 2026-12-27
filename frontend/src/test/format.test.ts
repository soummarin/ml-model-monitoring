import { url } from "../lib/api";
import { num, orderedMetrics, pct, pValue, words } from "../lib/format";

test("numbers keep aligned decimals and never invent a value", () => {
  expect(num(null)).toBe("n/a");
  expect(num(0.5)).toBe("0.500");
  expect(num(6)).toBe("6");
  expect(num(-0.527)).toBe("−0.527");
  expect(num(20489.7)).toBe("20,490");
  expect(num(0.00001)).toBe("1.0e-5");
  expect(pct(undefined)).toBe("n/a");
  expect(pct(0.4171)).toBe("41.7%");
});

test("small p-values are not shown as zero", () => {
  expect(pValue(1e-30)).toBe("< 0.001");
  expect(pValue(0.0131)).toBe("0.013");
});

test("metrics follow the conventional order whatever order the API sends", () => {
  expect(orderedMetrics({ f1: 1, recall: 1, accuracy: 1 })).toEqual(["accuracy", "recall", "f1"]);
});

test("empty filters are left out of request URLs", () => {
  expect(url("/alerts", { status: "", kind: undefined, limit: 5 })).toBe("/api/v1/alerts?limit=5");
  expect(words("data_drift")).toBe("Data drift");
});
