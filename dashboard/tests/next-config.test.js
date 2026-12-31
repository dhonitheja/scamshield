// Gzip makes Next.js buffer the proxied /api/events SSE stream, so browsers (which always send
// Accept-Encoding: gzip) got no live call updates. Keep compression off.
import { expect, test } from "vitest";
import config from "../next.config.mjs";

test("caregiver and vault pages prohibit framing and referrer disclosure", async () => {
  const [rule] = await config.headers();
  expect(rule.source).toBe("/:path*");
  const headers = Object.fromEntries(rule.headers.map(h => [h.key, h.value]));
  expect(headers["Content-Security-Policy"]).toContain("frame-ancestors 'none'");
  expect(headers["Referrer-Policy"]).toBe("no-referrer");
  expect(config.poweredByHeader).toBe(false);
});

test("compression stays off so the live event stream is not buffered", async () => {
  expect(config.compress).toBe(false);
  expect(await config.rewrites()).toEqual([{ source: "/api/:path*", destination: "http://127.0.0.1:8000/api/:path*" }]);
});
