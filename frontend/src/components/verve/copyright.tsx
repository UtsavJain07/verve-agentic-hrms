import { cn } from "@/lib/utils";

/** The licence, on GitHub: viewing the repository is allowed, any other use needs permission. */
export const LICENSE_URL = "https://github.com/UtsavJain07/verve-agentic-hrms/blob/main/LICENSE";

export const COPYRIGHT_NOTICE = "© 2026 Utsav Jain. All rights reserved.";

/** The copyright line at the foot of the public pages and of every app page. */
export function Copyright({ className }: { className?: string }) {
  return (
    <p className={cn("text-sm text-fg-muted", className)}>
      <a href={LICENSE_URL} className="rounded-tile hover:text-fg">
        {COPYRIGHT_NOTICE}
      </a>
    </p>
  );
}
