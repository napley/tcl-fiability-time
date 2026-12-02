// En développement, Next n'accepte les ressources internes (rechargement à chaud)
// que depuis localhost : ajouter ici les adresses par lesquelles on ouvre le site,
// séparées par des virgules (ex. NEXT_ALLOWED_DEV_ORIGINS=192.168.1.10).
const allowedDevOrigins = (process.env.NEXT_ALLOWED_DEV_ORIGINS ?? "")
  .split(",")
  .map((origin) => origin.trim())
  .filter(Boolean);

/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  distDir: process.env.NEXT_BUILD_DIR || ".next",
  allowedDevOrigins,
};

export default nextConfig;