import { describe, expect, it } from "vitest";
import { assertSelfContained, inlineAssets, safeJson } from "../scripts/inline.ts";

/**
 * `npm run snapshot` had no test at all, and shipped a file that opened to a
 * wall of raw JavaScript for two whole phases. Both defects were invisible to
 * everything the script did check - it printed a byte count and exited 0.
 *
 * So the inputs here are deliberately hostile in the two ways a real bundle and
 * a real transcript are hostile: a minified chunk full of `$&`, and model-
 * written prose containing `</script>`.
 */

const HTML = [
  "<!doctype html>",
  '<html lang="en" class="dark">',
  "<head>",
  '<link rel="stylesheet" crossorigin href="./assets/index-B9z0xNNW.css">',
  '<script type="module" crossorigin src="./assets/index-Hs7duCa1.js"></script>',
  "</head>",
  '<body><div id="root"></div></body>',
  "</html>",
].join("\n");

const SCRIPT_NAME = "index-Hs7duCa1.js";
const STYLE_NAME = "index-B9z0xNNW.css";

/** The four replacement patterns `String.replace` expands, all of which really
 *  do occur in a minified React bundle. */
const BUNDLE = 'function r(t){return t.replace(/x/,"$&").concat("$`","$\'","$1")}//end';

const STYLES = [{ name: STYLE_NAME, css: ":root{--x:1px}" }];

function inline(payload: unknown = { ok: true }, script = BUNDLE) {
  return inlineAssets({ html: HTML, scriptName: SCRIPT_NAME, script, stylesheets: STYLES, payload });
}

describe("safeJson", () => {
  it("escapes `<` so a payload cannot close the script tag it sits in", () => {
    const json = safeJson({ body: "the CIO wrote </script> in a memo" });
    expect(json).not.toContain("<");
    expect(json).toContain("\\u003c/script>");
  });

  it("still parses back to the original value", () => {
    // `\u003c` is a valid JSON escape, so escaping costs nothing on the way in.
    const value = { body: "a</script>b", n: 1, nested: { t: "<div>" } };
    expect(JSON.parse(safeJson(value))).toEqual(value);
  });

  it("escapes the two separators that are legal in JSON and fatal in JS", () => {
    // Matched by codepoint on purpose: U+2028 and U+2029 are invisible, and a
    // regex holding a literal space instead would rewrite every space.
    const json = safeJson({ body: "a\u2028b\u2029c" });
    expect(json).toContain("\\u2028");
    expect(json).toContain("\\u2029");
    expect(json).not.toContain("\u2028");
    expect(JSON.parse(json)).toEqual({ body: "a\u2028b\u2029c" });
  });

  it("leaves an ordinary space alone", () => {
    expect(JSON.parse(safeJson({ body: "two words" }))).toEqual({ body: "two words" });
  });
});

describe("inlineAssets", () => {
  it("copies the bundle in verbatim, `$&` and all", () => {
    // The defect this exists to catch: passing the bundle as a *replacement
    // string* makes `$&` expand to the matched `<script src=...>` tag, which
    // closes the module script and dumps the rest of the bundle onto the page.
    const out = inline();
    expect(out).toContain(BUNDLE);
    expect(out).not.toContain("index-Hs7duCa1.js");
  });

  it("inlines the stylesheet and drops the link", () => {
    const out = inline();
    expect(out).toContain("<style>\n:root{--x:1px}\n</style>");
    expect(out).not.toContain("index-B9z0xNNW.css");
  });

  it("produces a self-contained file", () => {
    expect(() => assertSelfContained(inline())).not.toThrow();
  });

  it("survives a transcript body that contains a closing script tag", () => {
    const payload = { transcripts: { s: { body: "see </script> for details" } } };
    const out = inline(payload);
    expect(() => assertSelfContained(out)).not.toThrow();

    // And the data still reaches the page intact.
    const json = /window\.__AARYA_DATA__ = (.*);<\/script>/.exec(out)?.[1];
    expect(JSON.parse(json!)).toEqual(payload);
  });

  it("throws rather than emitting a half-inlined file", () => {
    expect(() =>
      inlineAssets({
        html: HTML, scriptName: "nope.js", script: BUNDLE, stylesheets: STYLES, payload: {},
      }),
    ).toThrow(/could not find the <script>/);

    expect(() =>
      inlineAssets({
        html: HTML,
        scriptName: SCRIPT_NAME,
        script: BUNDLE,
        stylesheets: [{ name: "missing.css", css: "" }],
        payload: {},
      }),
    ).toThrow(/could not find the <link>/);
  });
});

describe("assertSelfContained", () => {
  it("catches a block that was closed early", () => {
    // Two emitted blocks, four closing tags: the shape the broken snapshot had.
    expect(() =>
      assertSelfContained("<script>a</script></script><script>b</script></script>"),
    ).toThrow(/expected 2 <\/script> in the snapshot, found 4/);
  });

  it("does not flag React's own escaped closing tag", () => {
    // The bundle contains `"<script><\/script>"`. Counting opening tags reports
    // a perfectly good file as broken; only the unescaped closing tag matters.
    const withReact = '<script>d</script>\n<script type="module">\nu.innerHTML="<script><\\/script>"\n</script>';
    expect(() => assertSelfContained(withReact)).not.toThrow();
  });

  it("catches a leftover reference to dist/assets", () => {
    expect(() =>
      assertSelfContained('<script>a</script><script src="./assets/index.js"></script>'),
    ).toThrow(/external script/);
    expect(() =>
      assertSelfContained('<script>a</script><script>b</script><link rel="stylesheet" href="./x.css">'),
    ).toThrow(/external stylesheet/);
  });
});

describe("the real built bundle", () => {
  it("passes the guard end to end", async () => {
    // The regression in full: inline the actual chunk from dist/ and assert the
    // artifact. Skipped when dist/ is absent, since `npm run test` does not
    // build - but `npm run snapshot` runs the same assertion before writing.
    const { existsSync, readFileSync, readdirSync } = await import("node:fs");
    const { join, resolve } = await import("node:path");
    const dist = resolve(import.meta.dirname, "..", "dist");
    if (!existsSync(join(dist, "index.html"))) return;

    const assets = join(dist, "assets");
    const names = readdirSync(assets);
    const scriptName = names.find((n) => n.endsWith(".js"))!;
    const out = inlineAssets({
      html: readFileSync(join(dist, "index.html"), "utf-8"),
      scriptName,
      script: readFileSync(join(assets, scriptName), "utf-8"),
      stylesheets: names
        .filter((n) => n.endsWith(".css"))
        .map((n) => ({ name: n, css: readFileSync(join(assets, n), "utf-8") })),
      payload: { dashboard: { session_id: "2026-08-20-close" } },
    });
    expect(() => assertSelfContained(out)).not.toThrow();
    expect(out).toContain("window.__AARYA_DATA__");
  });
});
