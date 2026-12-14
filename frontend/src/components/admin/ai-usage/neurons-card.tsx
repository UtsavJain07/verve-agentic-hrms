import { useId } from "react";

import { formatNeurons, type NeuronUsage } from "@/lib/ai/usage";

import { ClassBar } from "./class-bar";
import { UsageRing } from "./usage-ring";

/**
 * The embedding and reranking account's day: neurons used against the
 * daily allowance shared by every embedding and rerank, with the reserve
 * marked, and how the classes used them.
 */
export function NeuronsCard({ neurons, order }: { neurons: NeuronUsage; order: number }) {
  const headingId = useId();
  return (
    <article
      data-testid="ai-usage-neurons"
      aria-labelledby={headingId}
      className="enter-tile flex flex-col gap-5 rounded-card border border-grout bg-surface-1 p-5 shadow-glaze"
      style={{ "--stagger": Math.min(order, 11) }}
    >
      <header className="flex flex-col gap-1">
        <h3 id={headingId} className="text-md font-medium text-fg">
          Workers AI neurons
        </h3>
        <p className="text-xs text-fg-muted">Embeddings and reranking share one daily allowance, reset at midnight UTC.</p>
      </header>
      <div className="flex justify-center">
        <UsageRing
          label="Neurons today"
          used={neurons.used}
          limit={neurons.limit}
          reserve={neurons.interactive_reserve}
          order={order * 2}
          format={formatNeurons}
          unit="neurons"
        />
      </div>
      <ClassBar byClass={neurons.by_class} unit="Neurons" format={formatNeurons} />
    </article>
  );
}
