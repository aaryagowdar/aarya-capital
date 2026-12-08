/**
 * Generates `src/types/generated.ts` from `schemas/`.
 *
 * PLAN.md section 5: the terminal's TypeScript types are GENERATED from the
 * schemas, never hand-written. That is the whole mechanism by which a contract
 * drift between the Scribe and the UI becomes a build error instead of a blank
 * panel discovered three weeks later - so this runs ahead of `dev`, `build` and
 * `test` alike, and the generated file is committed so a reviewer can see the
 * shape the UI is compiled against.
 */
import { compileFromFile } from "json-schema-to-typescript";
import { mkdir, writeFile } from "node:fs/promises";
import { dirname, resolve } from "node:path";

const ROOT = resolve(import.meta.dirname, "..", "..");
const OUT = resolve(import.meta.dirname, "..", "src", "types", "generated.ts");

// `name` is the interface json-schema-to-typescript derives from the schema's
// "title". Asserting it here means renaming a title is a loud failure rather
// than a silently-missing export.
const SOURCES = [
  { file: "schemas/dashboard.json", name: "DashboardAggregate" },
  { file: "schemas/transcript.json", name: "SessionTranscript" },
  // Not part of the dashboard aggregate - the terminal reads data/theses.json
  // separately for the high-conviction chip, so its shape is a contract too.
  { file: "schemas/theses.json", name: "OpenAndArchivedTheses" },
];

const OPTIONS = {
  bannerComment: "",
  additionalProperties: false,
  style: { singleQuote: false },
  cwd: ROOT,
};

const header = `/**
 * GENERATED FILE - do not edit by hand.
 *
 * Regenerate with \`npm run gen:types\` (which \`dev\`, \`build\` and \`test\` all
 * run first). Source of truth: ${SOURCES.map((s) => s.file).join(", ")}.
 */
`;

const parts = [];
for (const { file, name } of SOURCES) {
  const ts = await compileFromFile(resolve(ROOT, file), { ...OPTIONS, declareExternallyReferenced: true });
  parts.push(`// ---- ${file} ${"-".repeat(Math.max(0, 60 - file.length))}\n\n${ts.trim()}\n`);
  if (!ts.includes(`interface ${name}`)) {
    throw new Error(`${file} did not produce an interface named ${name}; check its "title".`);
  }
}

await mkdir(dirname(OUT), { recursive: true });
await writeFile(OUT, `${header}\n${parts.join("\n")}`, "utf-8");
console.log(`[gen:types] wrote ${OUT}`);
