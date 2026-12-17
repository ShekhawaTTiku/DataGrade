import { readFileSync } from "node:fs";
import { parse } from "yaml";

const tokens = parse(readFileSync("../DESIGN.md", "utf8").split("---")[1]);
const variables = (entries, prefix = "") => Object.fromEntries(
  Object.keys(entries).map(name => [name, "var(--" + prefix + name + ")"])
);

/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,ts,jsx,tsx}"],
  theme: {
    colors: variables(tokens.colors),
    borderRadius: variables(tokens.rounded, "radius-"),
    boxShadow: { dialog: "var(--shadow-dialog)" },
    fontFamily: {
      sans: ["var(--font-ui)"],
      display: ["var(--font-ui)"],
      mono: ["var(--font-data)"],
    },
  },
  plugins: [],
};
