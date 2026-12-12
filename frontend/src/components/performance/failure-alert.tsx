import { CircleAlert } from "lucide-react";

/** Why something was not saved, in plain words, above the buttons that would try again. */
export function FailureAlert({ title, detail }: { title: string; detail: string }) {
  return (
    <div role="alert" className="flex items-start gap-2.5 rounded-tile border border-vermilion/45 bg-vermilion/10 px-3 py-2.5">
      <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-vermilion" />
      <p className="text-md text-fg">
        <span className="font-medium">{title}.</span> {detail}
      </p>
    </div>
  );
}
