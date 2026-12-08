import { mkdirSync, writeFileSync } from "node:fs";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { Writable } from "node:stream";
import type { IncomingMessage, ServerResponse } from "node:http";
import { describe, expect, it } from "vitest";
import { compareSessionsNewestFirst, listSessions, serveDataDir } from "../scripts/serve-data";

function fakeDataDir(sessionIds: string[]): string {
  const root = mkdtempSync(join(tmpdir(), "aarya-data-"));
  mkdirSync(join(root, "transcripts"), { recursive: true });
  writeFileSync(join(root, "dashboard.json"), JSON.stringify({ session_id: sessionIds[0] }));
  for (const id of sessionIds) {
    writeFileSync(join(root, "transcripts", `${id}.json`), JSON.stringify({ session_id: id }));
  }
  writeFileSync(join(root, "..", "outside-the-data-dir.txt"), "secret");
  return root;
}

describe("compareSessionsNewestFirst", () => {
  it("puts the afternoon above the morning of the same day", () => {
    // `2026-08-20-close` < `2026-08-20-open` lexically, so a plain reverse sort
    // would open the picker on the morning after the close has already run.
    const sorted = ["2026-08-19-open", "2026-08-20-open", "2026-08-20-close"].sort(
      compareSessionsNewestFirst,
    );
    expect(sorted).toEqual(["2026-08-20-close", "2026-08-20-open", "2026-08-19-open"]);
  });
});

describe("listSessions", () => {
  it("lists the transcripts on disk, newest first", () => {
    const dir = fakeDataDir(["2026-08-19-open", "2026-08-20-close", "2026-08-20-open"]);
    expect(listSessions(dir)).toEqual([
      "2026-08-20-close",
      "2026-08-20-open",
      "2026-08-19-open",
    ]);
  });

  it("caps the list", () => {
    const dir = fakeDataDir(["2026-08-18-open", "2026-08-19-open", "2026-08-20-open"]);
    expect(listSessions(dir, 2)).toHaveLength(2);
  });

  it("returns nothing when there is no transcripts directory yet", () => {
    expect(listSessions(mkdtempSync(join(tmpdir(), "aarya-empty-")))).toEqual([]);
  });
});

type Middleware = (req: IncomingMessage, res: ServerResponse, next: () => void) => void;

/**
 * A writable that stands in for the ServerResponse.
 *
 * It has to be a real stream, not an object literal with `end()`: the happy
 * path pipes a `createReadStream` into it, and a fake that only implements
 * `end` would pass every error-path test while never once exercising the
 * branch that actually serves a file.
 */
class FakeResponse extends Writable {
  statusCode = 200;
  chunks: Buffer[] = [];
  setHeader(): void {}
  override _write(chunk: Buffer | string, _enc: unknown, done: () => void): void {
    this.chunks.push(Buffer.from(chunk));
    done();
  }
  get body(): string {
    return Buffer.concat(this.chunks).toString("utf-8");
  }
}

/** Drives the plugin's middleware directly - no server, no ports. */
async function request(dir: string, url: string) {
  const plugin = serveDataDir(dir);
  let handler: Middleware | undefined;
  const configureServer = plugin.configureServer as (server: unknown) => void;
  configureServer({ middlewares: { use: (fn: Middleware) => void (handler = fn) } });
  if (!handler) throw new Error("plugin registered no middleware");

  const res = new FakeResponse();
  return new Promise<{ status: number; body: string }>((resolve) => {
    res.on("finish", () => resolve({ status: res.statusCode, body: res.body }));
    handler!({ url } as IncomingMessage, res as unknown as ServerResponse, () =>
      resolve({ status: 0, body: "passed through" }),
    );
  });
}

describe("serveDataDir", () => {
  it("synthesizes the session index", async () => {
    const dir = fakeDataDir(["2026-08-20-open", "2026-08-20-close"]);
    const { status, body } = await request(dir, "/data/transcripts/index.json");
    expect(status).toBe(200);
    expect(JSON.parse(body)).toEqual(["2026-08-20-close", "2026-08-20-open"]);
  });

  it("passes non-/data requests through to Vite", async () => {
    const dir = fakeDataDir(["2026-08-20-open"]);
    expect(await request(dir, "/src/main.tsx")).toEqual({ status: 0, body: "passed through" });
  });

  it("404s a transcript that is not on disk", async () => {
    const dir = fakeDataDir(["2026-08-20-open"]);
    expect((await request(dir, "/data/transcripts/1999-01-01-open.json")).status).toBe(404);
  });

  it("refuses to escape the data directory", async () => {
    // This server only ever runs on the developer's own machine, but a
    // middleware that reads whatever the URL names is not worth the two lines
    // the guard costs.
    const dir = fakeDataDir(["2026-08-20-open"]);
    expect((await request(dir, "/data/../outside-the-data-dir.txt")).status).toBe(403);
    expect((await request(dir, "/data/%2e%2e/outside-the-data-dir.txt")).status).toBe(403);
  });

  it("serves a real file from inside the directory", async () => {
    const dir = fakeDataDir(["2026-08-20-open"]);
    const { status } = await request(dir, "/data/dashboard.json");
    expect(status).toBe(200);
  });
});
