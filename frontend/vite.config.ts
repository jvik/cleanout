import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv } from "vite";

export default defineConfig(({ mode }) => {
  // Set CLEANOUT_API when vite runs in a container, where 127.0.0.1 is the container itself.
  const env = loadEnv(mode, ".", "CLEANOUT_");
  return {
    plugins: [react()],
    server: {
      port: 5173,
      strictPort: true,
      proxy: { "/api": env.CLEANOUT_API ?? "http://127.0.0.1:8484" },
    },
    build: {
      // The app is served with "default-src 'self'", which refuses data: URLs.
      assetsInlineLimit: 0,
    },
  };
});
