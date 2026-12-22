// Rebuilds the committed bundles:  npm i --no-save webpack vite esbuild && node build.mjs
import { build as esbuild } from "esbuild";
import { build as vite } from "vite";
import webpack from "webpack";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";

const root = dirname(fileURLToPath(import.meta.url));
const entry = resolve(root, "src/main.js");

await esbuild({
  entryPoints: [entry], bundle: true, minify: true, splitting: true, format: "esm",
  outdir: resolve(root, "dist-esbuild"), chunkNames: "chunks/[name]-[hash]",
});
await vite({
  root, base: "/", logLevel: "warn",
  build: { outDir: resolve(root, "dist-vite"), emptyOutDir: true, rollupOptions: { input: entry }, modulePreload: true },
});
// Twice: webpack's production defaults merge modules, "dist-webpack" keeps each one and its require() calls.
const separate = { concatenateModules: false, usedExports: false };
for (const [folder, optimization] of [["dist-webpack", separate], ["dist-webpack-default", {}]]) await new Promise((ok, fail) =>
  webpack({
    mode: "production", entry, context: root, target: ["web", "es5"], optimization,
    output: { path: resolve(root, folder), filename: "static/js/main.[contenthash:8].js", chunkFilename: "static/js/[name].[contenthash:8].chunk.js", publicPath: "/" },
  }, (err, stats) => (err || stats.hasErrors() ? fail(err ?? stats.toString()) : ok())),
);
