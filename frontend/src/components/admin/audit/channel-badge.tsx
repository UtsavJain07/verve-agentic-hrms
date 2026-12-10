import { Cog, Monitor, Plug, Sparkles, type LucideIcon } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { CHANNEL_LABELS, type Channel } from "@/lib/audit/format";

// Lapis belongs to AI alone, so only the agent's changes wear it.
const CHANNELS: Record<Channel, { icon: LucideIcon; tone: "neutral" | "ai" }> = {
  ui: { icon: Monitor, tone: "neutral" },
  agent: { icon: Sparkles, tone: "ai" },
  mcp: { icon: Plug, tone: "neutral" },
  system: { icon: Cog, tone: "neutral" },
};

/** Where a change came from, as an icon and a word. */
export function ChannelBadge({ channel }: { channel: Channel }) {
  const { icon: Icon, tone } = CHANNELS[channel];
  return (
    <Badge tone={tone}>
      <Icon aria-hidden />
      {CHANNEL_LABELS[channel]}
    </Badge>
  );
}
