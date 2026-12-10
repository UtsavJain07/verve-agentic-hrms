// @vitest-environment node
import { describe, expect, it } from "vitest";

import { CLIENT_IP_HEADER, CLIENT_IP_SIGNATURE_HEADER, clientIpFrom, clientIpHeaders, signClientIp } from "@/lib/server/client-ip";
import { MAX_TRUSTED_PROXY_HOPS, readTrustedProxyHops } from "@/lib/server/config";

import { TEST_BFF_SECRET } from "../../support/session";

/*
 * The expected MAC was computed independently with Python, the API's language:
 *   hmac.new(b"test-bff-secret", b"203.0.113.7|1798000000", "sha256").hexdigest()
 */
const PYTHON_MAC = "b3f8ae5802c0cda4acb2cf7ed8e1fdd5b4150a88e703fcb4c43c963c976c34b4";

describe("signClientIp", () => {
  it("matches the API's HMAC for a fixed vector", () => {
    expect(signClientIp("203.0.113.7", TEST_BFF_SECRET, 1_798_000_000)).toBe(`t=1798000000,v1=${PYTHON_MAC}`);
  });

  it("changes with the address, the time and the secret", () => {
    const base = signClientIp("203.0.113.7", TEST_BFF_SECRET, 1_798_000_000);
    expect(signClientIp("203.0.113.8", TEST_BFF_SECRET, 1_798_000_000)).not.toBe(base);
    expect(signClientIp("203.0.113.7", TEST_BFF_SECRET, 1_798_000_001)).not.toBe(base);
    expect(signClientIp("203.0.113.7", "another-test-secret", 1_798_000_000)).not.toBe(base);
  });
});

describe("clientIpFrom", () => {
  it("believes no forwarded address without a trusted proxy", () => {
    expect(clientIpFrom(new Headers({ "x-forwarded-for": "203.0.113.7" }), 0)).toBeNull();
    expect(clientIpFrom(new Headers({ "x-real-ip": "203.0.113.7" }), 1)).toBeNull();
  });

  it("takes the entry the outermost trusted proxy appended, counted from the right", () => {
    expect(clientIpFrom(new Headers({ "x-forwarded-for": "203.0.113.7" }), 1)).toBe("203.0.113.7");
    expect(clientIpFrom(new Headers({ "x-forwarded-for": " 203.0.113.7 , 10.0.0.2" }), 2)).toBe("203.0.113.7");
    expect(clientIpFrom(new Headers({ "x-forwarded-for": "2001:db8::1" }), 1)).toBe("2001:db8::1");
  });

  it("ignores addresses the client wrote to the left of the proxy's", () => {
    // The client sent "X-Forwarded-For: 198.51.100.4"; the one trusted proxy appended what it saw.
    expect(clientIpFrom(new Headers({ "x-forwarded-for": "198.51.100.4, 203.0.113.7" }), 1)).toBe("203.0.113.7");
  });

  it("returns null without a valid address where the proxy's should be", () => {
    expect(clientIpFrom(new Headers(), 1)).toBeNull();
    expect(clientIpFrom(new Headers({ "x-forwarded-for": "203.0.113.7" }), 2)).toBeNull();
    expect(clientIpFrom(new Headers({ "x-forwarded-for": "unknown" }), 1)).toBeNull();
    expect(clientIpFrom(new Headers({ "x-forwarded-for": "203.0.113.7:4431" }), 1)).toBeNull();
  });
});

describe("clientIpHeaders", () => {
  const forwarded = new Headers({ "x-forwarded-for": "203.0.113.7" });

  it("sends the address and its signature, timed in whole seconds", () => {
    const headers = clientIpHeaders(forwarded, TEST_BFF_SECRET, 1_798_000_000_999, 1);
    expect(headers).toEqual({
      [CLIENT_IP_HEADER]: "203.0.113.7",
      [CLIENT_IP_SIGNATURE_HEADER]: `t=1798000000,v1=${PYTHON_MAC}`,
    });
  });

  it("sends neither header without an address, a trusted proxy or a secret", () => {
    expect(clientIpHeaders(new Headers(), TEST_BFF_SECRET, Date.now(), 1)).toEqual({});
    expect(clientIpHeaders(forwarded, TEST_BFF_SECRET, Date.now(), 0)).toEqual({});
    expect(clientIpHeaders(forwarded, null, Date.now(), 1)).toEqual({});
  });
});

describe("readTrustedProxyHops", () => {
  it("is 0 unless set to a whole number", () => {
    expect(readTrustedProxyHops({})).toBe(0);
    expect(readTrustedProxyHops({ TRUSTED_PROXY_HOPS: "" })).toBe(0);
    expect(readTrustedProxyHops({ TRUSTED_PROXY_HOPS: "one" })).toBe(0);
    expect(readTrustedProxyHops({ TRUSTED_PROXY_HOPS: "-1" })).toBe(0);
    expect(readTrustedProxyHops({ TRUSTED_PROXY_HOPS: "1.5" })).toBe(0);
  });

  it("reads the number of proxies, up to a sane maximum", () => {
    expect(readTrustedProxyHops({ TRUSTED_PROXY_HOPS: " 1 " })).toBe(1);
    expect(readTrustedProxyHops({ TRUSTED_PROXY_HOPS: "2" })).toBe(2);
    expect(readTrustedProxyHops({ TRUSTED_PROXY_HOPS: "99" })).toBe(MAX_TRUSTED_PROXY_HOPS);
  });
});
