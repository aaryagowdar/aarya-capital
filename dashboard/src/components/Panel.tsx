import type { ReactNode } from "react";

interface PanelProps {
  label: string;
  /** Small right-aligned text in the header rule - a count, a note, a chip. */
  meta?: ReactNode;
  children: ReactNode;
  className?: string;
  bodyClassName?: string;
}

/** The one panel chrome: amber all-caps key, hairline rule, dark body. */
export function Panel({ label, meta, children, className = "", bodyClassName = "" }: PanelProps) {
  return (
    // `aria-label` promotes the <section> to a landmark. Without an accessible
    // name a <section> has no role at all, so the panels would be invisible to
    // both a screen reader and every `getByRole("region")` in the suite.
    <section aria-label={label} className={`term-panel flex min-h-0 flex-col ${className}`}>
      <header className="flex shrink-0 items-baseline justify-between gap-3 border-b border-term-border px-3 py-2">
        <h2 className="term-label">{label}</h2>
        {meta ? <div className="font-mono text-[11px] text-term-muted">{meta}</div> : null}
      </header>
      <div className={`min-h-0 flex-1 ${bodyClassName}`}>{children}</div>
    </section>
  );
}

/**
 * The empty state, used everywhere an array can legitimately be empty.
 *
 * It takes a `reason`, not just a "no data" string, because the schema is
 * explicit that empty is normal for most of these arrays and the reader needs
 * to know which kind of empty they are looking at - no events today versus the
 * events feed being rate-limited are very different facts.
 */
export function Empty({ reason }: { reason: string }) {
  return (
    <div className="flex h-full min-h-24 items-center justify-center px-4 py-6 text-center">
      <p className="max-w-md font-mono text-[11px] leading-relaxed text-term-dim">{reason}</p>
    </div>
  );
}
