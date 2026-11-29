import type { NextConfig } from "next";

const backend = process.env.BACKEND_URL || "http://localhost:8000";

const nextConfig: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  // The default 30 s proxy timeout cut off slow AI answers (Gemini often needs 20-60 s): allow 2 minutes.
  experimental: { proxyTimeout: 120_000 },
  // Same-origin API: the browser talks to /api/* on the frontend host, Next proxies to FastAPI.
  // This keeps auth cookies first-party (httpOnly, SameSite=Lax) and enables the CSRF double-submit cookie.
  // Old sections merged into /rewards (quests, streaks, shop, achievements, XP history)
  async redirects() {
    return [
      { source: "/gamification", destination: "/rewards?tab=quests", permanent: false },
      { source: "/achievements", destination: "/rewards?tab=achievements", permanent: false },
    ];
  },
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${backend}/api/:path*` }];
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
        ],
      },
      { source: "/sw.js", headers: [{ key: "Cache-Control", value: "no-cache" }, { key: "Service-Worker-Allowed", value: "/" }] },
    ];
  },
};

export default nextConfig;
