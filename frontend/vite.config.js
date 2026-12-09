import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

const allowedHostsExtra = (process.env.VITE_ALLOWED_HOSTS || '')
  .split(',')
  .map((h) => h.trim())
  .filter(Boolean);

export default defineConfig({
  plugins: [react()],
  server: {
    // Public dev hostname (e.g. behind host Caddy → docker-compose-not-host.dev.yml).
    // Add more via VITE_ALLOWED_HOSTS in .env_dev (comma-separated).
    allowedHosts: ['localhost', '127.0.0.1', ...allowedHostsExtra],

    // File watching inside Docker on Windows can miss changes because
    // the underlying filesystem notifications don’t propagate across
    // the bind mount.  Enabling polling ensures hot‑reload works.
    watch: {
      usePolling: true,
      interval: 100,
    },

    proxy: {
      // LinkedIn live login streams the account's browser over a WebSocket
      // served by the LinkedIn worker (must come before the generic /api rule).
      '/api/linkedin/live-login': {
        target: process.env.VITE_LINKEDIN_WORKER_URL || 'http://localhost:8100',
        changeOrigin: true,
        ws: true,
      },
      // During development proxy API requests to the backend.  The target
      // can be overridden by the VITE_API_URL environment variable which
      // is helpful when running inside Docker compose (the backend lives on a
      // different container and is reachable by its service name).  If no
      // variable is set we fall back to localhost so ordinary `npm run dev`
      // on the host continues to work.
      '/api': {
        target: process.env.VITE_API_URL || 'http://localhost:8000',
        changeOrigin: true,
      },
      '/oauth': {
        target: process.env.VITE_API_URL || 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  }
});
