import { shortDate, splitSessionId } from "../lib/format";
import type { TopStory as Story } from "../lib/story";
import { Panel } from "./Panel";

/**
 * [2] Top Story hero - the Researcher's headline and subline.
 *
 * When the story was carried forward from an earlier session the panel says so
 * in the header, with the session that wrote it. That is not decoration: the
 * Researcher does not run at the close, so between roughly 15:00 and the next
 * morning the newest story on record is always the morning's, and a hero that
 * did not say which meeting wrote it would silently present stale news as now.
 */
export function TopStory({ story }: { story: Story }) {
  const provenance = story.sessionId ? splitSessionId(story.sessionId) : null;

  return (
    <Panel
      label="Top Story"
      meta={
        provenance ? (
          <span className={story.current ? "text-term-muted" : "text-term-accent"}>
            {story.current ? "" : "carried from "}
            {shortDate(provenance.date)} {provenance.session}
          </span>
        ) : null
      }
      bodyClassName="flex flex-col justify-center px-4 py-5"
    >
      {story.headline ? (
        <>
          <h3 className="text-balance text-xl leading-tight font-semibold tracking-tight text-term-text sm:text-2xl">
            {story.headline}
          </h3>
          {story.subline ? (
            <p className="mt-3 text-pretty text-sm leading-relaxed text-term-muted">
              {story.subline}
            </p>
          ) : null}
        </>
      ) : (
        <p className="font-mono text-[11px] leading-relaxed text-term-dim">
          No Researcher briefing on record. The Researcher runs at the open only, and fails open —
          a session can legitimately complete with no story at all.
        </p>
      )}
    </Panel>
  );
}
