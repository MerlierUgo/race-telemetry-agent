import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Polling du système de fichiers : indispensable sous Windows (bind mount Docker sans
// événements inotify). Désactivable via VITE_USE_POLLING=false (WSL2, Linux, macOS).
const usePolling = (process.env.VITE_USE_POLLING ?? "true").toLowerCase() === "true";

// URL du backend vue depuis le serveur Vite (dans Docker : le service `backend`).
const backendUrl = process.env.BACKEND_URL ?? "http://localhost:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    host: "0.0.0.0",
    port: 5173,
    strictPort: true,
    watch: { usePolling, interval: 300 },
    // Le navigateur appelle /api/* sur l'origine du frontend : pas de CORS, pas d'URL en dur.
    proxy: {
      "/api": {
        target: backendUrl,
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ""),
      },
    },
  },
});
