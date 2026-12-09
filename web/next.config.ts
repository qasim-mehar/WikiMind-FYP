import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // The dev server is opened as http://127.0.0.1:8000, but Next's canonical
  // dev origin is localhost; without this it blocks /_next/hmr and other dev
  // resources, which breaks client-side interactivity.
  allowedDevOrigins: ["127.0.0.1"],
};

export default nextConfig;
