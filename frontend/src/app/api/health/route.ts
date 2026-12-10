import { connection } from "next/server";

/** The container health check: a 200 means this web server is up and answering. */
export async function GET(): Promise<Response> {
  // Answer per request: a prerendered copy would be cached, and a cached
  // health check proves nothing about the running server.
  await connection();
  return Response.json({ status: "ok", service: "web" }, { headers: { "cache-control": "no-store" } });
}
