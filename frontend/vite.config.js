import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig(() => {
  if (process.env.KPULLA6_STAGING === "1") {
    process.env.VITE_API_BASE_URL = "";
  }

  return {
    plugins: [react()],
    define:
      process.env.KPULLA6_STAGING === "1"
        ? { "import.meta.env.VITE_API_BASE_URL": JSON.stringify("") }
        : {},
    server: {
      host: true,
      port: 5173,
      allowedHosts: [
        'showdown-velvet-stipulate.ngrok-free.dev',
      ],
      proxy: {
        "/api": {
          target: "http://localhost:8000",
          changeOrigin: true,
        },
        "/accounts": {
          target: "http://localhost:8000",
          changeOrigin: true,
        },
      },
    },
    test: {
      environment: "jsdom",
      globals: true,
      setupFiles: "./src/setupTests.js",
    },
  };
});
