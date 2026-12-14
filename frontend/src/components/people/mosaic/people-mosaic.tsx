import type { CSSProperties } from "react";
import Link from "next/link";

import { PageProblem } from "@/components/feedback/page-problem";
import { Button } from "@/components/ui/button";
import type { Settled } from "@/lib/api/request";
import type { EmployeeCard } from "@/lib/api/types";
import { TENURE_BANDS, groupByDepartment, tenureBand } from "@/lib/people/mosaic";
import { load, pageApi, type PageApi } from "@/lib/server/page-api";

import styles from "./mosaic.module.css";
import { MosaicDepartmentBlock } from "./mosaic-department";
import { MosaicHover } from "./mosaic-hover";

/** 100 people a page, at most 20 pages: the whole company, with a firm upper bound. */
const PAGE_SIZE = 100;
const MAX_PAGES = 20;

/** Everyone still at the company (people who have left are not part of the wall). */
async function loadEveryone(api: PageApi): Promise<Settled<EmployeeCard[]>> {
  const people: EmployeeCard[] = [];
  let cursor: string | undefined;
  for (let page = 0; page < MAX_PAGES; page += 1) {
    const result = await load(api.GET("/people", { params: { query: { limit: PAGE_SIZE, sort: "join_date", cursor } } }));
    if (!result.ok) {
      return result;
    }
    people.push(...result.data.items);
    if (!result.data.next_cursor) {
      break;
    }
    cursor = result.data.next_cursor;
  }
  return { ok: true, data: people };
}

/** The key to the glaze: four sample tiles in a neutral ink, each with how many people it covers. */
function TenureKey({ people, today }: { people: EmployeeCard[]; today: string }) {
  const counts = new Map<string, number>();
  for (const person of people) {
    const { label } = tenureBand(person.join_date, today);
    counts.set(label, (counts.get(label) ?? 0) + 1);
  }
  return (
    <ul aria-label="How long people have been here" className="flex flex-wrap items-center gap-x-5 gap-y-2" style={{ "--hue": "var(--text)" }}>
      <li className="text-sm text-fg-muted">The fuller the glaze, the longer here:</li>
      {TENURE_BANDS.map((band) => {
        const style: CSSProperties = { "--glaze": band.glaze };
        return (
          <li key={band.label} className="flex items-center gap-2 text-sm text-fg-muted">
            <span aria-hidden className={styles.swatch} style={style} />
            {band.label}
            <span className="text-fg tabular-nums">{counts.get(band.label) ?? 0}</span>
          </li>
        );
      })}
    </ul>
  );
}

/**
 * The whole company as a wall of tiles, rendered on the server: one block per
 * department, each tile a person. Only the hover card runs in the browser.
 * Tenure counts up to today by the API's clock, never this server's: the two
 * can be days apart, or months on a stack frozen at its anchor date.
 */
export async function PeopleMosaic() {
  const api = await pageApi();
  const [result, meta] = await Promise.all([loadEveryone(api), load(api.GET("/meta"))]);
  if (!result.ok) {
    return <PageProblem problem={result.problem} />;
  }
  const people = result.data;
  if (people.length === 0) {
    return (
      <section className="glaze flex flex-col items-start gap-4 rounded-card border border-grout p-8">
        <h2 className="text-2xl text-fg">No one here yet</h2>
        <p className="max-w-prose text-md text-fg-muted">The mosaic fills in as people join. Add the first person from the directory.</p>
        <Button asChild variant="secondary">
          <Link href="/app/people">Open the directory</Link>
        </Button>
      </section>
    );
  }
  if (!meta.ok) {
    return <PageProblem problem={meta.problem} />;
  }
  const today = meta.data.clock.today;
  const departments = groupByDepartment(people);

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-3">
        <p className="text-lg text-fg-muted">
          <span className="text-fg tabular-nums">{people.length}</span> people in{" "}
          <span className="text-fg tabular-nums">{departments.length}</span> departments, longest-serving first.
        </p>
        <TenureKey people={people} today={today} />
      </div>
      <MosaicHover>
        <div className="columns-1 gap-grout md:columns-2 2xl:columns-3 [&>section]:mb-grout">
          {departments.map((department, index) => (
            <MosaicDepartmentBlock key={department.id} department={department} order={index} today={today} />
          ))}
        </div>
      </MosaicHover>
    </div>
  );
}
