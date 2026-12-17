/** Format counts in the interface without changing any stored server values. */
export function count(n: number, unit: "row" | "column" | "fix" | "remaining finding") {
  const suffix = n === 1 ? "" : unit === "fix" ? "es" : "s";
  return `${n.toLocaleString()} ${unit}${suffix}`;
}

export function tableSize(rows: number, columns: number) {
  return count(rows, "row") + " × " + count(columns, "column");
}

// The server uses e.g. "2 missing value(s)". Only expand count phrases before any quoted name.
export function findingText(message: string) {
  return message.replace(
    /^([^']*?\b)(\d+) ([a-z -]+)\(s\)/i,
    (_, prefix, number, noun) => `${prefix}${number} ${noun}${number === "1" ? "" : "s"}`
  );
}
