const apiOrigin = new URL(process.env.BACKEND_ORIGIN || "http://127.0.0.1:8000").origin;

export default {
  async rewrites() {
    return [{ source: "/api/:path*", destination: apiOrigin + "/api/:path*" }];
  },
};
