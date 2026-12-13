import { describe, expect, it } from "vitest";

import { ctcInWords, formatRupeeInput, groupIndian, parseRupees, rupeeProblem } from "@/lib/recruiting/offers";

describe("rupees as people type them", () => {
  it("groups digits as amounts are written in India", () => {
    expect(groupIndian("0")).toBe("0");
    expect(groupIndian("999")).toBe("999");
    expect(groupIndian("1000")).toBe("1,000");
    expect(groupIndian("100000")).toBe("1,00,000");
    expect(groupIndian("1850000")).toBe("18,50,000");
    expect(groupIndian("123456789")).toBe("12,34,56,789");
    expect(groupIndian("1234567890")).toBe("1,23,45,67,890");
  });

  it("takes an amount with or without commas, spaces and the rupee sign", () => {
    expect(parseRupees("1850000")).toBe("1850000.00");
    expect(parseRupees("18,50,000")).toBe("1850000.00");
    expect(parseRupees("₹ 18,50,000")).toBe("1850000.00");
    expect(parseRupees("1,850,000")).toBe("1850000.00");
    expect(parseRupees(" 18 50 000 ")).toBe("1850000.00");
    expect(parseRupees("1850000.5")).toBe("1850000.50");
    expect(parseRupees("001850000")).toBe("1850000.00");
    expect(parseRupees("0.75")).toBe("0.75");
    expect(parseRupees("9999999999.99")).toBe("9999999999.99");
  });

  it("says what is wrong with anything else", () => {
    expect(rupeeProblem("")).toBe("Enter the annual CTC in rupees.");
    expect(rupeeProblem(" ₹ , ")).toBe("Enter the annual CTC in rupees.");
    expect(rupeeProblem("18 lakh")).toBe("Enter an amount in rupees, such as 18,50,000.");
    expect(rupeeProblem("-1850000")).toBe("Enter an amount in rupees, such as 18,50,000.");
    expect(rupeeProblem("1850000.123")).toBe("Enter an amount in rupees, such as 18,50,000.");
    expect(rupeeProblem("1.85e6")).toBe("Enter an amount in rupees, such as 18,50,000.");
    expect(rupeeProblem("12345678901")).toBe("That amount is too large: check the number of zeros.");
    expect(rupeeProblem("0")).toBe("The CTC must be more than zero.");
    expect(rupeeProblem("0.00")).toBe("The CTC must be more than zero.");
    expect(rupeeProblem("18,50,000")).toBeNull();
    expect(rupeeProblem("0001850000")).toBeNull();
    expect(parseRupees("18 lakh")).toBeNull();
    expect(parseRupees("0")).toBeNull();
  });

  it("shows a saved amount back in the box", () => {
    expect(formatRupeeInput("1850000.00")).toBe("18,50,000");
    expect(formatRupeeInput("1850000.50")).toBe("18,50,000.50");
    expect(formatRupeeInput("1850000.5")).toBe("18,50,000.50");
    expect(formatRupeeInput("1850000")).toBe("18,50,000");
  });

  it("reads the amount back a year and a month at a time", () => {
    expect(ctcInWords("18,50,000")).toBe("₹18,50,000 a year, about ₹1,54,167 a month.");
    expect(ctcInWords("1200000")).toBe("₹12,00,000 a year, about ₹1,00,000 a month.");
    expect(ctcInWords("")).toBeNull();
    expect(ctcInWords("eighteen lakh")).toBeNull();
  });
});
