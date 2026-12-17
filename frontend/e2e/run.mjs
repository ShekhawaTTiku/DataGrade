// Keep all browser uploads and database writes inside a fresh, private test run.
import { mkdtempSync, realpathSync, rmSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { spawnSync } from "node:child_process";

const frontend = realpathSync(fileURLToPath(new URL("../", import.meta.url)));
const dir = mkdtempSync(join(frontend, ".qa-browser-"));
try {
  const cli = join(frontend, "node_modules", "@playwright", "test", "cli.js");
  const result = spawnSync(process.execPath, [cli, "test", ...process.argv.slice(2)], {
    cwd: frontend, stdio: "inherit", env: { ...process.env, DQ_TEST_STORAGE: dir },
  });
  if (result.error) throw result.error;
  process.exitCode = result.status ?? 1;
} finally {
  if (dirname(realpathSync(dir)) === frontend && realpathSync(dir) === dir) {
    rmSync(dir, { recursive: true, maxRetries: 6, retryDelay: 250 });
  }
}
