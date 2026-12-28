import { defineConfig } from "vite";
import tailwindcss from "@tailwindcss/vite";
// The editors also run standalone. Only scope their CSS in the Tally bundle.
const editorStyles = {
  postcssPlugin: "tally-editor-styles",
  Once(root) {
    if (!root.source?.input.file?.endsWith("/receipt_ui/receipt.css")) return;
    root.walkRules((rule) => {
      rule.selectors = rule.selectors.map((selector) =>
        selector === ":root"
          ? "#workspace-root"
          : `:where(#workspace-root) ${selector}`,
      );
    });
  },
};

export default defineConfig({
  css: { postcss: { plugins: [editorStyles] } },
  plugins: [tailwindcss()],
  build: {
    rollupOptions: { external: ["/receipts/pdf.mjs", "/receipts/heic.mjs"] },
  },
});
