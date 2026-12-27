import { Exceptions, exceptionCount, ExceptionHistory } from "./exceptions";
import { Coverage, Automation } from "./oversight";
import { Evidence, Health, Merchants, Refunds } from "./insights";
import {
  useEffect,
  useState,
  useRef,
  type ReactNode,
  type FormEvent,
} from "react";
import { createRoot } from "react-dom/client";
import {
  QueryClient,
  QueryClientProvider,
  useQuery,
  useMutation,
  useQueryClient,
} from "@tanstack/react-query";
import * as Dialog from "@radix-ui/react-dialog";
import {
  House,
  Inbox as Tray,
  ArrowLeftRight,
  ScanLine,
  History,
  ChevronRight,
  Check,
  LogOut,
  UserRound,
  ArrowUpRight,
  ArrowDownLeft,
  AlertTriangle,
  CheckCircle2,
  Search,
  ArrowLeft,
  X,
  Eye,
  EyeOff,
  Clock3,
  Menu,
} from "lucide-react";
import {
  api,
  pendingReview,
  resuming,
  type Overview,
  type Transaction,
  type Schedule,
  type EventRow,
} from "./api";
import "./style.css";
const path = location.pathname;
const params = new URLSearchParams(location.search);
const links = [
  ["/", "Home", House],
  ["/inbox", "Inbox", Tray],
  ["/reconcile", "Reconcile", ArrowLeftRight],
  ["/receipts", "Receipts", ScanLine],
  ["/activity", "Activity", History],
] as const;
const title = links.find(([url]) => url === path)?.[1] ?? "Review";
const emailed = (path === "/review" || path === "/receipts") && !!location.hash;
const token = emailed ? location.hash.slice(1) : "";
if (emailed) history.replaceState(null, "", path);
window.addEventListener("pageshow", (e) => {
  if (e.persisted) location.reload();
});
window.addEventListener("hashchange", () => {
  if (location.hash && (path === "/review" || path === "/receipts"))
    location.reload();
});
document.title = (path === "/login" ? "Sign in" : title) + " · Tally";
const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: false, staleTime: 10000 } },
});
const money = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
});
const amount = (v: number | null) =>
  v == null ? "Check amount" : money.format(v / 100);
function when(v: number) {
  return new Date(v * 1000).toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}
function Brand() {
  return (
    <a className="brand" href="/">
      <img src="/tally.svg" width={38} height={38} alt="" />
      Tally
    </a>
  );
}
function Notice({ children }: { children: ReactNode }) {
  return (
    <div className="warning" role="alert">
      <AlertTriangle size={18} />
      <span>{children}</span>
    </div>
  );
}
function Login() {
  const [visible, set] = useState(false);
  const login = useMutation({
    mutationFn: (body: unknown) => api("login", body),
    onSuccess: () => {
      const dest = params.get("next");
      location.replace(
        dest === pendingReview
          ? pendingReview
          : (links.find(([url]) => url === dest)?.[0] ?? "/"),
      );
    },
  });
  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const data = new FormData(e.currentTarget);
    login.mutate({
      password: data.get("password"),
      remember: data.has("remember"),
    });
  }
  return (
    <div className="login">
      <form onSubmit={submit} className="panel stack">
        <Brand />
        <div>
          <h1>Welcome back</h1>
          <p>Sign in with your Actual Budget password.</p>
        </div>
        {login.error && <Notice>{login.error.message}</Notice>}
        <input
          hidden
          autoComplete="username"
          name="username"
          value="Tally"
          readOnly
        />
        <label>
          Password
          <div className="pass">
            <input
              name="password"
              required
              type={visible ? "text" : "password"}
              autoComplete="current-password"
              autoFocus
            />
            <button
              type="button"
              aria-label={visible ? "Hide password" : "Show password"}
              onClick={() => set(!visible)}
            >
              {visible ? <EyeOff /> : <Eye />}
            </button>
          </div>
        </label>
        <label className="flex items-center gap-2">
          <input type="checkbox" name="remember" />
          Remember this device for 30 days
        </label>
        <button className="solid" disabled={login.isPending}>
          Sign in <ChevronRight size={16} />
        </button>
      </form>
    </div>
  );
}
function Profile({ mode }: { mode: string }) {
  const logout = useMutation({
    mutationFn: () => api("logout", {}),
    onSuccess: () => location.replace("/login"),
  });
  return (
    <Dialog.Root>
      <Dialog.Trigger aria-label="Account settings" className="profile">
        <UserRound size={19} />
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className="shade" />
        <Dialog.Content className="panel sheet stack">
          <div className="line">
            <Dialog.Title>Account settings</Dialog.Title>
            <Dialog.Close aria-label="Close">
              <X size={20} />
            </Dialog.Close>
          </div>
          <Dialog.Description>
            Signed in with your Actual Budget password. Tally manages this
            session separately.
          </Dialog.Description>
          <div className="line">
            Processor <strong>{mode}</strong>
          </div>
          {logout.error && <Notice>{logout.error.message}</Notice>}
          <button
            className="solid"
            disabled={logout.isPending}
            onClick={() => logout.mutate()}
          >
            <LogOut size={18} />
            Sign out
          </button>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
function HistoryDetails({ id }: { id: string }) {
  const [open, set] = useState(false);
  return (
    <details onToggle={(e) => set(e.currentTarget.open)}>
      <summary>Processing history</summary>
      {open && <Timeline id={id} />}
    </details>
  );
}
function Timeline({ id }: { id: string }) {
  const { data, error } = useQuery({
    queryKey: ["events", id],
    queryFn: () => api<EventRow[]>("activity/" + id),
  });
  return (
    <div className="timeline">
      <Evidence id={id} />
      {error ? (
        <Notice>{error.message}</Notice>
      ) : !data ? (
        "Loading…"
      ) : !data.length ? (
        "No recorded events."
      ) : (
        data.map((v, i) => (
          <div key={i}>
            <time>{when(v.stamp)}</time>
            <strong>{v.event}</strong>
            {v.detail && <p>{v.detail}</p>}
          </div>
        ))
      )}
    </div>
  );
}
function Row({ t }: { t: Transaction }) {
  const [open, set] = useState(params.get("transaction") === t.id);
  const incoming = (t.amount ?? 0) > 0;
  return (
    <div className="entry">
      <button
        className="rowlink"
        aria-expanded={open}
        onClick={() => set(!open)}
      >
        <span className={incoming ? "mark in" : "mark"}>
          {incoming ? <ArrowDownLeft /> : <ArrowUpRight />}
        </span>
        <span className="grow min-w-0">
          <b>{t.merchant}</b>
          <small>
            {[t.date, t.category].filter(Boolean).join(" · ") ||
              when(t.created)}
          </small>
        </span>
        <span className="right">
          <b>{amount(t.amount)}</b>
          <small>{t.outcome || t.state}</small>
        </span>
        <ChevronRight className={open ? "turn" : ""} size={16} />
      </button>
      {open && (
        <div className="detail">
          {t.reason && <p>{t.reason}</p>}
          <Timeline id={t.id} />
        </div>
      )}
    </div>
  );
}
function Activity() {
  const tab = params.get("tab");
  return (
    <>
      <h1>Activity</h1>
      <div className="buttons mb-5">
        {[
          "Transactions",
          "Coverage",
          "Merchants",
          "Refunds",
          "Rules",
          "Exceptions",
        ].map((name) => (
          <a
            key={name}
            className="btn"
            aria-current={
              (tab || "transactions") === name.toLowerCase()
                ? "page"
                : undefined
            }
            href={
              name === "Transactions"
                ? "/activity"
                : "/activity?tab=" + name.toLowerCase()
            }
          >
            {name}
          </a>
        ))}
      </div>
      {tab === "exceptions" ? (
        <ExceptionHistory />
      ) : tab === "coverage" ? (
        <Coverage />
      ) : tab === "rules" ? (
        <Automation />
      ) : tab === "merchants" ? (
        <Merchants />
      ) : tab === "refunds" ? (
        <Refunds />
      ) : (
        <Transactions />
      )}
    </>
  );
}
function Transactions() {
  const [q, search] = useState(""),
    [cursor, set] = useState<number[]>([]);
  const transaction = params.get("transaction") || "0";
  const merchant = params.get("merchant") || "0";
  const view = params.get("view") ?? "all";
  const { data, error } = useQuery({
    queryKey: ["activity", transaction, merchant, q, view, cursor.at(-1)],
    queryFn: () =>
      api<{ items: Transaction[]; more: boolean }>(
        "activity?" +
          new URLSearchParams({
            transaction,
            merchant,
            view,
            q,
            before: String(cursor.at(-1) ?? 0),
          }),
      ),
  });
  return (
    <>
      <p>
        {view === "all"
          ? "Explore transactions and their processing history."
          : view + " · last 7 days"}
      </p>
      <div className="bar">
        <label className="search">
          <Search size={18} />
          <input
            type="search"
            placeholder="Search merchant, date or outcome"
            aria-label="Search activity"
            maxLength={120}
            value={q}
            onChange={(e) => {
              search(e.target.value);
              set([]);
            }}
          />
        </label>
        {(transaction !== "0" || view !== "all" || merchant !== "0") && (
          <a href="/activity">Clear filter</a>
        )}
      </div>
      <div className="panel">
        {error ? (
          <Notice>{error.message}</Notice>
        ) : !data ? (
          <p>Loading…</p>
        ) : data.items.length ? (
          data.items.map((t) => <Row key={t.id} t={t} />)
        ) : (
          <p>No transactions found.</p>
        )}
      </div>
      <div className="line mt-4">
        <button
          disabled={!cursor.length}
          onClick={() => set(cursor.slice(0, -1))}
        >
          Newer
        </button>
        <button
          disabled={!data?.more}
          onClick={() => set([...cursor, Number(data?.items.at(-1)?.id)])}
        >
          Older
        </button>
      </div>
    </>
  );
}
function Home({ d }: { d: Overview }) {
  const pending = d.items.filter((t) => t.state === "pending").length;
  const failures = d.items.length - pending;
  const tasks = [
    ["Processing exceptions", failures + exceptionCount(d), "/inbox"],
    ["Transactions to review", pending, "/inbox"],
    ["Recurring recommendations", d.schedules.length, "/inbox"],
    ["Statement discrepancies", d.discrepancies, pendingReview],
  ] as const;
  return (
    <>
      <h1>Overview</h1>
      <div className="health">
        <a href="/?health=1">Automation health →</a>
        {d.alerts.length ? (
          <Notice>Check {d.alerts.join(", ")}.</Notice>
        ) : (
          <span className="flex gap-2 items-center">
            <CheckCircle2 size={17} />
            No reported service errors
          </span>
        )}
        <small>
          {d.last
            ? "Last Gmail poll · " + when(d.last)
            : "Waiting for the first Gmail poll"}
        </small>
      </div>
      <section className="hero">
        <div className="flex items-center gap-2">
          <Clock3 size={16} /> Last 7 days
        </div>
        <div className="metrics">
          {[
            ["Processed", d.stats.processed, "/activity?view=processed"],
            ["Automatic", d.stats.automatic, "/activity?view=automatic"],
            ["Pending now", pending, "/inbox"],
          ].map(([name, n, url]) => (
            <a href={String(url)} key={name}>
              <strong>{n}</strong>
              {name}
            </a>
          ))}
        </div>
      </section>
      <div className="split">
        <div className="stack">
          {tasks.some((t) => t[1] > 0) ? (
            <section className="panel">
              <h2>Needs attention</h2>
              {tasks.map(([name, n, url]) =>
                n > 0 ? (
                  <a key={name} href={url} className="task">
                    <span>{name}</span>
                    <b>{n}</b>
                    <ChevronRight size={16} />
                  </a>
                ) : null,
              )}
            </section>
          ) : (
            <div className="panel">
              <h2>You’re all caught up</h2>
              <p>No outstanding reviews.</p>
            </div>
          )}
          <section className="panel">
            <h2>Quick actions</h2>
            <div className="quick">
              <a href="/receipts">
                <ScanLine />
                Scan receipt
              </a>
              <a href="/reconcile">
                <ArrowLeftRight />
                Reconcile
              </a>
            </div>
          </section>
        </div>
        <section className="panel">
          <div className="line">
            <h2>Recent activity</h2>
            <a href="/activity">See all</a>
          </div>
          {d.recent.map((t) => (
            <Row key={t.id} t={t} />
          ))}
          {!d.recent.length && <p>No transactions yet.</p>}
        </section>
      </div>
    </>
  );
}
type PickRow = { id: string; version: string; kind: string; action: string };
function Inbox({ d }: { d: Overview }) {
  const client = useQueryClient();
  const [selected, set] = useState<Record<string, PickRow>>({});
  const [bulk, toggle] = useState(false);
  const save = useMutation({
    mutationFn: (picks: PickRow[]) =>
      api<{ saved: number }>("decisions", { picks }),
    onSuccess: async () => {
      set({});
      toggle(false);
      await client.invalidateQueries();
    },
  });
  function submit(picks: PickRow[]) {
    const n = picks.filter(
      (p) => p.action === "ignored" || p.action === "duplicate",
    ).length;
    if (n && !confirm("Reject or mark duplicate " + n + " transaction(s)?"))
      return;
    save.mutate(picks);
  }
  function controls(t: Schedule | Transaction) {
    const opts =
      t.kind === "schedule"
        ? { create: "Create schedule", keep: "Ignore", later: "Remind later" }
        : {
            approved: "Approve",
            ignored: "Reject",
            ...(t.remember ? { remember: "Approve & remember" } : {}),
            ...(t.duplicate ? { duplicate: "Mark duplicate" } : {}),
          };
    const key = t.kind + t.id;
    const pick = (action: string) => ({
      action,
      id: t.id,
      kind: t.kind,
      version: t.version,
    });
    return (
      <div className="buttons">
        {bulk ? (
          <select
            aria-label={
              "Choose action for " +
              (t.kind === "transaction" ? t.merchant : t.label)
            }
            value={selected[key]?.action ?? ""}
            onChange={(e) => {
              const next = { ...selected };
              if (!e.target.value) delete next[key];
              else next[key] = pick(e.target.value);
              set(next);
            }}
          >
            <option value="">Leave pending</option>
            {Object.entries(opts).map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </select>
        ) : (
          <>
            {Object.entries(opts).map(([v, l], i) => (
              <button
                disabled={save.isPending}
                className={!i ? "solid" : v === "ignored" ? "reject" : ""}
                key={v}
                onClick={() => submit([pick(v)])}
              >
                {l}
              </button>
            ))}
            {t.kind === "transaction" && (
              <a className="btn" href={"/review?edit=" + t.id}>
                Edit
              </a>
            )}
          </>
        )}
      </div>
    );
  }
  const n = Object.keys(selected).length;
  return (
    <>
      <div className="line">
        <h1>Inbox</h1>
        {(d.schedules.length > 0 ||
          d.items.some((t) => t.state === "pending")) && (
          <button
            disabled={
              save.isPending ||
              (!d.schedules.length &&
                !d.items.some((t) => t.state === "pending"))
            }
            onClick={() => {
              set({});
              toggle(!bulk);
            }}
          >
            {bulk ? "Cancel" : "Select actions"}
          </button>
        )}
      </div>
      <p>Review outstanding decisions across your accounts.</p>
      <Exceptions />
      {d.exceptions
        .filter((x) => x.url)
        .map((x) => (
          <section key={x.title} className="panel mt-6">
            <a href={x.url}>
              {x.title} · {x.n}
            </a>
            <p>{x.hint}</p>
          </section>
        ))}
      {save.error && (
        <Notice>
          {save.error.message} <a href="/inbox">Refresh</a>
        </Notice>
      )}
      {save.data && (
        <div role="status" className="success">
          <Check /> {save.data.saved} saved
        </div>
      )}
      {!d.items.length && !d.schedules.length && !exceptionCount(d) && (
        <div className="panel mt-6">
          No pending transaction or recurring reviews.
        </div>
      )}
      {["failed", "pending"].map((state) => {
        const items = d.items.filter((t) => t.state === state);
        return items.length ? (
          <section className="stack mt-6" key={state}>
            <h2>
              {state === "failed" ? "Needs attention" : "Pending approval"} ·{" "}
              {items.length}
            </h2>
            {items.map((t) => (
              <article key={t.id} className="panel stack">
                <div>
                  <div className="line">
                    <b>{t.merchant}</b>
                    <b>{amount(t.amount)}</b>
                  </div>
                  <p>
                    {[t.date, t.account, t.category]
                      .filter(Boolean)
                      .join(" · ")}
                  </p>
                </div>
                {(t.reason || t.error) && (
                  <Notice>{t.reason || t.error}</Notice>
                )}
                <HistoryDetails id={t.id} />
                {state === "pending" ? (
                  controls(t)
                ) : (
                  <p>Check this transaction in Actual before retrying.</p>
                )}
              </article>
            ))}
          </section>
        ) : null;
      })}
      {!!d.schedules.length && (
        <section className="stack mt-6">
          <h2>Recommendations · {d.schedules.length}</h2>
          {d.schedules.map((s) => (
            <article key={s.id} className="panel stack">
              <b>{s.label}</b>
              {controls(s)}
            </article>
          ))}
        </section>
      )}
      {bulk && (
        <div className="save">
          <button
            className="solid"
            disabled={!n || n > 100 || save.isPending}
            onClick={() => submit(Object.values(selected))}
          >
            {n > 100 ? "Choose up to 100 actions" : "Save actions · " + n}
          </button>
        </div>
      )}
    </>
  );
}
function Workspace() {
  const ref = useRef<HTMLDivElement>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const el = ref.current!;
    const receipt = path === "/receipts";
    async function start() {
      const edit = path === "/review" ? params.get("edit") : null;
      if (path === "/review" && !token && !edit)
        throw Error(
          "Open the original email or choose a pending review in your inbox.",
        );
      const key =
        token ||
        (
          await api<{ token: string }>("workspace", {
            purpose: receipt ? "receipt" : edit ? "edit" : "upload",
            ...(edit ? { item: Number(edit) } : {}),
          })
        ).token;
      const { openEditor } = await import("./workspace");
      await openEditor(el, key, receipt, resuming);
    }
    start().catch((e) => setError(e.message));
  }, []);
  return (
    <div className="workspace">
      <a className="back" href={params.has("edit") ? "/inbox" : "/"}>
        <ArrowLeft size={16} />
        {params.has("edit") ? "Inbox" : "Home"}
      </a>
      {error ? (
        <Notice>{error}</Notice>
      ) : (
        <div id="workspace-root" ref={ref}>
          Opening…
        </div>
      )}
    </div>
  );
}
function App() {
  const [compact, collapse] = useState(false);
  const session = useQuery({
    queryKey: ["session"],
    queryFn: () => api<{ mode: string }>("session"),
    enabled:
      !emailed &&
      path !== "/login" &&
      !(path === "/receipts" && params.has("done")),
    refetchInterval: 60000,
  });
  const overview = useQuery({
    queryKey: ["overview"],
    queryFn: () => api<Overview>("overview"),
    enabled: !!session.data,
    refetchInterval: ["/", "/inbox"].includes(path) ? 60000 : false,
  });
  if (path === "/login") return <Login />;
  if (path === "/receipts" && params.has("done")) {
    return (
      <div className="email stack">
        <Brand />
        <p>
          {sessionStorage.getItem("receiptStatus") || "Receipt session closed."}
        </p>
        <a href="/receipts">Start another receipt</a>
      </div>
    );
  }
  if (emailed)
    return (
      <div className="email">
        <div className="line">
          <Brand />
          {path === "/receipts" && <span className="pill">Dry run</span>}
        </div>
        <Workspace />
      </div>
    );
  if (session.error) return <Notice>{session.error.message}</Notice>;
  if (!session.data)
    return (
      <div className="login">
        <Brand />
      </div>
    );
  const d = overview.data;
  const count = d ? d.items.length + d.schedules.length + exceptionCount(d) : 0;
  return (
    <div className={compact ? "shell compact" : "shell"}>
      <div className="sidebar">
        <div className="line">
          <Brand />
          <button
            aria-label="Toggle sidebar"
            onClick={() => collapse(!compact)}
          >
            <Menu size={18} />
          </button>
        </div>
        <div className="nav">
          {links.map(([url, name, Icon]) => (
            <a
              key={name}
              title={name}
              href={url}
              aria-current={path === url ? "page" : undefined}
            >
              <Icon size={21} />
              <span>{name}</span>
              {url === "/inbox" && count > 0 && <b>{count}</b>}
            </a>
          ))}
        </div>
      </div>
      <div className="body">
        <div className="top">
          <Brand />
          <div className="flex gap-3 items-center">
            {session.data.mode === "dry-run" && (
              <span className="pill">Dry run</span>
            )}
            <Profile mode={session.data.mode} />
          </div>
        </div>
        {path === "/" && params.has("health") ? (
          <Health />
        ) : path === "/activity" ? (
          <Activity />
        ) : path === "/inbox" || path === "/" ? (
          overview.error ? (
            <Notice>{overview.error.message}</Notice>
          ) : !d ? (
            "Loading…"
          ) : path === "/inbox" ? (
            <Inbox d={d} />
          ) : (
            <Home d={d} />
          )
        ) : (
          <Workspace />
        )}
      </div>
    </div>
  );
}
createRoot(document.getElementById("root")!).render(
  <QueryClientProvider client={queryClient}>
    <App />
  </QueryClientProvider>,
);
