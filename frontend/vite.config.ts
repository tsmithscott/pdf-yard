import { defineConfig } from "vite";

export default defineConfig({
  build: { outDir: "dist", emptyOutDir: true },
  server: {
    // `npm run dev` talks to a backend started with `uvicorn app.main:app --port 8000`
    proxy: { "/api": "http://localhost:8000" },
  },
});
