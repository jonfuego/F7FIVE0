// node:test helper (registered with `node --import`, see package.json "test").
// Lets tests import what Next imports: the "@/..." alias, extensionless relative
// imports, and .tsx files (transpiled with the TypeScript compiler already in
// devDependencies, JSX runtime react-jsx). .ts files are left to Node's own type
// stripping. Test-only; the app build does not touch this file.
import { register } from "node:module";

register("./ts-loader-hooks.mjs", import.meta.url);
