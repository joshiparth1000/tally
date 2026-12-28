import { Overview, Trends, elapsed, type Snapshot } from "./system-health";
import { useFilter } from "./return-state";
import { Exceptions } from "./exceptions";
import { Compare } from "./oversight";
import { money, useData } from "./queries";
import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { api } from "./api";

const stamp = (v: number) =>
  v ? new Date(v * 1000).toLocaleString() : "No recent data";
function Email({ id }: { id: string }) {
  return (
    <a
      href={"https://mail.google.com/mail/u/0/#all/" + encodeURIComponent(id)}
      target="_blank"
      rel="noreferrer"
    >
      View email ↗
    </a>
  );
}
export function Evidence({ id }: { id: string }) {
  const { data, error } = useData<{
    facts: Record<string, string>;
    email: string | null;
  }>("investigate/" + id);
  return (
    <section className="insight">
      {!data ? (
        (error?.message ?? "Checking transaction…")
      ) : (
        <>
          <dl>
            {Object.entries(data.facts).map(([key, value]) => (
              <div key={key}>
                <dt>{key}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          </dl>
          <Compare id={id} />
          <div className="buttons">
            {data.email && <Email id={data.email} />}
            <a href="https://budget.pajos.us" target="_blank" rel="noreferrer">
              Open Actual ↗
            </a>
          </div>
        </>
      )}
    </section>
  );
}
type Mail = {
  mid: string;
  bank: string;
  date: string;
  expires: number;
  proof: string;
};
export function Health() {
  const { data, error, refetch } = useData<Snapshot>("health");
  const [queued, markQueued] = useState<string[]>([]);
  const scan = useMutation({
    onSuccess: () => markQueued([]),
    mutationFn: () => api<Mail[]>("health/scan", {}),
  });
  const action = useMutation({
    mutationFn: ({
      path,
      mail,
    }: {
      path: string;
      mail?: Mail | { mid: string };
    }) => api<{ message: string }>("health/" + path, mail ?? {}),
    onSuccess: (_, input) => {
      if (input.path === "replay" && input.mail) {
        const mid = input.mail.mid;
        markQueued((prev) => [...prev, mid]);
      }
      void refetch();
    },
  });
  if (!data) return <p>{error?.message ?? "Loading…"}</p>;
  function recover(path: string, mail?: Mail | { mid: string }) {
    if (
      confirm(
        "Queue extraction in dry run? This may call AI and send a real review email.",
      )
    )
      action.mutate({ path, mail });
  }
  return (
    <div className="stack insight">
      <Overview data={data} />
      <Trends data={data} />
      <h2 id="diagnostics">Diagnostics</h2>
      <Exceptions health />
      <section className="panel stack">
        <h2>Connections</h2>
        <p>Last Gmail poll · {stamp(data.poll)}</p>
        {data.services.map((s) => (
          <div key={s.name}>
            <b>{s.name}</b>
            {s.failed ? (
              <p role="alert">Failing since {stamp(s.failed)}</p>
            ) : null}
            <p>
              {s.last
                ? "Last success · " + stamp(s.last)
                : "No success recorded since startup"}
            </p>
          </div>
        ))}
        <button
          onClick={() => action.mutate({ path: "test" })}
          disabled={action.isPending}
        >
          Test Gmail and Actual
        </button>
        <small>
          AI and Google token refresh use observed requests only. If
          authorization fails, renew the Gmail grant on the trusted desktop and
          update the cluster secret.
        </small>
      </section>
      {(action.error || action.data) && (
        <p role="status">{action.error?.message ?? action.data?.message}</p>
      )}
      <section className="panel stack">
        <h2>Processing queue</h2>
        <p>
          {data.queue
            .map(
              (j) =>
                j.kind +
                " × " +
                j.n +
                " · oldest " +
                elapsed(j.age) +
                " · max attempts " +
                j.attempts,
            )
            .join(", ") || "Queue empty"}
        </p>
        <h2>Failed jobs ({data.failed.length})</h2>
        {data.failed.map((j) => (
          <div key={j.id}>
            {j.kind} · {stamp(j.stamp)} <Email id={j.mid} />{" "}
            {data.dry && j.kind === "extract" && (
              <button
                disabled={action.isPending}
                onClick={() => recover("retry/" + j.id, { mid: j.mid })}
              >
                Retry extraction
              </button>
            )}
          </div>
        ))}
      </section>
      {data.dry && (
        <section className="panel stack">
          <h2>Missed bank emails</h2>
          <p>
            Check up to 100 recent emails per bank from the last 7 days,
            including archived and trashed alerts. Only unseen messages appear,
            up to 20 per scan.
          </p>
          <button
            disabled={scan.isPending || action.isPending}
            onClick={() => scan.mutate()}
          >
            {scan.isPending ? "Checking…" : "Scan Gmail"}
          </button>
          {scan.error?.message}
          {scan.data?.length === 0 && "No missed alerts found in this scan."}
          {scan.data?.map((m) => (
            <div className="stack" key={m.mid}>
              <b>
                {m.bank} · {new Date(m.date).toLocaleString()}
              </b>
              <Email id={m.mid} />
              <button
                disabled={action.isPending || queued.includes(m.mid)}
                onClick={() => recover("replay", m)}
              >
                {queued.includes(m.mid) ? "Queued" : "Queue this notification"}
              </button>
            </div>
          ))}
        </section>
      )}
    </div>
  );
}
type Merchant = {
  sample: string;
  name: string;
  account: string;
  count: number;
  auto: number;
  last: string;
  categories: Record<string, number>;
  rules: string[];
};
type Mapping = {
  source: string;
  payee: string;
  label: string;
  account: string;
  merchant: string;
};
export function Merchants() {
  const [q, set] = useFilter("q", "");
  const { data, error, refetch } = useData<{
    groups: Merchant[];
    mappings: Mapping[];
  }>("merchants");
  const forget = useMutation({
    mutationFn: (m: Mapping) => api("merchants/forget", m),
    onSuccess: () => void refetch(),
  });
  if (!data) return <p>{error?.message ?? "Loading merchants…"}</p>;
  const rows = data.groups.filter((g) =>
    g.name.toLowerCase().includes(q.toLowerCase()),
  );
  return (
    <div className="stack insight">
      <details className="panel">
        <summary>
          Remembered statement merchants ({data.mappings.length})
        </summary>
        {data.mappings.map((m) => (
          <div className="bar" key={m.source}>
            <p>
              {m.merchant} → {m.label ?? "Unknown payee"} · {m.account}
            </p>
            <button
              disabled={forget.isPending}
              onClick={() => {
                if (
                  confirm(
                    "Forget this Tally mapping for future comparisons? Actual rules stay unchanged.",
                  )
                )
                  forget.mutate(m);
              }}
            >
              Forget
            </button>
          </div>
        ))}
        {forget.error?.message}
      </details>
      <input
        type="search"
        aria-label="Find a merchant"
        placeholder="Find a merchant"
        value={q}
        onChange={(e) => set(e.target.value)}
      />
      {!rows.length && "No completed transactions found."}
      {rows.map((g, i) => (
        <section className="panel" key={i}>
          <a href={"/transactions?merchant=" + g.sample}>{g.name} ↗</a>
          <p>
            {g.account} · {g.last}
          </p>
          <p>
            {g.count} processed · {Math.round((100 * g.auto) / g.count)}%
            automatic
          </p>
          {Object.entries(g.categories)
            .sort((a, b) => b[1] - a[1])
            .map(([name, n]) => (
              <small className="block" key={name}>
                {name} · {n}
              </small>
            ))}
          {g.rules.length > 0 && (
            <p>Actual payee rules · {g.rules.join(", ")}</p>
          )}
        </section>
      ))}
    </div>
  );
}
type Entry = { id: string; name: string; date: string; amount: number };
type Purchase = Entry & {
  expected: number;
  received: number;
  credits: Entry[];
  options: Entry[];
};
type Change = {
  action: string;
  purchase: string;
  amount?: number;
  credit?: string;
};
export function Refunds() {
  const [account, set] = useFilter("account", ""),
    [q, search] = useFilter("q", ""),
    [all, show] = useFilter("all", false);
  const accounts = useData<{ accounts: { id: string; name: string }[] }>(
    "refunds",
  );
  const { data, error, refetch, isFetching } = useData<{
    purchases: Purchase[];
    version: string;
    stale: { purchase: string; credit: string }[];
  }>("refunds?account=" + encodeURIComponent(account), !!account);
  const save = useMutation({
    mutationFn: (change: Change) =>
      api("refunds", { ...change, account, version: data?.version }),
    onSuccess: async () => {
      await refetch();
    },
  });
  const busy = save.isPending || isFetching;
  const rows = data?.purchases
    .filter(
      (p) =>
        (all || q || p.expected || p.received || p.options.length) &&
        p.name.toLowerCase().includes(q.toLowerCase()),
    )
    .sort((a, b) => b.date.localeCompare(a.date));
  return (
    <div className="stack insight">
      <p>
        Track cleared purchases from the last year. Confirm suggested credits
        with the same payee and account. Tracking stays in Tally and never edits
        Actual.
      </p>
      <select
        aria-label="Refund account"
        value={account}
        disabled={save.isPending}
        onChange={(e) => {
          set(e.target.value);
          save.reset();
          search("");
          show(false);
        }}
      >
        <option value="">Select an account</option>
        {accounts.data?.accounts.map((a) => (
          <option key={a.id} value={a.id}>
            {a.name}
          </option>
        ))}
      </select>
      {accounts.error?.message || error?.message || save.error?.message}
      {account && (
        <>
          <input
            aria-label="Search purchases"
            type="search"
            placeholder="Find a purchase to track"
            value={q}
            onChange={(e) => search(e.target.value)}
          />
          <label>
            <input
              type="checkbox"
              checked={all}
              onChange={(e) => show(e.target.checked)}
            />{" "}
            Show all purchases
          </label>
          {isFetching
            ? "Checking Actual…"
            : rows?.length === 0 &&
              "No matching purchases. Search by merchant to track a refund."}
          {data?.stale.map((x, i) => (
            <div className="panel" key={i}>
              Tracking record {x.purchase.slice(-6)} is outside the date range
              or changed.{" "}
              <button
                disabled={busy}
                onClick={() => {
                  if (confirm("Remove this tracking record?"))
                    save.mutate({
                      ...x,
                      action: x.credit ? "unlink" : "cancel",
                    });
                }}
              >
                Remove
              </button>
            </div>
          ))}
          {rows?.map((p) => (
            <section key={p.id} className="panel stack">
              <div>
                <b>
                  {p.name} · {money(-p.amount)}
                </b>
                <p>{p.date}</p>
              </div>
              {p.expected || p.received ? (
                <p>
                  Received {money(p.received)}
                  {p.expected
                    ? " · " +
                      money(Math.max(0, p.expected - p.received)) +
                      " outstanding"
                    : p.received === -p.amount
                      ? " · Full refund"
                      : " · Partial refund"}
                </p>
              ) : null}
              {p.credits.map((c) => (
                <button
                  key={c.id}
                  disabled={busy}
                  onClick={() =>
                    save.mutate({
                      action: "unlink",
                      purchase: p.id,
                      credit: c.id,
                    })
                  }
                >
                  Unlink {money(c.amount)} · {c.date}
                </button>
              ))}
              {p.options.map((c) => (
                <button
                  key={c.id}
                  disabled={busy}
                  onClick={() => {
                    if (
                      confirm(
                        "Link this credit to the " +
                          p.date +
                          " purchase at " +
                          p.name +
                          "?",
                      )
                    )
                      save.mutate({
                        action: "link",
                        purchase: p.id,
                        credit: c.id,
                      });
                  }}
                >
                  Match credit · {money(c.amount)} · {c.date}
                </button>
              ))}
              {p.expected ? (
                <button
                  disabled={busy}
                  onClick={() =>
                    save.mutate({ action: "cancel", purchase: p.id })
                  }
                >
                  Stop tracking expected refund
                </button>
              ) : (
                p.received < -p.amount && (
                  <details>
                    <summary>Expect a refund</summary>
                    <form
                      className="stack"
                      onSubmit={(e) => {
                        e.preventDefault();
                        save.mutate({
                          action: "expect",
                          purchase: p.id,
                          amount: Math.round(
                            Number(
                              new FormData(e.currentTarget).get("amount"),
                            ) * 100,
                          ),
                        });
                      }}
                    >
                      <label>
                        Total expected including received credits ($)
                        <input
                          className="w-full"
                          name="amount"
                          type="number"
                          inputMode="decimal"
                          min={(p.received + 1) / 100}
                          max={-p.amount / 100}
                          step=".01"
                          required
                          defaultValue={(-p.amount / 100).toFixed(2)}
                        />
                      </label>
                      <button disabled={busy}>Track refund</button>
                    </form>
                  </details>
                )
              )}
            </section>
          ))}
        </>
      )}
    </div>
  );
}
