/**
 * `npm run snapshot` - one self-contained HTML file with the current `data/`
 * inlined.
 *
 * DECISIONS D2 names this as the other half of a local-only dashboard: the dev
 * server is how you use the terminal, this is how you look at it (or screenshot
 * it) without one. Everything is inlined - JS, CSS, and the whole of `data/` -
 * so the file works from a `file://` URL with no server and no network.
 *
 * The rewriting itself lives in `scripts/inline.ts` so it can be tested, and
 * the result is checked with `assertSelfContained` before anything is written.
 * This script used to print a byte count and exit 0 on a file that opened to a
 * wall of raw JavaScript; a size is not a verification.
 *
 * The output carries the entire trade record, which is the thing DECISIONS D1
 * keeps private. It is written to `dashboard/snapshot/` and that directory is
 * gitignored; do not commit one, and think before mailing one.
 */
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { mkdir, writeFile } from "node:fs/promises";
import { basename, join, resolve } from "node:path";
import { assertSelfContained, inlineAssets, type Stylesheet } from "./inline.ts";

const DASHBOARD = resolve(import.meta.dirname, "..");
const DIST = join(DASHBOARD, "dist");
const DATA = resolve(DASHBOARD, "..", "data");
const OUT_DIR = join(DASHBOARD, "snapshot");
const OUT = join(OUT_DIR, "aarya-terminal.html");

const TRANSCRIPT_LIMIT = 20;

function fail(message: string): never {
  console.error(`[snapshot] ${message}`);
  process.exit(1);
}

// -- the built app ----------------------------------------------------------

if (!existsSync(join(DIST, "index.html"))) {
  fail("dist/index.html is missing. `npm run snapshot` runs `npm run build` first.");
}

const html = readFileSync(join(DIST, "index.html"), "utf-8");
const assets = join(DIST, "assets");
const assetNames = existsSync(assets) ? readdirSync(assets) : [];

const scripts = assetNames.filter((name) => name.endsWith(".js"));
if (scripts.length !== 1) {
  // `inlineDynamicImports` in vite.config.ts is what holds this to one chunk.
  fail(`expected exactly one JS chunk in dist/assets, found ${scripts.length}`);
}
const scriptName = scripts[0]!;

const stylesheets: Stylesheet[] = assetNames
  .filter((name) => name.endsWith(".css"))
  .map((name) => ({ name, css: readFileSync(join(assets, name), "utf-8") }));

// -- the data ---------------------------------------------------------------

const dashboardPath = join(DATA, "dashboard.json");
if (!existsSync(dashboardPath)) fail(`${dashboardPath} does not exist - nothing to snapshot.`);
const dashboard = JSON.parse(readFileSync(dashboardPath, "utf-8"));

/**
 * `theses.json` is read separately by the terminal (the high-conviction chip)
 * and is legitimately absent - the live branch has not run Phase 6's write path
 * yet. A snapshot taken today inlines `null`, and `load.ts` treats a missing key
 * and a null the same way, so an old snapshot keeps working.
 */
const thesesPath = join(DATA, "theses.json");
const theses = existsSync(thesesPath) ? JSON.parse(readFileSync(thesesPath, "utf-8")) : null;
// Phase 11: optional until the first weekly review has run.
const readOptional = (path: string) => (existsSync(path) ? JSON.parse(readFileSync(path, "utf-8")) : null);
const playbook = readOptional(join(DATA, "strategy", "playbook.json"));
const scorecard = readOptional(join(DATA, "scorecard.json"));
// Phase 12: optional until the setup tool and the first sessions have run.
const allocation = readOptional(join(DATA, "strategy", "allocation_state.json"));
const journal = readOptional(join(DATA, "strategy", "journal.json"));
const beliefs = readOptional(join(DATA, "strategy", "beliefs.json"));
const wishlist = readOptional(join(DATA, "strategy", "requests.json"));
// The learning timeline: every weekly report and every playbook history file
// (dated names only - mirrors `listDated` in scripts/serve-data.ts).
const readDated = (sub: string) => {
  const dir = join(DATA, ...sub.split("/"));
  return (existsSync(dir) ? readdirSync(dir) : [])
    .filter((name) => /^\d{4}-\d{2}-\d{2}\.json$/.test(name))
    .sort()
    .map((name) => ({ date: basename(name, ".json"), ...JSON.parse(readFileSync(join(dir, name), "utf-8")) }));
};
const weeklyReports = readDated("weekly");
const history = readDated("strategy/history");

/** Mirrors `scripts/serve-data.ts` - close sorts after open on the same day. */
function compareSessionsNewestFirst(a: string, b: string): number {
  const dateA = a.slice(0, 10);
  const dateB = b.slice(0, 10);
  if (dateA !== dateB) return dateA < dateB ? 1 : -1;
  return (b.endsWith("-close") ? 1 : 0) - (a.endsWith("-close") ? 1 : 0);
}

const transcriptsDir = join(DATA, "transcripts");
const sessions = (existsSync(transcriptsDir) ? readdirSync(transcriptsDir) : [])
  .filter((name) => name.endsWith(".json"))
  .map((name) => basename(name, ".json"))
  .sort(compareSessionsNewestFirst)
  .slice(0, TRANSCRIPT_LIMIT);

const transcripts: Record<string, unknown> = {};
for (const id of sessions) {
  transcripts[id] = JSON.parse(readFileSync(join(transcriptsDir, `${id}.json`), "utf-8"));
}

// -- write ------------------------------------------------------------------

const out = inlineAssets({
  html,
  scriptName,
  script: readFileSync(join(assets, scriptName), "utf-8"),
  stylesheets,
  payload: { dashboard, sessions, transcripts, theses, playbook, scorecard, allocation, journal, beliefs, wishlist, weeklyReports, history },
});

try {
  assertSelfContained(out);
} catch (error) {
  fail(error instanceof Error ? error.message : String(error));
}

await mkdir(OUT_DIR, { recursive: true });
await writeFile(OUT, out, "utf-8");

const kb = (Buffer.byteLength(out, "utf-8") / 1024).toFixed(0);
console.log(
  `[snapshot] ${OUT}\n[snapshot] ${kb} KB · ${sessions.length} session(s) · ` +
    `${dashboard.recent_trades?.length ?? 0} trade(s) · ` +
    `${theses ? `${theses.open?.length ?? 0} open thesis/theses` : "no theses.json"} · ` +
    `session ${dashboard.session_id}`,
);
