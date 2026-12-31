const apiOrigin = new URL(process.env.BACKEND_ORIGIN || "http://127.0.0.1:8000").origin;

// eslint-disable-next-line import/no-anonymous-default-export
export default {
  poweredByHeader: false,
  async headers() {
    return [{ source: "/:path*", headers: [
      { key: "Content-Security-Policy", value: "frame-ancestors 'none'; base-uri 'none'; object-src 'none'; form-action 'self'" },
      { key: "X-Frame-Options", value: "DENY" },
      { key: "X-Content-Type-Options", value: "nosniff" },
      { key: "Referrer-Policy", value: "no-referrer" },
      { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
    ] }];
  },
  // Gzip buffers the proxied /api/events SSE stream, so browsers (which always accept gzip) saw no live updates.
  compress: false,
  async redirects() {
    return process.env.VAULT_LAB === "1" ? [{ source: "/", destination: "/vault", permanent: false }] : [];
  },
  async rewrites() {
    const routes = process.env.VAULT_LAB === "1" ? [] : [{ source: "/api/:path*", destination: apiOrigin + "/api/:path*" }];
    if (process.env.VAULT_ORIGIN) {
      const origin = new URL(process.env.VAULT_ORIGIN).origin;
      routes.push({ source: "/vault-api/:path*", destination: origin + "/vault-api/:path*" });
    }
    return routes;
  },
};
