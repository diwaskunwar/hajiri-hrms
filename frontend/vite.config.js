import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

const api = process.env.API_URL ?? 'http://localhost:3000';

// Django serves the production build (dist/) itself: it answers index.html for every page address, and
// WhiteNoise serves the rest of the folder at the site root: /assets/* (content-hashed, cached for a year), sw.js,
// the manifest and the icons.
export default defineConfig({
  plugins: [react()],
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  server: {
    port: 5173,
    // Keep the browser's Host header: Django refuses cookie writes whose Origin does not match the host it sees.
    proxy: {
      '/api': { target: api, changeOrigin: false },
      '/health': { target: api, changeOrigin: false },
    },
  },
  build: {
    sourcemap: false,
    assetsDir: 'assets',
    chunkSizeWarningLimit: 800,
  },
});
