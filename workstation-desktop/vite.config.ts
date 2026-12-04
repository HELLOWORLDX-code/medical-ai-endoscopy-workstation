import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  clearScreen: false,
  server: {
    strictPort: true,
    port: 1420,
    host: "127.0.0.1",
    proxy: { "/api": { target: "http://127.0.0.1:8765", changeOrigin: false } }
  },
  resolve: { alias: { "@": "/src" } },
  envPrefix: ["VITE_", "TAURI_"],
  build: {
    target: "es2021",
    minify: "esbuild",
    rollupOptions: {
      output: {
        // The spatial-map viewer is already lazy. Keep the rendering engine in
        // its own cacheable chunk so opening it does not parse one large bundle.
        manualChunks: { three: ["three"] },
      },
    },
  }
});
