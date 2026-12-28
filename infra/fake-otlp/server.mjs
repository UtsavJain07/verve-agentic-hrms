// A fake Langfuse OTLP receiver for the end-to-end trace check. It runs beside the API in the
// e2e overlay (on the web image's own Node, no packages) and keeps everything in memory:
//
//   POST /api/public/otel/v1/traces   records an export after checking its OTLP/JSON shape (the
//                                     required keys, ids of 32 and 16 lower-case hex characters,
//                                     times as strings of digits, typed attribute values); a body
//                                     of the wrong shape is answered 400 and its problems kept
//   GET  /project/<id>/traces/<hex>   "Trace <hex>: <n> spans", the spans received for that trace:
//                                     the page the Inspector's "Open in Langfuse" opens
//   GET  /e2e/received                what was received, as JSON, for the spec to read back: the
//                                     export count, the shape problems, and each accepted export's
//                                     headers (the Authorization value masked) and body text
//
// It is the twin of backend/tests/testkit/otlp.py and checks the same shape. It never logs a
// request: the exports carry the test's key.

import { createServer } from "node:http";

const HOST = process.env.FAKE_OTLP_HOST || "0.0.0.0";
const PORT = Number(process.env.FAKE_OTLP_PORT || 4318);

const TRACES_PATH = "/api/public/otel/v1/traces";
const RECEIVED_PATH = "/e2e/received";
const TRACE_PAGE = /^\/project\/([A-Za-z0-9_-]{1,100})\/traces\/([0-9a-f]{32})$/;
const TRACE_ID = /^[0-9a-f]{32}$/;
const SPAN_ID = /^[0-9a-f]{16}$/;
const DIGITS = /^[0-9]+$/;
const INTEGER_TEXT = /^-?[0-9]+$/;
const TYPED_VALUES = new Set(["stringValue", "intValue", "boolValue", "doubleValue"]);
const SPAN_KEYS = ["traceId", "spanId", "name", "kind", "startTimeUnixNano", "endTimeUnixNano", "attributes", "status"];

/** A body larger than this is refused unread: an export batch is a few kilobytes. */
const MAX_BODY_BYTES = 5 * 1024 * 1024;
/** The most exports kept; past it the oldest go, so a long run cannot fill the memory. */
const MAX_EXPORTS = 5000;
/** The most shape problems kept. */
const MAX_PROBLEMS = 1000;

const state = { requests: 0, exports: [], problems: [] };

function isObject(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function attributeProblems(attributes, owner) {
  if (!Array.isArray(attributes)) {
    return [`a ${owner} has no attributes list`];
  }
  const problems = [];
  for (const item of attributes) {
    const value = isObject(item) ? item.value : undefined;
    if (!isObject(item) || typeof item.key !== "string") {
      problems.push(`a ${owner} attribute has no key`);
    } else if (!isObject(value) || Object.keys(value).length !== 1 || !TYPED_VALUES.has(Object.keys(value)[0])) {
      problems.push(`${owner} attribute ${item.key} has no single typed value`);
    } else if ("intValue" in value && !(typeof value.intValue === "string" && INTEGER_TEXT.test(value.intValue))) {
      problems.push(`${owner} attribute ${item.key} has an intValue that is not text`);
    }
  }
  return problems;
}

function spanProblems(span) {
  if (!isObject(span)) {
    return ["a span is not an object"];
  }
  const missing = SPAN_KEYS.filter((key) => !(key in span));
  if (missing.length > 0) {
    return [`a span lacks ${missing.join(", ")}`];
  }
  const problems = [];
  if (typeof span.traceId !== "string" || !TRACE_ID.test(span.traceId)) {
    problems.push("a trace id is not 32 lower-case hex characters");
  }
  if (typeof span.spanId !== "string" || !SPAN_ID.test(span.spanId)) {
    problems.push("a span id is not 16 lower-case hex characters");
  }
  const parent = span.parentSpanId;
  if (parent !== undefined && parent !== null && !(typeof parent === "string" && SPAN_ID.test(parent))) {
    problems.push("a parent span id is not 16 lower-case hex characters");
  }
  for (const key of ["startTimeUnixNano", "endTimeUnixNano"]) {
    if (typeof span[key] !== "string" || !DIGITS.test(span[key])) {
      problems.push(`${key} is not a string of digits`);
    }
  }
  if (!Number.isInteger(span.kind) || !isObject(span.status)) {
    problems.push("a span's kind or status has the wrong type");
  } else if (!Number.isInteger(span.status.code)) {
    problems.push("a status has no numeric code");
  }
  return [...problems, ...attributeProblems(span.attributes, "span")];
}

/** What is wrong with an OTLP/JSON traces body; empty when it has the right shape. */
function otlpProblems(body) {
  if (!isObject(body) || !Array.isArray(body.resourceSpans)) {
    return ["the body has no resourceSpans list"];
  }
  const problems = [];
  for (const resource of body.resourceSpans) {
    if (!isObject(resource)) {
      problems.push("a resourceSpans entry is not an object");
      continue;
    }
    const attributes = isObject(resource.resource) ? resource.resource.attributes : undefined;
    problems.push(...attributeProblems(attributes, "resource"));
    if (!Array.isArray(resource.scopeSpans)) {
      problems.push("a resource has no scopeSpans list");
      continue;
    }
    for (const scope of resource.scopeSpans) {
      if (!isObject(scope) || !Array.isArray(scope.spans)) {
        problems.push("a scope has no spans list");
        continue;
      }
      for (const span of scope.spans) {
        problems.push(...spanProblems(span));
      }
    }
  }
  return problems;
}

/** Every span of an accepted export. */
function spansOf(body) {
  return body.resourceSpans.flatMap((resource) => resource.scopeSpans.flatMap((scope) => scope.spans));
}

/** "Bearer …": the scheme alone, so the read-back shows how the export signed in but never with what. */
function maskedCredentials(text) {
  const scheme = /^([A-Za-z]+)\s+\S/.exec(text);
  return scheme === null ? "…" : `${scheme[1]} …`;
}

/** The request's headers in lower case, the Authorization value masked: the spec never needs the key. */
function keptHeaders(request) {
  const headers = {};
  for (const [name, value] of Object.entries(request.headers)) {
    const text = Array.isArray(value) ? value.join(", ") : String(value);
    headers[name.toLowerCase()] = name.toLowerCase() === "authorization" ? maskedCredentials(text) : text;
  }
  return headers;
}

function send(response, status, body, contentType = "text/plain; charset=utf-8", extra = {}) {
  const bytes = Buffer.from(body, "utf8");
  response.writeHead(status, { "Content-Type": contentType, "Content-Length": bytes.length, "Cache-Control": "no-store", ...extra });
  response.end(bytes);
}

function readBody(request) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let size = 0;
    request.on("data", (chunk) => {
      size += chunk.length;
      if (size > MAX_BODY_BYTES) {
        reject(new Error("too large"));
        request.destroy();
        return;
      }
      chunks.push(chunk);
    });
    request.on("end", () => resolve(Buffer.concat(chunks)));
    request.on("error", reject);
  });
}

function keep(list, items, limit) {
  list.push(...items);
  if (list.length > limit) {
    list.splice(0, list.length - limit);
  }
}

async function receiveExport(request, response) {
  let raw;
  try {
    raw = await readBody(request);
  } catch {
    send(response, 413, "");
    return;
  }
  state.requests += 1;
  const text = raw.toString("utf8");
  let body = null;
  try {
    body = JSON.parse(text);
  } catch {
    body = null;
  }
  const found = otlpProblems(body);
  if (found.length > 0) {
    keep(state.problems, found, MAX_PROBLEMS);
    send(response, 400, "{}", "application/json");
    return;
  }
  keep(state.exports, [{ headers: keptHeaders(request), body, raw: text }], MAX_EXPORTS);
  send(response, 200, "{}", "application/json");
}

function tracePage(response, traceHex) {
  const count = state.exports.reduce((sum, item) => sum + spansOf(item.body).filter((span) => span.traceId === traceHex).length, 0);
  send(response, 200, `Trace ${traceHex}: ${count} spans`);
}

function received(response) {
  const exports = state.exports.map((item) => ({ headers: item.headers, raw: item.raw }));
  send(response, 200, JSON.stringify({ requests: state.requests, problems: state.problems, exports }), "application/json");
}

async function handle(request, response) {
  const path = new URL(request.url ?? "/", "http://receiver.invalid").pathname;
  if (request.method === "POST" && path === TRACES_PATH) {
    await receiveExport(request, response);
    return;
  }
  if (request.method === "GET" || request.method === "HEAD") {
    const page = TRACE_PAGE.exec(path);
    if (page !== null) {
      tracePage(response, page[2]);
      return;
    }
    if (path === RECEIVED_PATH) {
      received(response);
      return;
    }
  }
  request.resume();
  send(response, 404, "");
}

const server = createServer((request, response) => {
  handle(request, response).catch(() => {
    if (!response.headersSent) {
      send(response, 500, "");
    }
  });
});

server.listen(PORT, HOST, () => {
  process.stdout.write(`fake OTLP receiver listening on ${HOST}:${PORT}\n`);
});

// Stop at once when the container stops; the receiver keeps nothing worth flushing.
for (const signal of ["SIGTERM", "SIGINT"]) {
  process.on(signal, () => {
    server.close(() => process.exit(0));
    setTimeout(() => process.exit(0), 1000).unref();
  });
}
