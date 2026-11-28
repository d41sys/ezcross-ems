#!/usr/bin/env bun

import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath, pathToFileURL } from "node:url";

const isBunRuntime = typeof Bun !== "undefined";
const SCRIPT_FILE = fileURLToPath(import.meta.url);
const FRONTEND_ROOT = path.dirname(SCRIPT_FILE);
const PROJECT_ROOT = path.dirname(FRONTEND_ROOT);
const APP_ROOT = path.join(FRONTEND_ROOT, "app");
const COMPONENTS_ROOT = path.join(FRONTEND_ROOT, "components");
const LIB_ROOT = path.join(FRONTEND_ROOT, "lib");
const VALID_EXTENSIONS = [".tsx", ".ts", ".jsx", ".js"];
const ROUTE_FILES = new Set([
  "page.tsx",
  "layout.tsx",
  "loading.tsx",
  "error.tsx",
  "template.tsx",
  "not-found.tsx",
  "default.tsx",
]);

const HELP_TEXT = `Usage: bun frontend/scan.ts [options]

Next.js App Router hierarchy scanner for the DigiRES frontend.
Outputs an ASCII tree closer to the original gist behavior, but adapted for
route groups, nested layouts, pages, loading states, and local UI components.

Options:
  --out <path>         Optional output file for the ASCII tree
  --focus <pattern>    Focus on a route, file, or component name
  --ds-check           Run DigiRES design-system compliance checks on touched source files
  --all                Scan all production frontend source (not just git-touched files)
  --files <paths>      Optional comma-separated frontend file list for --ds-check
  --scope <mode>       Focus scope: up|full|down (default: down)
                         up   = ancestors -> target
                         full = ancestors -> target -> subtree
                         down = target as root -> subtree
  --include-lib        Include frontend/lib imports in the tree
  -h, --help           Show this help

Compatibility notes:
  Legacy options from the previous generic component-tree scanner such as
  --src, --entry, --rootComponent, --alias, and --layoutOnly are ignored.
`;

const LEGACY_OPTIONS = new Set([
  "--src",
  "--entry",
  "--rootComponent",
  "--alias",
  "--layoutOnly",
]);
const SCAN_TEMP_DIR_PREFIXES = ["scan-ds-check-"];

type ScopeMode = "up" | "full" | "down";

type ParsedArgs = {
  help: boolean;
  dsCheck: boolean;
  dsAll: boolean;
  out: string | null;
  focus: string | null;
  files: string[];
  includeLib: boolean;
  scope: ScopeMode;
  ignoredLegacy: string[];
};

type DsViolation = {
  filePath: string;
  message: string;
};

type FileRecord = {
  filePath: string;
  declaredComponents: Set<string>;
  localDeps: Set<string>;
  externalDeps: Set<string>;
  usedLocalComponents: Array<{ tag: string; target: string }>;
  tailwindSummary: string | null;
};

type TreeNode = {
  id: string;
  kind: "root" | "route" | "page" | "layout" | "loading" | "error" | "template" | "not-found" | "default" | "component" | "lib";
  name: string;
  filePath?: string;
  tailwind?: string | null;
  children: TreeNode[];
  recursive?: boolean;
  duplicate?: boolean;
};

const LAYOUT_CLASS_EXACT = new Set([
  "absolute", "contents", "fixed", "flex", "grid", "grow", "hidden",
  "inline", "relative", "shrink", "static", "sticky"
]);

const LAYOUT_CLASS_PREFIXES = [
  "absolute", "aspect-", "basis-", "bottom-", "col-", "container", "display-",
  "fixed", "flex", "flex-", "gap-", "grid", "grid-", "grow", "h-", "hidden",
  "inset-", "items-", "justify-", "left-", "m-", "max-h-", "max-w-", "mb-",
  "min-h-", "min-w-", "ml-", "mr-", "mt-", "mx-", "my-", "overflow-",
  "p-", "pb-", "pl-", "pr-", "pt-", "px-", "py-", "relative", "right-",
  "rounded", "rounded-", "row-", "self-", "shrink", "size-", "space-x-",
  "space-y-", "sticky", "top-", "translate-", "w-", "z-"
];

function parseArgs(argv: string[]): ParsedArgs {
  const parsed: ParsedArgs = {
    help: false,
    dsCheck: false,
    dsAll: false,
    out: null,
    focus: null,
    files: [],
    includeLib: false,
    scope: "down",
    ignoredLegacy: [],
  };

  for (let index = 0; index < argv.length; index += 1) {
    const arg = argv[index];
    if (arg === "--help" || arg === "-h") {
      parsed.help = true;
      continue;
    }
    if (arg === "--out" && argv[index + 1]) {
      parsed.out = argv[index + 1];
      index += 1;
      continue;
    }
    if (arg === "--focus" && argv[index + 1]) {
      parsed.focus = argv[index + 1];
      index += 1;
      continue;
    }
    if (arg === "--ds-check") {
      parsed.dsCheck = true;
      continue;
    }
    if (arg === "--all") {
      parsed.dsAll = true;
      continue;
    }
    if (arg === "--files" && argv[index + 1]) {
      parsed.files = argv[index + 1]
        .split(",")
        .map((value) => value.trim())
        .filter(Boolean);
      index += 1;
      continue;
    }
    if (arg === "--scope" && argv[index + 1]) {
      const scope = argv[index + 1] as ScopeMode;
      if (!["up", "full", "down"].includes(scope)) {
        throw new Error(`--scope must be one of up, full, down`);
      }
      parsed.scope = scope;
      index += 1;
      continue;
    }
    if (arg === "--include-lib") {
      parsed.includeLib = true;
      continue;
    }
    if (LEGACY_OPTIONS.has(arg)) {
      parsed.ignoredLegacy.push(arg);
      if (argv[index + 1] && !argv[index + 1].startsWith("-")) {
        index += 1;
      }
      continue;
    }
    if (arg === "--scope") {
      throw new Error(`--scope requires a value`);
    }
    if (arg === "--files") {
      throw new Error(`--files requires a comma-separated value`);
    }
    throw new Error(`Unknown option: ${arg}`);
  }

  return parsed;
}

function rel(filePath: string): string {
  return path.relative(PROJECT_ROOT, filePath).split(path.sep).join("/");
}

function resolveOutPath(outputArg: string): string {
  if (path.isAbsolute(outputArg)) {
    return outputArg;
  }

  const normalized = outputArg.split(path.sep).join("/");
  if (normalized === "frontend" || normalized.startsWith("frontend/")) {
    return path.join(PROJECT_ROOT, normalized);
  }

  return path.join(FRONTEND_ROOT, normalized);
}

function resolveCliFilePath(inputPath: string): string {
  if (path.isAbsolute(inputPath)) {
    return path.normalize(inputPath);
  }

  return path.resolve(PROJECT_ROOT, inputPath);
}

function walkFiles(rootDir: string): string[] {
  const files: string[] = [];
  const stack = [rootDir];

  while (stack.length > 0) {
    const current = stack.pop();
    if (!current || !fs.existsSync(current)) {
      continue;
    }

    const entries = fs.readdirSync(current, { withFileTypes: true });
    for (const entry of entries) {
      if (
        entry.name === "node_modules" ||
        entry.name === ".next" ||
        entry.name === "coverage" ||
        entry.name === "test" ||
        entry.name === "tests" ||
        entry.name === "__tests__" ||
        entry.name === "frontend" ||
        SCAN_TEMP_DIR_PREFIXES.some((prefix) => entry.name.startsWith(prefix)) ||
        entry.name.startsWith(".")
      ) {
        continue;
      }

      const fullPath = path.join(current, entry.name);
      if (entry.isDirectory()) {
        stack.push(fullPath);
        continue;
      }

      if (VALID_EXTENSIONS.includes(path.extname(entry.name))) {
        if (
          entry.name.endsWith(".test.ts") ||
          entry.name.endsWith(".test.tsx") ||
          entry.name.endsWith(".spec.ts") ||
          entry.name.endsWith(".spec.tsx")
        ) {
          continue;
        }
        files.push(fullPath);
      }
    }
  }

  return files.sort();
}

function readText(filePath: string): string {
  return fs.readFileSync(filePath, "utf8");
}

function isDsImplementationFile(filePath: string): boolean {
  const normalized = filePath.split(path.sep).join("/");
  return (
    normalized.includes("/components/ui/") ||
    normalized.includes("/components/design-system/")
  );
}

function isFxImplementationFile(filePath: string): boolean {
  const normalized = filePath.split(path.sep).join("/");
  return normalized.includes("/components/ui/") && normalized.includes("-fx.");
}

function hasDsEscapeHatch(source: string): boolean {
  return /^\s*\/\/\s*digires-ds-escape:\s*\S.+$/m.test(source);
}

function parseImports(source: string): Array<{ clause: string; source: string }> {
  const imports: Array<{ clause: string; source: string }> = [];
  const lines = source.split(/\r?\n/);
  const statements: string[] = [];
  let buffer: string[] = [];

  for (const line of lines) {
    const trimmed = line.trim();
    if (buffer.length === 0 && !trimmed.startsWith("import ")) {
      continue;
    }

    buffer.push(line);
    const candidate = buffer.join("\n").trim();
    if (
      candidate.endsWith(";") ||
      /^import\s+["'][^"']+["']$/.test(candidate) ||
      /^import\s+[\s\S]+?\s+from\s+["'][^"']+["']$/.test(candidate)
    ) {
      statements.push(candidate);
      buffer = [];
    }
  }

  if (buffer.length > 0) {
    statements.push(buffer.join("\n").trim());
  }

  for (const statement of statements) {
    const sideEffectMatch = statement.match(/^import\s+["']([^"']+)["'];?$/);
    if (sideEffectMatch) {
      imports.push({ clause: "", source: sideEffectMatch[1] });
      continue;
    }

    const fromMatch = statement.match(
      /^import\s+(?:type\s+)?([\s\S]*?)\s+from\s+["']([^"']+)["'];?$/
    );
    if (fromMatch) {
      imports.push({
        clause: fromMatch[1].trim(),
        source: fromMatch[2],
      });
    }
  }

  return imports;
}

function tokenizeClassNames(source: string): string[] {
  const tokens: string[] = [];
  const cleaned = stripComments(source);
  const patterns = [
    /className\s*=\s*"([^"]+)"/g,
    /className\s*=\s*'([^']+)'/g,
    /className\s*=\s*\{`([\s\S]*?)`\}/g,
  ];

  for (const pattern of patterns) {
    let match: RegExpExecArray | null;
    while ((match = pattern.exec(cleaned)) !== null) {
      const value = (match[1] ?? "")
        .replace(/\$\{[\s\S]*?\}/g, " ")
        .replace(/['"]/g, " ");
      tokens.push(...value.split(/\s+/).filter(Boolean));
    }
  }

  return tokens;
}

function findHardcodedTokenDuplication(source: string): string[] {
  const violations = new Set<string>();
  const tokens = tokenizeClassNames(source);
  const hardcodedUtilityPattern = /^(?:bg|text|border)-(?:white|black|(?:slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)-\d{2,3})(?:\/\d+)?$/;
  const shadowPattern = /^shadow(?:-(?:sm|md|lg|xl|2xl))$/;
  const radiusPattern = /^rounded-(?:sm|md|lg|xl|2xl|3xl|4xl)$/;

  for (const token of tokens) {
    if (hardcodedUtilityPattern.test(token) || shadowPattern.test(token) || radiusPattern.test(token)) {
      violations.add(token);
    }
  }

  const inlineStylePattern = /style\s*=\s*\{\{[\s\S]*?(?:background|backgroundColor|color|borderColor|boxShadow)\s*:\s*["'`](?:#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})|rgb\(|rgba\()[^"'`]*["'`][\s\S]*?\}\}/g;
  if ((source.match(inlineStylePattern) ?? []).length > 0) {
    violations.add("inline style color/shadow values");
  }

  return [...violations];
}

function findRawForbiddenControls(source: string): string[] {
  const matches = source.match(/<(button|input|select|dialog|table)\b/g) ?? [];
  return [...new Set(matches.map((entry) => entry.slice(1)))];
}

function splitImportClause(clause: string): Set<string> {
  const names = new Set<string>();
  const trimmed = clause.trim();
  if (!trimmed) {
    return names;
  }

  const cleaned = trimmed.replace(/\s+as\s+/g, ":");
  const parts = cleaned.split(",").map((part) => part.trim()).filter(Boolean);

  for (const part of parts) {
    if (part.startsWith("{") && part.endsWith("}")) {
      const inner = part.slice(1, -1);
      for (const item of inner.split(",")) {
        const raw = item.trim();
        if (!raw) continue;
        const alias = raw.split(/\s+as\s+|:/).pop()?.trim();
        if (alias) names.add(alias);
      }
      continue;
    }

    if (part.startsWith("*")) {
      const alias = part.split(/\s+as\s+/).pop()?.trim();
      if (alias) names.add(alias);
      continue;
    }

    const alias = part.split(/\s+as\s+|:/).pop()?.trim();
    if (alias) names.add(alias);
  }

  return names;
}

function resolveImport(fromFile: string, importSource: string): string | null {
  if (!importSource.startsWith(".") && !importSource.startsWith("@/")) {
    return null;
  }

  const basePath = importSource.startsWith("@/")
    ? path.join(FRONTEND_ROOT, importSource.slice(2))
    : path.resolve(path.dirname(fromFile), importSource);

  const candidates: string[] = [];
  if (path.extname(basePath)) {
    candidates.push(basePath);
  } else {
    for (const extension of VALID_EXTENSIONS) {
      candidates.push(`${basePath}${extension}`);
    }
    for (const extension of VALID_EXTENSIONS) {
      candidates.push(path.join(basePath, `index${extension}`));
    }
    if (fs.existsSync(basePath) && fs.statSync(basePath).isFile()) {
      candidates.push(basePath);
    }
    if (fs.existsSync(`${basePath}.css`)) {
      candidates.push(`${basePath}.css`);
    }
  }

  return candidates.find((candidate) => fs.existsSync(candidate)) ?? null;
}

function stripComments(source: string): string {
  return source
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/^\s*\/\/.*$/gm, "");
}

function isLikelyTailwindToken(token: string): boolean {
  if (!token) return false;
  const base = token.replace(/^(?:[a-zA-Z0-9_-]+:)+/, "");
  return (
    LAYOUT_CLASS_EXACT.has(base) ||
    LAYOUT_CLASS_PREFIXES.some((prefix) => base.startsWith(prefix))
  );
}

function normalizeTailwindTokens(tokens: string[]): string | null {
  const seen = new Set<string>();
  const normalized = tokens
    .map((token) => token.trim())
    .filter(Boolean)
    .filter((token) => isLikelyTailwindToken(token))
    .filter((token) => {
      if (seen.has(token)) return false;
      seen.add(token);
      return true;
    });
  if (normalized.length === 0) {
    return null;
  }
  return normalized.slice(0, 14).join(" ");
}

function extractTailwindSummary(source: string): string | null {
  const cleaned = stripComments(source);
  const prioritizedTokens: string[] = [];
  const fallbackTokens: string[] = [];
  const classNameRegex = /className\s*=\s*(?:"([^"]+)"|'([^']+)'|`([^`]+)`)/g;
  let match: RegExpExecArray | null;
  while ((match = classNameRegex.exec(cleaned)) !== null) {
    const value = match[1] ?? match[2] ?? match[3] ?? "";
    const target = classNameRegex.lastIndex < 1400 ? prioritizedTokens : fallbackTokens;
    target.push(...value.split(/\s+/));
  }

  const templateChunkRegex = /className\s*=\s*\{`([\s\S]*?)`\}/g;
  while ((match = templateChunkRegex.exec(cleaned)) !== null) {
    const value = match[1]
      .replace(/\$\{[\s\S]*?\}/g, " ")
      .replace(/['"]/g, " ");
    const target = templateChunkRegex.lastIndex < 1400 ? prioritizedTokens : fallbackTokens;
    target.push(...value.split(/\s+/));
  }

  return normalizeTailwindTokens(
    prioritizedTokens.length > 0 ? [...prioritizedTokens, ...fallbackTokens] : fallbackTokens
  );
}

function inferComponentName(filePath: string): string {
  const ext = path.extname(filePath);
  let name = path.basename(filePath, ext);
  if (name === "index") {
    name = path.basename(path.dirname(filePath));
  }
  return name
    .split(/[^A-Za-z0-9]+/)
    .filter(Boolean)
    .map((part) => `${part[0]?.toUpperCase() ?? ""}${part.slice(1)}`)
    .join("");
}

function parseDeclaredComponents(source: string, filePath: string): Set<string> {
  const names = new Set<string>();
  const cleaned = stripComments(source);
  const filenameName = inferComponentName(filePath);
  const patterns = [
    /export\s+default\s+function\s+([A-Z][A-Za-z0-9_]*)/g,
    /export\s+function\s+([A-Z][A-Za-z0-9_]*)/g,
    /function\s+([A-Z][A-Za-z0-9_]*)\s*\(/g,
    /export\s+const\s+([A-Z][A-Za-z0-9_]*)\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z0-9_]+)\s*=>/g,
    /const\s+([A-Z][A-Za-z0-9_]*)\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z0-9_]+)\s*=>/g,
  ];

  for (const pattern of patterns) {
    let match: RegExpExecArray | null;
    while ((match = pattern.exec(cleaned)) !== null) {
      names.add(match[1]);
    }
  }

  if (/export\s+default\s+function\s*\(/.test(cleaned)) {
    names.add(filenameName);
  }

  if (/export\s+default\s+(?:async\s+)?[A-Z][A-Za-z0-9_]*/.test(cleaned)) {
    const named = cleaned.match(/export\s+default\s+(?:async\s+)?([A-Z][A-Za-z0-9_]*)/);
    if (named?.[1]) {
      names.add(named[1]);
    }
  }

  if (names.size === 0 && filePath.startsWith(COMPONENTS_ROOT)) {
    names.add(filenameName);
  }

  return names;
}

function extractJsxTagNames(source: string): string[] {
  const names: string[] = [];
  const tagRegex = /<([A-Z][A-Za-z0-9_.]*)\b/g;
  let match: RegExpExecArray | null;
  while ((match = tagRegex.exec(source)) !== null) {
    names.push(match[1]);
  }
  return [...new Set(names)];
}

function createFileRecord(filePath: string): FileRecord {
  const source = readText(filePath);
  const imports = parseImports(source);
  const declaredComponents = parseDeclaredComponents(source, filePath);
  const importNameMap = new Map<string, string>();
  const localDeps = new Set<string>();
  const externalDeps = new Set<string>();

  for (const entry of imports) {
    const names = splitImportClause(entry.clause);
    const resolved = resolveImport(filePath, entry.source);

    if (resolved) {
      localDeps.add(resolved);
      for (const name of names) {
        importNameMap.set(name, resolved);
      }
    } else {
      externalDeps.add(entry.source);
    }
  }

  const jsxTags = extractJsxTagNames(source);
  const usedLocalComponents: Array<{ tag: string; target: string }> = [];
  for (const tag of jsxTags) {
    const direct = importNameMap.get(tag.split(".")[0]);
    if (direct) {
      usedLocalComponents.push({ tag, target: direct });
    }
  }

  return {
    filePath,
    declaredComponents,
    localDeps,
    externalDeps,
    usedLocalComponents,
    tailwindSummary: extractTailwindSummary(source),
  };
}

function buildFileIndex(): Map<string, FileRecord> {
  const files = walkFiles(FRONTEND_ROOT);
  const index = new Map<string, FileRecord>();
  for (const filePath of files) {
    index.set(filePath, createFileRecord(filePath));
  }
  return index;
}

function listRouteFiles(fileIndex: Map<string, FileRecord>): string[] {
  return [...fileIndex.keys()].filter((filePath) => {
    if (!filePath.startsWith(APP_ROOT)) {
      return false;
    }
    return ROUTE_FILES.has(path.basename(filePath));
  });
}

function routePathFromFile(filePath: string): string {
  const relative = path.relative(APP_ROOT, filePath).split(path.sep);
  const segments = relative.slice(0, -1);
  const visibleSegments = segments.filter(
    (segment) => !segment.startsWith("(") && !segment.endsWith(")")
  );
  const routeFile = path.basename(filePath);

  if (routeFile === "page.tsx") {
    return `/${visibleSegments.join("/")}`.replace(/\/+/g, "/") || "/";
  }

  return `${`/${visibleSegments.join("/")}`.replace(/\/+/g, "/") || "/"} (${routeFile.replace(/\.tsx$/, "")})`;
}

function routeNodeKind(filePath: string): TreeNode["kind"] {
  const basename = path.basename(filePath);
  if (basename === "page.tsx") return "page";
  if (basename === "layout.tsx") return "layout";
  if (basename === "loading.tsx") return "loading";
  if (basename === "error.tsx") return "error";
  if (basename === "template.tsx") return "template";
  if (basename === "not-found.tsx") return "not-found";
  return "default";
}

function collectLayoutsForFile(filePath: string): string[] {
  const layouts: string[] = [];
  let current = path.dirname(filePath);

  while (current.startsWith(APP_ROOT)) {
    const layoutFile = path.join(current, "layout.tsx");
    if (fs.existsSync(layoutFile)) {
      layouts.push(layoutFile);
    }
    if (current === APP_ROOT) {
      break;
    }
    current = path.dirname(current);
  }

  return layouts.reverse();
}

function dedupeBy<T>(items: T[], keyFn: (item: T) => string): T[] {
  const seen = new Set<string>();
  const out: T[] = [];
  for (const item of items) {
    const key = keyFn(item);
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(item);
  }
  return out;
}

function makeNode(
  kind: TreeNode["kind"],
  name: string,
  filePath?: string,
  tailwind?: string | null
): TreeNode {
  return {
    id: `${kind}:${filePath ?? name}:${Math.random().toString(36).slice(2, 8)}`,
    kind,
    name,
    filePath,
    tailwind,
    children: [],
  };
}

function buildFileSubtree(
  filePath: string,
  kind: TreeNode["kind"],
  displayName: string,
  fileIndex: Map<string, FileRecord>,
  includeLib: boolean,
  stack = new Set<string>(),
  expanded = new Set<string>()
): TreeNode {
  const record = fileIndex.get(filePath);
  const node = makeNode(
    kind,
    displayName,
    filePath,
    record?.tailwindSummary ?? null
  );
  if (!record) {
    return node;
  }

  const deps = dedupeBy(
    record.usedLocalComponents,
    (item) => `${item.tag}:${item.target}`
  );

  for (const dep of deps) {
    if (!includeLib && dep.target.startsWith(LIB_ROOT)) {
      continue;
    }

    const depKind: TreeNode["kind"] = dep.target.startsWith(LIB_ROOT) ? "lib" : "component";
    const childRecord = fileIndex.get(dep.target);
    const child = makeNode(
      depKind,
      dep.tag,
      dep.target,
      childRecord?.tailwindSummary ?? null
    );

    if (stack.has(dep.target)) {
      child.recursive = true;
      node.children.push(child);
      continue;
    }

    if (expanded.has(dep.target)) {
      child.duplicate = true;
      node.children.push(child);
      continue;
    }

    const nextStack = new Set(stack);
    nextStack.add(dep.target);
    const nextExpanded = new Set(expanded);
    nextExpanded.add(dep.target);
    const subtree = buildFileSubtree(
      dep.target,
      depKind,
      dep.tag,
      fileIndex,
      includeLib,
      nextStack,
      nextExpanded
    );
    node.children.push(subtree);
  }

  return node;
}

function buildRouteTree(
  fileIndex: Map<string, FileRecord>,
  includeLib: boolean
): TreeNode {
  const root = makeNode("root", "App Router", APP_ROOT, null);
  const routeFiles = listRouteFiles(fileIndex)
    .map((filePath) => ({
      filePath,
      route: routePathFromFile(filePath),
    }))
    .sort((left, right) => left.route.localeCompare(right.route));

  for (const entry of routeFiles) {
    const routeNode = makeNode("route", entry.route, entry.filePath, null);
    const layoutFiles = collectLayoutsForFile(entry.filePath);

    for (const layoutFile of layoutFiles) {
      const layoutNode = buildFileSubtree(
        layoutFile,
        "layout",
        "layout",
        fileIndex,
        includeLib,
        new Set([layoutFile]),
        new Set([layoutFile])
      );
      routeNode.children.push(layoutNode);
    }

    const routeFileNode = buildFileSubtree(
      entry.filePath,
      routeNodeKind(entry.filePath),
      path.basename(entry.filePath, ".tsx"),
      fileIndex,
      includeLib,
      new Set([entry.filePath]),
      new Set([entry.filePath])
    );
    routeNode.children.push(routeFileNode);
    root.children.push(routeNode);
  }

  return root;
}

function formatLabel(node: TreeNode): string {
  const parts: string[] = [];

  if (node.kind === "root") {
    parts.push(`[${node.name}]`);
  } else if (node.kind === "route") {
    parts.push(`[route ${node.name}]`);
  } else if (
    node.kind === "page" ||
    node.kind === "layout" ||
    node.kind === "loading" ||
    node.kind === "error" ||
    node.kind === "template" ||
    node.kind === "not-found" ||
    node.kind === "default"
  ) {
    parts.push(`[${node.kind}]`);
  } else {
    parts.push(`[${node.name}]`);
  }

  if (node.filePath) {
    parts.push(`- ${rel(node.filePath)}`);
  }
  if (node.tailwind) {
    parts.push(`(${node.tailwind})`);
  }
  if (node.recursive) {
    parts.push("↺");
  }
  if (node.duplicate) {
    parts.push("(see above)");
  }

  return parts.join(" ");
}

function buildAsciiTree(rootNode: TreeNode): string {
  const lines: string[] = [];

  function walk(node: TreeNode, prefix: string, isLast: boolean, depth: number) {
    const connector = depth === 0 ? "" : isLast ? "└── " : "├── ";
    lines.push(`${prefix}${connector}${formatLabel(node)}`);
    for (let index = 0; index < node.children.length; index += 1) {
      walk(
        node.children[index],
        depth === 0 ? "" : `${prefix}${isLast ? "    " : "│   "}`,
        index === node.children.length - 1,
        depth + 1
      );
    }
  }

  walk(rootNode, "", true, 0);
  return lines.join("\n");
}

function collectMatchingNodes(
  node: TreeNode,
  focus: string,
  matches: TreeNode[] = []
): TreeNode[] {
  const needle = focus.toLowerCase();
  const haystack = `${node.name} ${node.kind} ${node.filePath ? rel(node.filePath) : ""}`.toLowerCase();
  if (haystack.includes(needle)) {
    matches.push(node);
  }
  for (const child of node.children) {
    collectMatchingNodes(child, focus, matches);
  }
  return matches;
}

function nodePriority(node: TreeNode): number {
  if (node.kind === "route") return 0;
  if (
    node.kind === "page" ||
    node.kind === "layout" ||
    node.kind === "loading" ||
    node.kind === "error" ||
    node.kind === "template" ||
    node.kind === "not-found" ||
    node.kind === "default"
  ) {
    return 1;
  }
  if (node.kind === "root") return 2;
  if (node.kind === "component") return 3;
  return 4;
}

function findNode(root: TreeNode, focus: string): TreeNode | null {
  const matches = collectMatchingNodes(root, focus);
  if (matches.length === 0) {
    return null;
  }
  matches.sort((left, right) => {
    const byKind = nodePriority(left) - nodePriority(right);
    if (byKind !== 0) return byKind;
    const leftPath = left.filePath ? rel(left.filePath).length : Number.MAX_SAFE_INTEGER;
    const rightPath = right.filePath ? rel(right.filePath).length : Number.MAX_SAFE_INTEGER;
    return leftPath - rightPath;
  });
  return matches[0];
}

function findPathToNode(
  node: TreeNode,
  targetId: string,
  pathAcc: TreeNode[] = []
): TreeNode[] {
  const nextPath = [...pathAcc, node];
  if (node.id === targetId) {
    return nextPath;
  }
  for (const child of node.children) {
    const found = findPathToNode(child, targetId, nextPath);
    if (found.length > 0 && found[found.length - 1]?.id === targetId) {
      return found;
    }
  }
  return [];
}

function buildFocusedAsciiTree(
  rootNode: TreeNode,
  focusNode: TreeNode,
  scope: ScopeMode
): string {
  const pathToFocus = findPathToNode(rootNode, focusNode.id);

  if (scope === "down") {
    return buildAsciiTree(focusNode);
  }

  const lines: string[] = [];

  if (scope === "up") {
    lines.push("Ancestor chain -> target:");
    for (let index = 0; index < pathToFocus.length; index += 1) {
      const node = pathToFocus[index];
      const marker = index === pathToFocus.length - 1 ? "★ " : "";
      lines.push(`${"  ".repeat(index + 1)}${marker}${formatLabel(node)}`);
    }
    return lines.join("\n");
  }

  lines.push("Ancestor chain (layout context):");
  for (let index = 0; index < pathToFocus.length; index += 1) {
    const node = pathToFocus[index];
    const marker = index === pathToFocus.length - 1 ? "★ " : "";
    lines.push(`${"  ".repeat(index + 1)}${marker}${formatLabel(node)}`);
  }
  lines.push("");
  lines.push(buildAsciiTree(focusNode));
  return lines.join("\n");
}

function runDsCheck(filePaths: string[]): string {
  const violations: DsViolation[] = [];

  for (const providedPath of filePaths) {
    const filePath = resolveCliFilePath(providedPath);

    if (!fs.existsSync(filePath)) {
      violations.push({ filePath, message: `File does not exist.` });
      continue;
    }

    const normalized = filePath.split(path.sep).join("/");
    if (!normalized.includes("/frontend/")) {
      violations.push({ filePath, message: `DS check only supports frontend files.` });
      continue;
    }

    const source = readText(filePath);
    const escaped = hasDsEscapeHatch(source);
    const dsInternal = isDsImplementationFile(filePath);
    const fxInternal = isFxImplementationFile(filePath);

    for (const entry of parseImports(source)) {
      if (entry.source.startsWith("@/components/ui/") && !dsInternal) {
        violations.push({
          filePath,
          message: `Use the @/components/ui barrel instead of direct @/components/ui/* imports.`,
        });
      }
    }

    if (!dsInternal && !fxInternal && !escaped) {
      const rawControls = findRawForbiddenControls(source);
      if (rawControls.length > 0) {
        violations.push({
          filePath,
          message: `Found raw forbidden HTML controls: ${rawControls.join(", ")}.`,
        });
      }
    }

    const compositionFile =
      (normalized.includes("/app/") || normalized.includes("/components/")) &&
      !dsInternal &&
      !fxInternal;
    if (compositionFile && !escaped) {
      const duplicatedTokens = findHardcodedTokenDuplication(source);
      if (duplicatedTokens.length > 0) {
        violations.push({
          filePath,
          message: `Found hardcoded token duplication patterns: ${duplicatedTokens.join(", ")}.`,
        });
      }
    }
  }

  if (violations.length > 0) {
    const rendered = violations
      .map((violation) => `- ${rel(violation.filePath)}: ${violation.message}`)
      .join("\n");
    throw new Error(`DS check failed:\n${rendered}`);
  }

  return `DS check passed for ${filePaths.length} file(s).`;
}

function collectDefaultDsCheckFiles(): string[] {
  const sourceRoots = ["frontend/app", "frontend/components", "frontend/hooks", "frontend/lib"];
  const gitArgs = [
    ["diff", "--name-only", "--diff-filter=ACMR", "--", ...sourceRoots],
    ["ls-files", "--others", "--exclude-standard", "--", ...sourceRoots],
  ];

  const touchedFiles = new Set<string>();
  for (const args of gitArgs) {
    const output = execFileSync("git", args, {
      cwd: PROJECT_ROOT,
      encoding: "utf8",
    });

    for (const filePath of output.split(/\r?\n/)) {
      const trimmed = filePath.trim();
      if (trimmed && VALID_EXTENSIONS.includes(path.extname(trimmed))) {
        touchedFiles.add(trimmed);
      }
    }
  }

  return [...touchedFiles].sort();
}

function collectAllDsCheckFiles(): string[] {
  const sourceRoots = [APP_ROOT, COMPONENTS_ROOT, path.join(FRONTEND_ROOT, "hooks"), path.join(FRONTEND_ROOT, "lib")];
  const allFiles: string[] = [];
  function walk(dir: string) {
    if (!fs.existsSync(dir)) return;
    const entries = fs.readdirSync(dir, { withFileTypes: true });
    for (const entry of entries) {
      const fullPath = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        walk(fullPath);
      } else if (entry.isFile() && VALID_EXTENSIONS.includes(path.extname(entry.name))) {
        allFiles.push(path.relative(PROJECT_ROOT, fullPath));
      }
    }
  }
  for (const root of sourceRoots) walk(root);
  return allFiles.sort();
}

function main() {
  const cliArgs = isBunRuntime ? Bun.argv.slice(2) : process.argv.slice(2);
  const args = parseArgs(cliArgs);

  if (args.help) {
    process.stdout.write(`${HELP_TEXT}\n`);
    return;
  }

  if (args.ignoredLegacy.length > 0) {
    console.error(
      `Ignoring legacy options not applicable to Next.js route scanning: ${args.ignoredLegacy.join(", ")}`
    );
  }

  if (args.dsCheck) {
    const filesToCheck =
      args.files.length > 0 ? args.files :
      args.dsAll ? collectAllDsCheckFiles() :
      collectDefaultDsCheckFiles();
    process.stdout.write(`${runDsCheck(filesToCheck)}\n`);
    return;
  }

  const fileIndex = buildFileIndex();
  const rootTree = buildRouteTree(fileIndex, args.includeLib);

  let output = buildAsciiTree(rootTree);
  if (args.focus) {
    const focusNode = findNode(rootTree, args.focus);
    if (!focusNode) {
      throw new Error(`--focus "${args.focus}" not found in the route tree.`);
    }
    output = buildFocusedAsciiTree(rootTree, focusNode, args.scope);
  }

  if (args.out) {
    const outPath = resolveOutPath(args.out);
    fs.mkdirSync(path.dirname(outPath), { recursive: true });
    fs.writeFileSync(outPath, `${output}\n`, "utf8");
  }

  process.stdout.write(`${output}\n`);
}

const entryArg = isBunRuntime ? Bun.argv[1] : process.argv[1];

if (entryArg && import.meta.url === pathToFileURL(entryArg).href) {
  try {
    main();
  } catch (error) {
    console.error(error instanceof Error ? error.message : String(error));
    process.exit(1);
  }
}
