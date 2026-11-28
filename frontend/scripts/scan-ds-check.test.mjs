import test, { after } from "node:test";
import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import path from "node:path";
import fs from "node:fs/promises";

const execFileAsync = promisify(execFile);
const REPO_ROOT = path.resolve(import.meta.dirname, "..", "..");
const FRONTEND_ROOT = path.join(REPO_ROOT, "frontend");
const TMP_ROOT = path.join(FRONTEND_ROOT, "node_modules", ".cache", "scan-ds-check");
const TMP_PREFIX = "case-";

async function makeFrontendFixture(relativePath, source) {
  await fs.mkdir(TMP_ROOT, { recursive: true });
  const tmpDir = await fs.mkdtemp(path.join(TMP_ROOT, TMP_PREFIX));
  const filePath = path.join(tmpDir, relativePath);
  await fs.mkdir(path.dirname(filePath), { recursive: true });
  await fs.writeFile(filePath, source, "utf8");
  return { tmpDir, filePath };
}

after(async () => {
  await fs.rm(TMP_ROOT, { recursive: true, force: true });
});

test("scan.ts ds-check rejects direct leaf ui imports in non-DS files", async () => {
  const { tmpDir, filePath } = await makeFrontendFixture(
    "app/example/page.tsx",
    `
      import { Button } from "@/components/ui/button";

      export default function ExamplePage() {
        return <div>hello</div>;
      }
    `,
  );

  try {
    await assert.rejects(
      execFileAsync("node", ["frontend/scan.ts", "--ds-check", "--files", filePath], {
        cwd: REPO_ROOT,
      }),
      /@\/components\/ui\/\*/,
    );
  } finally {
    await fs.rm(tmpDir, { recursive: true, force: true });
  }
});

test("scan.ts ds-check defaults to touched frontend source files when --files is omitted", async () => {
  const { stdout } = await execFileAsync(
    "node",
    ["frontend/scan.ts", "--ds-check"],
    { cwd: REPO_ROOT },
  );

  assert.match(stdout, /DS check passed/i);
});

test("scan.ts ds-check rejects forbidden raw controls outside DS folders", async () => {
  const { tmpDir, filePath } = await makeFrontendFixture(
    "app/example/page.tsx",
    `
      export default function ExamplePage() {
        return (
          <section>
            <button type="button">Run</button>
          </section>
        );
      }
    `,
  );

  try {
    await assert.rejects(
      execFileAsync("node", ["frontend/scan.ts", "--ds-check", "--files", filePath], {
        cwd: REPO_ROOT,
      }),
      /raw forbidden HTML controls/i,
    );
  } finally {
    await fs.rm(tmpDir, { recursive: true, force: true });
  }
});

test("scan.ts ds-check allows documented escape hatches with a reason string", async () => {
  const { tmpDir, filePath } = await makeFrontendFixture(
    "app/example/page.tsx",
    `
      // digires-ds-escape: Button primitive missing for external embed handoff
      export default function ExamplePage() {
        return (
          <section>
            <button type="button">Run</button>
          </section>
        );
      }
    `,
  );

  try {
    const { stdout } = await execFileAsync(
      "node",
      ["frontend/scan.ts", "--ds-check", "--files", filePath],
      { cwd: REPO_ROOT },
    );

    assert.match(stdout, /DS check passed/i);
  } finally {
    await fs.rm(tmpDir, { recursive: true, force: true });
  }
});

test("scan.ts ds-check rejects page-level hardcoded token duplication patterns", async () => {
  const { tmpDir, filePath } = await makeFrontendFixture(
    "components/dashboard/example-panel.tsx",
    `
      export function ExamplePanel() {
        return (
          <div className="rounded-2xl bg-zinc-900 text-white shadow-sm">
            Status
          </div>
        );
      }
    `,
  );

  try {
    await assert.rejects(
      execFileAsync("node", ["frontend/scan.ts", "--ds-check", "--files", filePath], {
        cwd: REPO_ROOT,
      }),
      /hardcoded token duplication/i,
    );
  } finally {
    await fs.rm(tmpDir, { recursive: true, force: true });
  }
});
