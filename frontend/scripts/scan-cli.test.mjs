import test from "node:test";
import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import path from "node:path";
import fs from "node:fs/promises";
import os from "node:os";

const execFileAsync = promisify(execFile);
const REPO_ROOT = path.resolve(import.meta.dirname, "..", "..");
const FRONTEND_ROOT = path.join(REPO_ROOT, "frontend");
const TMP_ROOT = path.join(FRONTEND_ROOT, "node_modules", ".cache", "scan-cli");

test("scan.ts help describes Next.js route scanning", async () => {
  const { stdout } = await execFileAsync("node", ["frontend/scan.ts", "--help"], {
    cwd: REPO_ROOT,
  });

  assert.match(stdout, /Next\.js/i);
  assert.match(stdout, /ASCII tree/i);
  assert.match(stdout, /--focus/);
  assert.match(stdout, /--scope/);
});

test("scan.ts generates ascii output for a focused Next.js route scan", async () => {
  const tmpDir = await fs.mkdtemp(path.join(os.tmpdir(), "scan-cli-"));
  const outPath = path.join(tmpDir, "visualization-map.md");

  const { stdout } = await execFileAsync("node", ["frontend/scan.ts", "--focus", "visualization", "--out", outPath], {
    cwd: REPO_ROOT,
  });

  const output = await fs.readFile(outPath, "utf8");
  assert.match(stdout, /\[route .*visualization/i);
  assert.match(output, /\[route .*visualization/i);
  assert.match(output, /├──|└──/);
  assert.ok(output.endsWith("\n"));
});

test("scan.ts resolves frontend-prefixed out paths correctly from frontend cwd", async () => {
  const relativeOutPath = "frontend/node_modules/.cache/scan-cli/scan-from-frontend-cwd.md";
  const nestedOutPath = path.join(FRONTEND_ROOT, relativeOutPath);
  const expectedOutPath = path.join(TMP_ROOT, "scan-from-frontend-cwd.md");

  await fs.rm(nestedOutPath, { force: true });
  await fs.rm(expectedOutPath, { force: true });

  await execFileAsync("node", ["scan.ts", "--focus", "visualization", "--out", relativeOutPath], {
    cwd: FRONTEND_ROOT,
  });

  const output = await fs.readFile(expectedOutPath, "utf8");
  assert.match(output, /\[route .*visualization/i);
  await assert.rejects(() => fs.access(nestedOutPath));
  await fs.rm(TMP_ROOT, { recursive: true, force: true });
});
