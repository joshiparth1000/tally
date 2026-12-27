import { destination } from "./routes";
export const pendingReview = "/reconcile?resume=1";
export const resuming = location.pathname + location.search === pendingReview;
export type Transaction = {
  id: string;
  version: string;
  kind: "transaction";
  merchant: string;
  date: string | null;
  amount: number | null;
  category: string | null;
  account: string | null;
  state: string;
  outcome: string | null;
  reason: string | null;
  error: string | null;
  remember: boolean;
  duplicate: boolean;
  created: number;
};
export type Schedule = {
  id: string;
  version: string;
  kind: "schedule";
  label: string;
};
export type Overview = {
  exceptions: {
    title: string;
    n: number;
    url?: string;
    hint?: string;
    advisory?: boolean;
  }[];
  stats: { processed: number; automatic: number };
  items: Transaction[];
  schedules: Schedule[];
  discrepancies: number;
  alerts: string[];
  last: number;
  recent: Transaction[];
};
export type EventRow = { event: string; stamp: number; detail: string | null };
let lastInteraction = Date.now();
for (const name of ["pointerdown", "keydown", "touchstart"])
  window.addEventListener(
    name,
    () => {
      lastInteraction = Date.now();
    },
    { passive: true },
  );
export async function api<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch("/api/v1/" + path, {
    credentials: "same-origin",
    cache: "no-store",
    redirect: "error",
    headers: {
      "X-Tally": "1",
      ...(Date.now() - lastInteraction > 30000 && !body
        ? { "X-Tally-Passive": "1" }
        : {}),
      ...(body ? { "Content-Type": "application/json" } : {}),
    },
    method: body ? "POST" : "GET",
    body: body ? JSON.stringify(body) : undefined,
  });
  if (response.status === 401 && path !== "login") {
    location.replace(
      "/login?next=" +
        encodeURIComponent(destination(location.pathname + location.search)),
    );
    throw Error("Session expired");
  }
  const data = await response.json().catch(() => null);
  if (!response.ok || !data)
    throw Error(
      typeof data?.detail === "string"
        ? data.detail
        : "Tally is unavailable. Try again.",
    );
  return data;
}
