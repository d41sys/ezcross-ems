import withBundleAnalyzerSetup from '@next/bundle-analyzer'
const withBundleAnalyzer = withBundleAnalyzerSetup({ enabled: process.env.ANALYZE === 'true', openAnalyzer: false })

/** @type {import('next').NextConfig} */

const apiUrl = (process.env.API_URL ?? 'http://localhost:8000')
  .trim().replace(/\/+$/, '').replace(/(?:\/api\/v1)+$/, '')

// ezc-server WebSocket (agent wire source); not allowed when the drawer is built for the REST source.
const ezcWireUrl =
  process.env.NEXT_PUBLIC_EZC_WIRE_SOURCE === '0' || process.env.NEXT_PUBLIC_EZC_WIRE_SOURCE === 'false'
    ? ''
    : ` ${process.env.NEXT_PUBLIC_EZC_SERVER_URL || 'ws://127.0.0.1:8787'}`

// Report-only CSP — tighten to enforced once violations are reviewed
const cspReportOnly = [
  "default-src 'self'",
  // Next.js requires unsafe-inline for its runtime style injection; Google Fonts CSS may be requested by static design assets or browser tooling.
  "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
  // unsafe-eval required by Next.js dev mode; tighten in prod via nonce when ready
  "script-src 'self' 'unsafe-inline' 'unsafe-eval'",
  // Map view: OpenFreeMap tiles, 3DBAG buildings and submit-only OpenStreetMap address search.
  `connect-src 'self' https://api.open-meteo.com https://tiles.openfreemap.org https://data.3dbag.nl https://nominatim.openstreetmap.org${ezcWireUrl}`,
  // MapLibre draws its tiles in a worker it starts from a blob
  "worker-src 'self' blob:",
  // OpenStreetMap tiles for Leaflet
  "img-src 'self' data: blob: https://*.tile.openstreetmap.org",
  "font-src 'self' https://fonts.gstatic.com",
  "frame-src 'none'",
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
  "frame-ancestors 'none'",
].join('; ')

const nextConfig = {
  reactStrictMode: true,
  // The dev badge sits on the bottom-left canvas controls; build errors still show as an overlay.
  devIndicators: false,
  // Self-contained server bundle: the desktop app runs it (desktop/electron/main.js).
  output: 'standalone',

  // Legacy /dashboard/* URLs (redirect-only routes need no page, loading or error file).
  async redirects() {
    return [
      { source: '/dashboard/visualization', destination: '/dashboard', permanent: false },
      // Datasets and Docs are application tabs now; their old URLs open the tab.
      { source: '/datasets', destination: '/dashboard/library/datasets', permanent: false },
      { source: '/docs', destination: '/dashboard/library/documents', permanent: false },
      { source: '/compliance', destination: '/dashboard/library/documents?tab=compliance', permanent: false },
      { source: '/workspaces/new', destination: '/workspaces?create=1', permanent: false },
      { source: '/demonstrations', destination: '/optimization', permanent: false },
      // Forecast run results moved from /runs/<id> to /result/<id>.
      { source: '/forecasting/:taskId/runs/:runId', destination: '/forecasting/:taskId/result/:runId', permanent: false },
      { source: '/demonstrations/:path*', destination: '/optimization/:path*', permanent: false },
      ...['visualization', 'compare', 'comparison'].map((section) => ({
        source: `/dashboard/environments/:id/${section}`,
        destination: `/environments/:id/${section}`,
        permanent: false,
      })),
    ]
  },

  async rewrites() {
    return [{ source: '/api/v1/:path*', destination: `${apiUrl}/api/v1/:path*` }]
  },

  images: {
    formats: ['image/avif', 'image/webp'],
  },

  async headers() {
    return [
      {
        source: '/(.*)',
        headers: [
          {
            key: 'Content-Security-Policy-Report-Only',
            value: cspReportOnly,
          },
          { key: 'X-Frame-Options', value: 'DENY' },
          { key: 'X-Content-Type-Options', value: 'nosniff' },
          { key: 'Referrer-Policy', value: 'strict-origin-when-cross-origin' },
          {
            key: 'Permissions-Policy',
            value: 'camera=(), microphone=(), geolocation=()',
          },
        ],
      },
    ]
  },

  experimental: {
    // FastAPI accepts 50 MiB files, plus the multipart envelope. SSE sends a heartbeat every 30 s.
    proxyClientMaxBodySize: '51mb',
    proxyTimeout: 120_000,
    optimizePackageImports: [
      'lucide-react',
      'framer-motion',
      '@solar-icons/react',
      'echarts',
      '@xyflow/react',
      '@radix-ui/react-dialog',
      '@radix-ui/react-dropdown-menu',
      '@radix-ui/react-select',
      '@radix-ui/react-tabs',
      '@radix-ui/react-tooltip',
      '@radix-ui/react-avatar',
      '@radix-ui/react-separator',
    ],
  },
}

export default withBundleAnalyzer(nextConfig)
