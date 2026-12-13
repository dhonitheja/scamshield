// Gzip makes Next.js buffer the proxied /api/events SSE stream, so browsers (which always send
// Accept-Encoding: gzip) got no live call updates. Keep compression off.
import { expect, test } from "vitest";
import config from "../next.config.mjs";

test("compression stays off so the live event stream is not buffered", async () => {
  expect(config.compress).toBe(false);
  expect(await config.rewrites()).toEqual([{ source: "/api/:path*", destination: "http://127.0.0.1:8000/api/:path*" }]);
});
