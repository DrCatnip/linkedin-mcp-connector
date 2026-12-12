import { defineConfig } from "vite";
import { readFileSync } from "node:fs";
export default defineConfig({
  base: "/static/ui/",
  envDir: false,
  plugins: [
    {
      name: "notices",
      generateBundle() {
        for (const pkg of [
          "@fontsource-variable/manrope",
          "@fontsource-variable/newsreader",
          "@fontsource/ibm-plex-mono",
          "lucide",
        ]) {
          this.emitFile({
            type: "asset",
            fileName: pkg.split("/").pop() + "-LICENSE.txt",
            source: readFileSync("node_modules/" + pkg + "/LICENSE"),
          });
        }
      },
    },
  ],
  build: {
    outDir: "../static/ui",
    emptyOutDir: true,
    assetsInlineLimit: 0,
    rolldownOptions: {
      input: "src/main.ts",
      output: {
        entryFileNames: "app.js",
        assetFileNames: (asset) =>
          asset.names[0]?.endsWith(".css")
            ? "app.css"
            : "[name]-[hash][extname]",
      },
    },
  },
});
