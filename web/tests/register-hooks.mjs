// Test-only module hooks: resolve the "@/..." path alias (and
// extensionless relative imports) to .ts sources so the pure lib/store
// unit tests can run directly under `node --test` type stripping.
import { existsSync } from "node:fs";
import { register, registerHooks } from "node:module";

function resolve(specifier, context, nextResolve) {
  if (specifier.startsWith("@/")) {
    const url = new URL(`../src/${specifier.slice(2)}.ts`, import.meta.url);
    return { url: url.href, shortCircuit: true };
  }
  if (
    (specifier.startsWith("./") || specifier.startsWith("../")) &&
    !/\.[a-z0-9]+$/i.test(specifier) &&
    context.parentURL
  ) {
    const candidate = new URL(`${specifier}.ts`, context.parentURL);
    if (existsSync(candidate)) {
      return { url: candidate.href, shortCircuit: true };
    }
  }
  return nextResolve(specifier, context);
}

if (typeof registerHooks === "function") {
  registerHooks({ resolve });
} else {
  register("./register-hooks-async.mjs", import.meta.url);
}
