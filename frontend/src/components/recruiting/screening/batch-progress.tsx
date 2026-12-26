import { batchPercent, batchStatusText, isBatchOpen, type ScreeningBatch } from "@/lib/recruiting/screening";

/**
 * How far a screening batch has got: a bar that fills as applicants are
 * screened, and the same in words. The bar grows by transform alone, and not
 * at all under reduced motion.
 */
export function BatchProgress({ batch }: { batch: ScreeningBatch }) {
  const percent = batchPercent(batch);
  const text = batchStatusText(batch);
  const open = isBatchOpen(batch);
  return (
    <div className="flex flex-col gap-2" data-testid="batch-progress" data-status={batch.status}>
      <div
        role="progressbar"
        aria-label="Screening progress"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent}
        aria-valuetext={text}
        className="relative h-2 overflow-hidden rounded-full bg-surface-3"
      >
        <div
          className="absolute inset-0 origin-left rounded-full bg-terracotta transition-transform duration-ui ease-out motion-reduce:transition-none"
          style={{ transform: `scaleX(${percent / 100})` }}
        />
      </div>
      <p role={open ? "status" : undefined} className="text-sm text-fg-muted tabular-nums">
        {text}
      </p>
    </div>
  );
}
