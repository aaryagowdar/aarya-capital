/**
 * The inlining half of `npm run snapshot`, separated out so it can be tested.
 *
 * It was not, and it was wrong in two ways that produced a file which opened to
 * a wall of JavaScript rendered as page text - while the script printed a
 * cheerful byte count and exited 0. Both are the same class of mistake: a
 * string that looks like data and is quietly treated as code.
 */

/** Escapes a filename for embedding in a RegExp. */
export function escapeRe(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/**
 * JSON for embedding inside a `<script>` block.
 *
 * `</script>` anywhere in the payload would close the tag it sits in and the
 * rest of the page would render as text. Every agent body in these transcripts
 * is model-written prose, so this is not hypothetical.
 *
 * **The escape has to be written `"\\u003c"`, not `"<"`.** The second one
 * is the character `<` itself, so `.replace(/</g, "<")` replaces `<` with
 * `<` and the guard does nothing at all - which is exactly what shipped. The
 * same trap applies to the two line separators below, which are valid inside a
 * JSON string but terminate a JavaScript one - and those are matched as
 * `/\\u2028/` rather than as the characters themselves, because U+2028 and
 * U+2029 are invisible in an editor and render as a space in most terminals.
 * A regex that had silently become a literal space here would rewrite every
 * space in the payload.
 */
export function safeJson(value: unknown): string {
  return JSON.stringify(value)
    .replace(/</g, "\\u003c")
    .replace(/\u2028/g, "\\u2028")
    .replace(/\u2029/g, "\\u2029");
}

export interface Stylesheet {
  name: string;
  css: string;
}

export interface InlineInput {
  /** `dist/index.html`, as built. */
  html: string;
  /** The single JS chunk's filename, as referenced by the html. */
  scriptName: string;
  /** That chunk's contents. */
  script: string;
  stylesheets: Stylesheet[];
  /** Becomes `window.__AARYA_DATA__`. */
  payload: unknown;
}

/**
 * Rewrites `dist/index.html` into one self-contained file.
 *
 * **Every replacement goes through a function, never a replacement string.**
 * `String.prototype.replace` expands `$&`, `` $` ``, `$'` and `$1` inside a
 * replacement *string*, and a minified React bundle is full of them - `$&` in
 * the middle of the bundle expanded to the `<script src=...></script>` tag
 * being replaced, which closed the module script and dumped the remaining
 * ~240 KB of JavaScript onto the page as text. A replacer function is passed
 * through verbatim, so the bundle stays the bundle.
 */
export function inlineAssets({
  html,
  scriptName,
  script,
  stylesheets,
  payload,
}: InlineInput): string {
  let out = html;

  // Matched on the filename rather than on the exact tag Vite emitted - the
  // attribute order and the `crossorigin` flag are Vite's business and have
  // changed between majors.
  for (const { name, css } of stylesheets) {
    const link = new RegExp(`<link[^>]*href="[^"]*${escapeRe(name)}"[^>]*>`);
    if (!link.test(out)) {
      throw new Error(`could not find the <link> for ${name} in dist/index.html`);
    }
    out = out.replace(link, () => `<style>\n${css}\n</style>`);
  }

  // A raw `</script>` in the chunk itself cannot be escaped away - the HTML
  // parser ends the block there whatever the JavaScript meant. Bundlers emit
  // `<\/script>` for exactly this reason, so a raw one means something is
  // wrong upstream and the file must not be written.
  if (script.includes("</script>")) {
    throw new Error("the JS chunk contains a raw </script>, which cannot be inlined safely");
  }

  const tag = new RegExp(`<script[^>]*src="[^"]*${escapeRe(scriptName)}"[^>]*></script>`);
  if (!tag.test(out)) {
    throw new Error(`could not find the <script> for ${scriptName} in dist/index.html`);
  }
  out = out.replace(
    tag,
    () =>
      `<script>window.__AARYA_DATA__ = ${safeJson(payload)};</script>\n` +
      `<script type="module">\n${script}\n</script>`,
  );

  return out;
}

/**
 * How many `<script>` blocks `inlineAssets` emits: the data block, then the
 * module block. `assertSelfContained` counts closing tags against this.
 */
export const SCRIPT_BLOCKS = 2;

/**
 * What "self-contained" actually means, checked on the artifact itself.
 *
 * The snapshot's whole promise is that it opens from a `file://` URL with no
 * server and no network, and the two failures that break that promise are both
 * invisible to a byte count: a script block closed early (so the bundle renders
 * as page text) and a reference left pointing at `dist/assets` (so the page is
 * blank away from the build directory). Assert the output, not the inputs.
 *
 * **Count closing tags, not opening ones.** React's DOM code contains the
 * string `"<script><\/script>"` - one apparent opening tag, and a closing tag
 * that is escaped precisely so the HTML parser does not act on it. A balance
 * check therefore reports a correct file as broken, every time. The closing tag
 * is the only one that can truncate the block, so it is the only one that
 * counts.
 */
export function assertSelfContained(html: string, blocks: number = SCRIPT_BLOCKS): void {
  const closes = html.match(/<\/script>/g)?.length ?? 0;
  if (closes !== blocks) {
    throw new Error(
      `expected ${blocks} </script> in the snapshot, found ${closes}. ` +
        `Something in the bundle or the payload closed a block early.`,
    );
  }
  const src = /<script[^>]*\ssrc=/.exec(html);
  if (src) {
    throw new Error(`snapshot still references an external script: ${src[0]}`);
  }
  const link = /<link[^>]*rel="stylesheet"/.exec(html);
  if (link) {
    throw new Error(`snapshot still references an external stylesheet: ${link[0]}`);
  }
}
