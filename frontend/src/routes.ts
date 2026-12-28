import {
  House,
  Inbox,
  ArrowLeftRight,
  ScanLine,
  ListOrdered,
  Undo2,
  Store,
  Workflow,
  TriangleAlert,
  ListChecks,
  HeartPulse,
  ExternalLink,
  type LucideIcon,
} from "lucide-react";

type Link = readonly [string, string, LucideIcon];
export const primary: Link[] = [
  ["/", "Home", House],
  ["/inbox", "Inbox", Inbox],
  ["/reconcile", "Reconcile", ArrowLeftRight],
  ["/receipts", "Receipts", ScanLine],
];
export const groups: { name: string; links: Link[] }[] = [
  {
    name: "Transactions",
    links: [
      ["/transactions", "Transactions", ListOrdered],
      ["/refunds", "Refunds", Undo2],
      ["/merchants", "Merchants", Store],
    ],
  },
  {
    name: "Automation",
    links: [
      ["/rules", "Rules & Learning", Workflow],
      ["/exceptions", "Exceptions", TriangleAlert],
      ["/coverage", "Coverage", ListChecks],
    ],
  },
  {
    name: "System",
    links: [
      ["/health", "System Health", HeartPulse],
      ["https://budget.pajos.us", "Open Actual Budget", ExternalLink],
    ],
  },
];
export const secondary = groups
  .flatMap((g) => g.links)
  .filter(([url]) => url.startsWith("/"));
const links = [...primary, ...secondary];
// Only named internal destinations and recognized filters may survive login.
export function destination(input: string | null) {
  if (!input?.startsWith("/") || input.startsWith("//")) return "/";
  const [raw, query] = input.split("?");
  let url = raw;
  const p = new URLSearchParams(query);
  if (url === "/activity")
    url =
      secondary.find(([to]) => to.slice(1) === p.get("tab"))?.[0] ??
      "/transactions";
  if (url === "/" && p.has("health")) url = "/health";
  if (!links.some(([to]) => to === url) && url !== "/review") return "/";
  const clean = new URLSearchParams();
  const fields =
    url === "/transactions"
      ? ["transaction", "merchant", "start", "end"]
      : url === "/review"
        ? ["edit"]
        : [];
  for (const field of fields) {
    const v = p.get(field);
    if (v && /^[1-9]\d{0,17}$/.test(v)) clean.set(field, v);
  }
  const view = p.get("view");
  if (
    url === "/transactions" &&
    view &&
    [
      "processed",
      "automatic",
      "reviewed",
      "failed",
      "delayed",
      "uncleaned",
    ].includes(view)
  )
    clean.set("view", view);
  if (url === "/reconcile" && p.get("resume") === "1") clean.set("resume", "1");
  return url + (clean.size ? "?" + clean : "");
}
if (
  location.pathname === "/activity" ||
  (location.pathname === "/" &&
    new URLSearchParams(location.search).has("health"))
)
  history.replaceState(
    history.state,
    "",
    destination(location.pathname + location.search),
  );
export const path = location.pathname;
export const title = links.find(([url]) => url === path)?.[1] ?? "Review";
