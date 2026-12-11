import type { Absence, ApprovalsPage, Balances } from "@/lib/api/types";
import type { Settled } from "@/lib/api/request";
import { load, type PageApi } from "@/lib/server/page-api";
import { can, type Viewer } from "@/lib/session/viewer";
import { cn } from "@/lib/utils";

import { MyApprovals } from "./my-approvals";
import { MyBalances } from "./my-balances";
import { WhosOut } from "./whos-out";

/** How many waiting requests the Command Center lists; the inbox has the rest. */
const APPROVALS_SHOWN = 3;

export interface TimeAndLeaveData {
  out: Settled<Absence[]>;
  /** Null for accounts that are not employees, who have no leave of their own. */
  balances: Settled<Balances> | null;
  /** Null for people who decide no requests. */
  approvals: Settled<ApprovalsPage> | null;
}

/** Reads the day's figures in parallel; the Command Center starts this alongside its summary. */
export async function loadTimeAndLeave(api: PageApi, viewer: Viewer): Promise<TimeAndLeaveData> {
  const [out, balances, approvals] = await Promise.all([
    load(api.GET("/availability")),
    viewer.employee ? load(api.GET("/leave/balances")) : null,
    can(viewer, "leave.approve")
      ? load(api.GET("/approvals", { params: { query: { status: "pending", mine: true, limit: APPROVALS_SHOWN } } }))
      : null,
  ]);
  return { out, balances, approvals };
}

/** Today at a glance: who is out, what waits for your decision, and the leave you have left. */
export function TimeAndLeave({ data }: { data: TimeAndLeaveData }) {
  const tiles = 1 + Number(data.approvals !== null) + Number(data.balances !== null);
  return (
    <section aria-labelledby="today-heading" className="flex flex-col gap-4">
      <h2 id="today-heading" className="text-xl text-fg">
        Today
      </h2>
      <div className={cn("grid gap-grout", tiles === 3 ? "lg:grid-cols-3" : tiles === 2 && "md:grid-cols-2")}>
        <div className="enter-tile" style={{ "--stagger": 4 }}>
          <WhosOut result={data.out} />
        </div>
        {data.approvals && (
          <div className="enter-tile" style={{ "--stagger": 5 }}>
            <MyApprovals result={data.approvals} />
          </div>
        )}
        {data.balances && (
          <div className="enter-tile" style={{ "--stagger": 6 }}>
            <MyBalances result={data.balances} />
          </div>
        )}
      </div>
    </section>
  );
}
