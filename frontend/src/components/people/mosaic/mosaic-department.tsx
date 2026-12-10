import type { CSSProperties } from "react";
import Link from "next/link";

import { DepartmentChip } from "@/components/verve/department-chip";
import { formatDate, tenure } from "@/lib/people/dates";
import { hueColor } from "@/lib/people/department-hue";
import { tenureBand, type MosaicDepartment } from "@/lib/people/mosaic";

import styles from "./mosaic.module.css";

interface MosaicDepartmentProps {
  department: MosaicDepartment;
  /** This block's place on the page, so blocks drop in one after another. */
  order: number;
  today: string;
}

/**
 * One department as a block of tiles, longest-serving first. Each tile is a
 * link to the person's profile; its name for screen readers says everything
 * the hover card shows. The data-* values feed that card.
 */
export function MosaicDepartmentBlock({ department, order, today }: MosaicDepartmentProps) {
  const headingId = `mosaic-${department.id}`;
  const count = department.people.length;
  return (
    <section aria-labelledby={headingId} className="glaze flex break-inside-avoid flex-col gap-4 rounded-card border border-grout p-5">
      <div className="flex items-baseline justify-between gap-3">
        <h2 id={headingId} className="text-lg text-fg">
          <DepartmentChip name={department.name} hue={department.hue} />
        </h2>
        <p className="text-sm text-fg-muted tabular-nums">
          {count} {count === 1 ? "person" : "people"}
        </p>
      </div>
      <ul className={styles.wall} style={{ "--hue": hueColor(department.hue) }}>
        {department.people.map((person, index) => {
          const band = tenureBand(person.join_date, today);
          const joined = formatDate(person.join_date);
          const howLong = tenure(person.join_date, today);
          const style: CSSProperties = { "--glaze": band.glaze, "--block": order, "--order": index };
          return (
            <li key={person.id}>
              <Link
                href={`/app/people/${person.id}`}
                prefetch={false}
                className={styles.tile}
                style={style}
                aria-label={`${person.name}, ${person.title}. Joined ${joined}.${person.status === "notice" ? " Serving notice." : ""}`}
                data-person={person.id}
                data-name={person.name}
                data-title={person.title}
                data-code={person.code}
                data-color={person.tile_color}
                data-department={department.name}
                data-hue={department.hue}
                data-joined={joined}
                data-tenure={howLong}
                data-status={person.status}
              />
            </li>
          );
        })}
      </ul>
    </section>
  );
}
