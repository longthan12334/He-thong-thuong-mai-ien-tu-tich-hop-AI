/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  devIndicators: false,
  output: 'standalone',
  async rewrites() {
    // Only expose the customer API; never proxy cloud configuration endpoints.
    const base = process.env.STYLIST_INTERNAL_URL?.replace(/\/+$/, '');
    if (!base) return [];
    const paths = ['health', 'api/ai/status', 'api/ai/starter', 'api/ai/chat',
      'api/ai/product/:id', 'api/ai/swap'];
    return paths.map(path => ({
      source: `/stylist-api/${path}`,
      destination: `${base}/${path}`,
    }));
  },
  images: {
    unoptimized: true,
  },
};

export default nextConfig;
