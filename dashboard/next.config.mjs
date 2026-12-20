const apiOrigin = new URL(process.env.BACKEND_ORIGIN || "http://127.0.0.1:8000").origin;

// eslint-disable-next-line import/no-anonymous-default-export
export default {
  // Gzip buffers the proxied /api/events SSE stream, so browsers (which always accept gzip) saw no live updates.
  compress: false,
  async rewrites() {
    return [{ source: "/api/:path*", destination: apiOrigin + "/api/:path*" }];
  },
};
