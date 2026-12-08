import { createReadStream, existsSync, readdirSync, statSync } from "node:fs";
import { extname, join, normalize, resolve, sep } from "node:path";
import type { Connect, Plugin, ViteDevServer } from "vite";

/** The repo's `data/` directory, one level above `dashboard/`. */
export const DATA_DIR = resolve(import.meta.dirname, "..", "..", "data");

/** Newest first, capped - the Firm Chat session picker shows ~20. */
export const TRANSCRIPT_LIMIT = 20;

/**
 * Session ids present on disk, newest first.
 *
 * There is no index file in `data/` and the Scribe does not write one, so the
 * picker's session list is synthesized from the directory itself. Filenames are
 * `<YYYY-MM-DD>-<session>.json` and `close` sorts before `open` lexically, so a
 * plain reverse sort would put the morning above the afternoon on the same day.
 * The comparator orders by date, then close-after-open.
 */
export function listSessions(dir: string = DATA_DIR, limit = TRANSCRIPT_LIMIT): string[] {
  const transcripts = join(dir, "transcripts");
  if (!existsSync(transcripts)) return [];
  return readdirSync(transcripts)
    .filter((name) => name.endsWith(".json"))
    .map((name) => name.slice(0, -".json".length))
    .sort(compareSessionsNewestFirst)
    .slice(0, limit);
}

export function compareSessionsNewestFirst(a: string, b: string): number {
  const rank = (id: string): [string, number] => [
    id.slice(0, 10),
    id.endsWith("-close") ? 1 : 0,
  ];
  const [dateA, sessionA] = rank(a);
  const [dateB, sessionB] = rank(b);
  if (dateA !== dateB) return dateA < dateB ? 1 : -1;
  return sessionB - sessionA;
}

/**
 * The dated weekly files (`YYYY-MM-DD.json`) in one of these directories,
 * oldest first. Only dated names are listed: `strategy/history/` also holds
 * `memory-before-v<n>.json` backups, which are not playbooks.
 */
export const DATED_DIRS = ["weekly", "strategy/history"] as const;
const DATED = /^\d{4}-\d{2}-\d{2}\.json$/;

export function listDated(dir: string, sub: string): string[] {
  const target = join(dir, ...sub.split("/"));
  if (!existsSync(target)) return [];
  return readdirSync(target)
    .filter((name) => DATED.test(name))
    .map((name) => name.slice(0, -".json".length))
    .sort();
}

const JSON_MIME = "application/json; charset=utf-8";

const MIME: Record<string, string | undefined> = {
  ".json": JSON_MIME,
  ".csv": "text/csv; charset=utf-8",
};

/**
 * Serves the repo's `data/` directory at `/data/**` in both `vite dev` and
 * `vite preview`, and synthesizes `/data/transcripts/index.json`.
 *
 * Paths are resolved and then checked to be inside `DATA_DIR` before anything
 * is opened. This server only ever runs on the developer's own machine, but a
 * middleware that will happily read `../../.env` because the URL said so is not
 * worth the two lines it saves.
 */
export function serveDataDir(dir: string = DATA_DIR): Plugin {
  const middleware: Connect.NextHandleFunction = (req, res, next) => {
    const url = (req.url ?? "").split("?")[0] ?? "";
    if (!url.startsWith("/data/")) return next();

    if (url === "/data/transcripts/index.json") {
      res.setHeader("Content-Type", JSON_MIME);
      res.setHeader("Cache-Control", "no-store");
      res.end(JSON.stringify(listSessions(dir)));
      return;
    }

    const dated = DATED_DIRS.find((sub) => url === `/data/${sub}/index.json`);
    if (dated) {
      res.setHeader("Content-Type", JSON_MIME);
      res.setHeader("Cache-Control", "no-store");
      res.end(JSON.stringify(listDated(dir, dated)));
      return;
    }

    let decoded: string;
    try {
      decoded = decodeURIComponent(url.slice("/data/".length));
    } catch {
      res.statusCode = 400;
      res.end("bad path");
      return;
    }

    const target = resolve(dir, normalize(decoded));
    if (target !== dir && !target.startsWith(dir + sep)) {
      res.statusCode = 403;
      res.end("outside data/");
      return;
    }
    if (!existsSync(target) || !statSync(target).isFile()) {
      res.statusCode = 404;
      res.end("not found");
      return;
    }

    res.setHeader("Content-Type", MIME[extname(target)] ?? "application/octet-stream");
    res.setHeader("Cache-Control", "no-store");
    createReadStream(target).pipe(res);
  };

  const attach = (server: ViteDevServer | { middlewares: Connect.Server }) => {
    server.middlewares.use(middleware);
  };

  return {
    name: "aarya-serve-data",
    configureServer: attach,
    configurePreviewServer: attach,
  };
}
