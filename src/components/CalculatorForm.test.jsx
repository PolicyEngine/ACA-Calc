// The calculator's links carry the earnings entered. $0 of earnings gets cards
// like any other income, so a link keeps it; a blank box leaves it out.
import { afterEach, describe, expect, test } from "bun:test";
import { buildShareableUrl, getLinkFromUrl } from "./CalculatorForm";

const REQUEST = {
  age_head: 40,
  age_spouse: null,
  dependent_ages: [],
  state: "PA",
  county: "Lebanon County",
  zip_code: "",
};

// The page's address, which the link helpers read from window.location.
const originalWindow = globalThis.window;
function at(hash = "") {
  globalThis.window = {
    location: { origin: "https://policyengine.org", pathname: "/us/aca-calc", hash },
  };
}
afterEach(() => {
  globalThis.window = originalWindow;
});

// The query of the link for some income on the "Your household" tab.
function linkQuery(income) {
  at();
  const hash = new URL(buildShareableUrl(REQUEST, { view: "impact", income })).hash;
  return new URLSearchParams(hash.slice(hash.indexOf("?") + 1));
}

// The income a link opens with.
function openedIncome(query) {
  at(`#calculator?age=40&state=PA&county=Lebanon+County&view=impact${query}`);
  return getLinkFromUrl().income;
}

describe("a link's income", () => {
  test("keeps $0", () => {
    expect(linkQuery(0).get("income")).toBe("0");
  });

  test("keeps $40,000", () => {
    expect(linkQuery(40_000).get("income")).toBe("40000");
  });

  test("is left out for a blank box", () => {
    expect(linkQuery(null).has("income")).toBe(false);
  });

  test("opens at $0 when the link asks for $0", () => {
    expect(openedIncome("&income=0")).toBe(0);
  });

  test("opens at the amount a link asks for", () => {
    expect(openedIncome("&income=40000")).toBe(40_000);
  });

  test("opens blank without an income, or with one that isn't a number or is below $0", () => {
    expect(openedIncome("")).toBeNull();
    expect(openedIncome("&income=abc")).toBeNull();
    expect(openedIncome("&income=-5")).toBeNull();
  });
});
