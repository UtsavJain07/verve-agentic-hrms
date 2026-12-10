"use client";

import { useState } from "react";
import { Command } from "cmdk";
import { LocateFixed } from "lucide-react";

import { TileAvatar } from "@/components/verve/tile-avatar";
import { findPeople, type OrgIndex } from "@/lib/org/tree";

import styles from "./org-search.module.css";

/**
 * "Fly to" search over the people on the chart: pick someone and the chart
 * glides to their card, opening any closed branch on the way.
 */
export function OrgSearch({ index, onPick }: { index: OrgIndex; onPick: (id: string) => void }) {
  const [search, setSearch] = useState("");
  const matches = findPeople(index, search);

  return (
    <Command shouldFilter={false} loop label="Find someone on the chart" className={styles.search}>
      <div className="relative">
        <LocateFixed aria-hidden className="pointer-events-none absolute top-1/2 left-3 z-10 size-4 -translate-y-1/2 text-fg-muted" />
        <Command.Input
          value={search}
          onValueChange={setSearch}
          onKeyDown={(event) => {
            if (event.key === "Escape") {
              setSearch("");
            }
          }}
          placeholder="Fly to someone…"
          className="h-10 w-full rounded-tile border border-grout-strong bg-surface-2/95 pr-3 pl-9 text-md text-fg shadow-glaze backdrop-blur-md placeholder:text-fg-muted"
        />
      </div>
      <Command.List label="People on the chart">
        {matches.map((person) => (
          <Command.Item
            key={person.id}
            value={person.id}
            onSelect={() => {
              setSearch("");
              onPick(person.id);
            }}
          >
            <TileAvatar name={person.name} color={person.tile_color} size="xs" />
            <span className="flex min-w-0 flex-col">
              <span className="truncate text-md text-fg">{person.name}</span>
              <span className="truncate text-xs text-fg-muted">{person.title}</span>
            </span>
          </Command.Item>
        ))}
      </Command.List>
      <p role="status" className="sr-only">
        {search.trim() === "" ? "" : `${matches.length} ${matches.length === 1 ? "person matches" : "people match"}`}
      </p>
    </Command>
  );
}
