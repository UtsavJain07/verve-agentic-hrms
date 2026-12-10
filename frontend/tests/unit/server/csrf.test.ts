// @vitest-environment node
import { describe, expect, it } from "vitest";

import { CSRF_HEADER, csrfViolation } from "@/lib/server/csrf";
import { isLocalHttp, requestOrigin } from "@/lib/server/request-origin";

const SITE = "http://localhost:3000";

function request(method: string, headers: Record<string, string> = {}, url = `${SITE}/api/proxy/people`): Request {
  return new Request(url, { method, headers });
}

describe("csrfViolation", () => {
  it("lets reads through without any header", () => {
    expect(csrfViolation(request("GET"))).toBeNull();
    expect(csrfViolation(request("HEAD"))).toBeNull();
  });

  it.each(["POST", "PUT", "PATCH", "DELETE"])("accepts a same-origin %s that carries the header", (method) => {
    expect(csrfViolation(request(method, { [CSRF_HEADER]: "1", origin: SITE }))).toBeNull();
  });

  it.each(["POST", "PUT", "PATCH", "DELETE"])("refuses a %s without the header", (method) => {
    expect(csrfViolation(request(method, { origin: SITE }))).toMatch(/X-Verve-CSRF/);
  });

  it("refuses any header value other than 1", () => {
    expect(csrfViolation(request("POST", { [CSRF_HEADER]: "true", origin: SITE }))).toMatch(/X-Verve-CSRF/);
  });

  it("refuses a missing, opaque or foreign Origin", () => {
    expect(csrfViolation(request("POST", { [CSRF_HEADER]: "1" }))).toMatch(/this site/);
    expect(csrfViolation(request("POST", { [CSRF_HEADER]: "1", origin: "null" }))).toMatch(/this site/);
    expect(csrfViolation(request("POST", { [CSRF_HEADER]: "1", origin: "https://evil.example" }))).toMatch(/this site/);
    // Another port is another origin.
    expect(csrfViolation(request("POST", { [CSRF_HEADER]: "1", origin: "http://localhost:3001" }))).toMatch(/this site/);
  });

  it("compares against the address the browser used when a proxy forwards the request", () => {
    const forwarded = request(
      "POST",
      { [CSRF_HEADER]: "1", origin: "https://verve.example.com", "x-forwarded-proto": "https", "x-forwarded-host": "verve.example.com" },
      "http://10.0.0.5:3000/api/auth/login",
    );
    expect(csrfViolation(forwarded)).toBeNull();
  });
});

describe("request origin", () => {
  it("falls back from forwarded headers to the Host header and the URL", () => {
    expect(requestOrigin(request("GET"))).toBe(SITE);
    expect(requestOrigin(request("GET", { host: "localhost:53000" }))).toBe("http://localhost:53000");
    expect(requestOrigin(request("GET", { "x-forwarded-proto": "https, http", "x-forwarded-host": "a.example, b" }))).toBe(
      "https://a.example",
    );
  });

  it("treats only plain http on this machine as local", () => {
    expect(isLocalHttp(request("GET"))).toBe(true);
    expect(isLocalHttp(request("GET", {}, "http://127.0.0.1:53000/"))).toBe(true);
    expect(isLocalHttp(request("GET", { "x-forwarded-proto": "https" }))).toBe(false);
    expect(isLocalHttp(request("GET", {}, "http://verve.example.com/"))).toBe(false);
  });
});
