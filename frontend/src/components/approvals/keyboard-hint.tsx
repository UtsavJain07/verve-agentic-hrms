const KEYS = [
  { key: "A", action: "approve" },
  { key: "R", action: "reject" },
  { key: "J", action: "next" },
  { key: "K", action: "previous" },
] as const;

/** The inbox's keys, always on show so nobody has to guess them. */
export function KeyboardHint() {
  return (
    <p className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm text-fg-muted" data-testid="keyboard-hint">
      <span>Keys:</span>
      {KEYS.map(({ key, action }) => (
        <span key={key} className="inline-flex items-center gap-1.5">
          <kbd className="inline-flex h-6 min-w-6 items-center justify-center rounded-[6px] border border-grout-strong bg-surface-2 px-1.5 font-mono text-xs text-fg shadow-glaze">
            {key}
          </kbd>
          {action}
        </span>
      ))}
    </p>
  );
}
