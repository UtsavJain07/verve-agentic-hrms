import { createElement, Suspense, useEffect, useRef, type ComponentType, type ReactNode, type Ref } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { ViewerProvider } from "@/components/session/viewer-provider";
import type { Permission, Role } from "@/lib/api/types";
import type { AnnouncementSource } from "@/lib/announcements/mappers";
import type { CandidateSource, CycleSource, GoalSource, KeyResultSource, PersonSource, PlacementSource, ReviewSource } from "@/lib/performance/mappers";
import type { Viewer } from "@/lib/session/viewer";

/*
 * Fixtures for the performance and announcements tests, shaped like the
 * API's answers. Everyone in them is synthetic, like everyone in the demo.
 */

function slugOf(name: string): string {
  return name.toLowerCase().replace(/\s+/g, "-");
}

/** A person as the API refers to them. */
export function employee(name: string, overrides: Partial<PersonSource> = {}): PersonSource & { work_email: string } {
  return {
    id: `emp-${slugOf(name)}`,
    name,
    tile_color: "#c8643c",
    title: "Software Engineer",
    department: { name: "Engineering" },
    work_email: `${slugOf(name).replace(/-/g, ".")}@example.com`,
    ...overrides,
  };
}

export function keyResultSource(id: string, overrides: Partial<KeyResultSource> = {}): KeyResultSource {
  return {
    id,
    title: "Payslip questions answered within a day",
    start_value: "0.00",
    target_value: "20.00",
    current_value: "5.00",
    unit: "questions",
    sort_order: 0,
    progress: "25.0",
    version: 1,
    ...overrides,
  };
}

export function goalSource(id: string, overrides: Partial<GoalSource> = {}): GoalSource {
  return {
    id,
    employee: employee("Priya Nair"),
    cycle_id: "cycle-h2-2026",
    title: "Make payroll questions rare",
    description: "Fewer people should need to ask how their pay was worked out.",
    status: "active",
    due_on: "2026-12-31",
    progress: "25.0",
    key_results: [keyResultSource(`${id}-kr-1`)],
    can_edit: true,
    version: 1,
    ...overrides,
  };
}

export function cycleSource(id: string, overrides: Partial<CycleSource> = {}): CycleSource {
  return {
    id,
    name: "H2 2026",
    kind: "h2",
    year: 2026,
    starts_on: "2026-07-01",
    ends_on: "2026-12-31",
    self_due: "2026-12-15",
    manager_due: "2026-12-31",
    status: "active",
    version: 1,
    ...overrides,
  };
}

export function reviewSource(id: string, overrides: Partial<ReviewSource> = {}): ReviewSource {
  return {
    id,
    cycle_id: "cycle-h2-2026",
    employee: employee("Priya Nair"),
    reviewer: employee("Arjun Mehta", { title: "Engineering Manager" }),
    status: "self_pending",
    self_rating: null,
    self_text: null,
    self_submitted_at: null,
    manager_rating: null,
    manager_text: null,
    manager_submitted_at: null,
    can_submit_self: false,
    can_submit_manager: false,
    version: 1,
    ...overrides,
  };
}

export function placementSource(name: string, performance: number, potential: number, version = 1, canPlace = true): PlacementSource {
  return { employee: employee(name), performance, potential, version, can_place: canPlace };
}

export function candidateSource(name: string, suggested: number | null = null, canPlace = true): CandidateSource {
  return { employee: employee(name), suggested_performance: suggested, can_place: canPlace };
}

export function announcementSource(id: string, overrides: Partial<AnnouncementSource> = {}): AnnouncementSource {
  return {
    id,
    title: "Office closed on Friday",
    body_md: "The **Bengaluru** office is closed on Friday for maintenance.",
    priority: "normal",
    pinned: false,
    audience: "everyone",
    audience_ids: [],
    audience_names: [],
    status: "published",
    publish_at: null,
    published_at: "2026-12-09T04:30:00Z",
    author: { name: "Meera Iyer", tile_color: "#3c8c64" },
    reactions: [{ kind: "thumbs_up", count: 3, mine: false }],
    version: 1,
    ...overrides,
  };
}

/* Who is signed in, for the pages that ask. */

const PERMISSIONS: Record<Role, Permission[]> = {
  employee: ["directory.read", "leave.apply"],
  manager: ["directory.read", "leave.apply", "leave.approve", "performance.calibrate"],
  hr: ["directory.read", "leave.apply", "leave.manage", "employee.write", "performance.manage", "performance.calibrate", "announcements.manage"],
  admin: ["directory.read", "admin.users", "performance.calibrate", "announcements.manage"],
};

/** A viewer with the role's talent permissions and, unless left out, a person record named `name`. */
export function viewerAs(role: Role, name: string | null = "Priya Nair"): Viewer {
  const person = name === null ? null : employee(name);
  return {
    userId: `user-${role}`,
    email: person?.work_email ?? "admin@example.com",
    role,
    permissions: PERMISSIONS[role],
    employee: person && { id: person.id, code: "VRV-0001", name: person.name, title: person.title ?? "", tileColor: person.tile_color ?? "" },
  };
}

/** A query cache for one test: no retries, and nothing goes stale while it runs. */
export function testQueryClient(): QueryClient {
  return new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity }, mutations: { retry: false } } });
}

/** The API's clock, already read, so pages that ask for "today" need no request for it. */
export function withClock(client: QueryClient, today = "2026-12-10"): QueryClient {
  client.setQueryData(["clock"], { today, timeZone: "Asia/Kolkata", offsetMs: 0 });
  return client;
}

/** `children` as a page has them: the viewer, the query cache, and a boundary to wait in. */
export function pageWrapper(client: QueryClient, viewer: Viewer) {
  const Viewing = ViewerProvider as ComponentType<{ viewer: Promise<Viewer | null>; children?: ReactNode }>;
  return function Wrapper({ children }: { children: ReactNode }) {
    return createElement(Viewing, { viewer: Promise.resolve(viewer) }, createElement(QueryClientProvider, { client }, createElement(Suspense, null, children)));
  };
}

/*
 * A fake API behind the generated client. Each test answers the requests it
 * expects; anything else gets the 501 the API sends for routes still to be
 * built. Every request is kept (cloned) for the test to look at.
 *
 *   const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));
 *   vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));
 */

type Answer = (request: Request, match: RegExpExecArray) => Response | Promise<Response>;

export interface FakeApi {
  /** Answers `method path` (a pattern over the path after /api/proxy, query string included). */
  on(method: string, path: RegExp, answer: Answer): void;
  fetch(request: Request): Promise<Response>;
  /** The requests made so far, oldest first. */
  requests: Request[];
  /** The requests to `method` paths matching `path`. */
  sent(method: string, path: RegExp): Request[];
}

export function fakeApi(): FakeApi {
  const routes: { method: string; path: RegExp; answer: Answer }[] = [];
  const requests: Request[] = [];
  const pathOf = (request: Request) => {
    const url = new URL(request.url);
    return `${url.pathname.replace(/^\/api\/proxy/, "")}${url.search}`;
  };
  return {
    on(method, path, answer) {
      // The latest answer for a route wins, so a test can change it halfway.
      routes.unshift({ method, path, answer });
    },
    async fetch(request) {
      requests.push(request.clone());
      const path = pathOf(request);
      for (const route of routes) {
        const match = route.path.exec(path);
        if (route.method === request.method && match) {
          return route.answer(request, match);
        }
      }
      return problemResponse(501, "not-implemented", `${request.method} ${path} is not answered in this test.`);
    },
    requests,
    sent(method, path) {
      return requests.filter((request) => request.method === method && path.test(pathOf(request)));
    },
  };
}

/** The API's problem answer: `urn:verve:problem:<slug>` with the status. */
export function problemResponse(status: number, slug: string, detail = "The API refused this in a test."): Response {
  return new Response(JSON.stringify({ type: `urn:verve:problem:${slug}`, title: slug, status, detail }), {
    status,
    headers: { "content-type": "application/problem+json" },
  });
}

/** A module standing in for @/lib/api/client: the generated client, sending through `send`. */
export async function apiClientMock(send: (request: Request) => Promise<Response>) {
  const { default: createClient } = await import("openapi-fetch");
  return { api: createClient({ baseUrl: "http://web.test/api/proxy", fetch: (request: Request) => send(request) }) };
}

/*
 * Motion without the animation, for components that drag. Like the shared
 * motion mock, `m.*` render their plain element and every animation prop is
 * dropped; in addition the drag callbacks listen for "motion-dragstart",
 * "motion-drag" and "motion-dragend" events whose `detail` is Motion's pan
 * info, so a test can drag with dispatchEvent.
 *
 *   vi.mock("motion/react", async () => (await import("../../support/talent")).motionMock);
 */

const MOTION_PROPS = new Set([
  "initial",
  "animate",
  "exit",
  "variants",
  "transition",
  "custom",
  "layout",
  "layoutId",
  "layoutDependency",
  "whileHover",
  "whileTap",
  "whileInView",
  "whileDrag",
  "whileFocus",
  "drag",
  "dragSnapToOrigin",
  "dragMomentum",
  "dragElastic",
  "dragConstraints",
  "dragListener",
  "dragControls",
  "dragTransition",
]);

const DRAG_EVENTS = { onDragStart: "motion-dragstart", onDrag: "motion-drag", onDragEnd: "motion-dragend" } as const;

type DragHandler = (event: Event, info: unknown) => void;

const components = new Map<string, ComponentType<Record<string, unknown>>>();

function plain(tag: string): ComponentType<Record<string, unknown>> {
  let component = components.get(tag);
  if (!component) {
    component = function Plain({ ref, ...props }: Record<string, unknown> & { ref?: Ref<Element> }) {
      const node = useRef<Element | null>(null);
      const handlers = Object.entries(DRAG_EVENTS).flatMap(([prop, type]) =>
        typeof props[prop] === "function" ? [[type, props[prop] as DragHandler] as const] : [],
      );
      useEffect(() => {
        const element = node.current;
        if (!element) {
          return;
        }
        const listeners = handlers.map(([type, handler]) => [type, (event: Event) => handler(event, (event as CustomEvent).detail)] as const);
        listeners.forEach(([type, listener]) => element.addEventListener(type, listener));
        return () => listeners.forEach(([type, listener]) => element.removeEventListener(type, listener));
      });
      const kept = Object.fromEntries(Object.entries(props).filter(([name]) => !MOTION_PROPS.has(name) && !(name in DRAG_EVENTS)));
      const setRef = (element: Element | null) => {
        node.current = element;
        if (typeof ref === "function") {
          ref(element);
        } else if (ref) {
          ref.current = element;
        }
      };
      return createElement(tag, { ...kept, ref: setRef });
    };
    components.set(tag, component);
  }
  return component;
}

const m = new Proxy({}, { get: (_target, tag: string) => plain(tag) }) as Record<string, ComponentType<Record<string, unknown>>>;

function passThrough({ children }: { children?: ReactNode }) {
  return children;
}

export const motionMock = {
  m,
  motion: m,
  AnimatePresence: passThrough,
  LazyMotion: passThrough,
  MotionConfig: passThrough,
  domAnimation: {},
  domMax: {},
};

/** Drags `element` the way Motion reports it: a start, one move, and a release at `point` (page coordinates). */
export function dragTo(element: Element, point: { x: number; y: number }) {
  element.dispatchEvent(new CustomEvent("motion-dragstart", { detail: { point } }));
  element.dispatchEvent(new CustomEvent("motion-drag", { detail: { point } }));
  element.dispatchEvent(new CustomEvent("motion-dragend", { detail: { point } }));
}
