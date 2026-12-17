import { readFileSync, readdirSync } from "node:fs";
import { createRequire } from "node:module";
import { basename, join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../", import.meta.url));
const require = createRequire(join(root, "frontend/package.json"));
const { parse } = require("yaml");
const postcss = require("postcss");
const design = parse(readFileSync(join(root, "DESIGN.md"), "utf8").split("---")[1]);
const source = join(root, "frontend/src");
const violations = [];
const variables = new Map();
const families = new Set(["var(--font-ui)", "var(--font-data)"]);
const allowedIcons = new Set(["Upload", "Download", "Check", "ChevronRight", "TriangleAlert", "X"]);
const normalize = value => value.replaceAll(/\s/g, "").toLowerCase();
const files = readdirSync(source, { recursive: true }).filter(path => /\.(css|tsx?)$/.test(path));

for (const path of files) {
  const file = join(source, path);
  const body = readFileSync(file, "utf8");
  const problem = (message, line) => violations.push(relative(root, file) + (line ? ":" + line : "") + " " + message);
  if (!path.endsWith(".css")) {
    if (/\.test\.|__tests__/.test(path)) continue;
    if (/\b(?:boxShadow|backdropFilter|borderRadius|fontFamily)\s*:|linear-gradient\(|transition\s*:\s*["']all\b/i.test(body)) {
      problem("Use semantic CSS tokens for inline styles");
    }
    {
      for (const match of body.matchAll(/import\s*\{([^}]+)\}\s*from\s*["']lucide-react["']/g)) {
        for (const word of match[1].split(",")) {
          const name = word.trim().split(/\s+/)[0];
          if (!name) continue;
          if (!allowedIcons.has(name)) problem("Unregistered icon " + name);
        }
      }
      if (/<button\b/.test(body) && basename(path) !== "Button.tsx") problem("Use Button for actions");
    }
    continue;
  }
  const sheet = postcss.parse(body, { from: file });
  sheet.walkDecls(decl => {
    const { prop, value, parent } = decl;
    const fail = message => problem(message, decl.source.start.line);
    if (prop.startsWith("--") && parent.selector === ":root") variables.set(prop, value);
    if (/linear-gradient\(/i.test(value) && !["hatch.css", "tick-mask.css", "strike.css"].includes(basename(path))) fail("Unregistered gradient");
    if (/box-shadow$/i.test(prop) && (!/^(?:dialog|\.help-dialog)$/.test(parent.selector) || value !== "var(--shadow-dialog)")) fail("Only the dialog has a shadow");
    if (/backdrop-filter$/i.test(prop)) fail("Backdrop filter");
    if (/^border(?:-\w+)*-radius$/.test(prop) && !/^var\(--radius-(none|control|dialog)\)$/.test(value)) fail("Use a radius token");
    if (prop === "font-family" && !families.has(value) &&
      !(parent.name === "font-face" && ['"Archivo Variable"', '"IBM Plex Mono"'].includes(value))) fail("Use a font token");
    if (prop === "font" && !/var\(--font-(?:ui|data)\)/.test(value)) fail("Use a font token");
    if (/^transition(?:-property)?$/.test(prop) && /\ball\b/.test(value)) fail("Name transition properties");
  });
}
for (const [group, prefix] of [["colors",""],["rounded","radius-"],["spacing",""],["motion",""]]) {
  for (const [name, value] of Object.entries(design[group])) {
    const key = "--" + prefix + name;
    if (normalize(variables.get(key) ?? "") !== normalize(value)) violations.push("DESIGN.md mismatch for " + key);
  }
}
if (violations.length) {
  console.error(violations.join("\n"));
  process.exitCode = 1;
} else console.log("Redline design lint passed. Tokens match DESIGN.md. No banned patterns.");
