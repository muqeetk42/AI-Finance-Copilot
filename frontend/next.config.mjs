/**
 * Next.js configuration for Finance Copilot V1.0 (Phase 7).
 *
 * - Enables React Strict Mode.
 * - Supports optional same-origin API proxying via `BACKEND_INTERNAL_URL` so hosted
 *   deployments can set `NEXT_PUBLIC_API_BASE_URL=/api` and keep SameSite=Lax Secure
 *   HttpOnly session cookies strictly same-origin without cross-site cookie issues.
 * - Attaches defensive browser security headers across pages.
 *
 * @type {import('next').NextConfig}
 */
const backendInternalUrl = (process.env.BACKEND_INTERNAL_URL || "").trim().replace(/\/+$/, "");

const nextConfig = {
  reactStrictMode: true,
  async rewrites() {
    if (!backendInternalUrl) {
      return [];
    }
    return [
      {
        source: "/api/:path*",
        destination: `${backendInternalUrl}/:path*`,
      },
    ];
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
        ],
      },
    ];
  },
};

export default nextConfig;
