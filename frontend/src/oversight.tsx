import { useFilter } from "./return-state";
import { CategoryReview } from "./category-review";
import { TemplateGuide } from "./template-guide";
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "./api";
import { money, useData } from "./queries";

type Source = {
  merchant: string;
  day: string;
  amount: number;
  category: string | null;
};
type Match = {
  id: string;
  name: string;
  day: string;
  amount: number;
  days: number;
  same: boolean;
  exact: boolean;
  protected: boolean;
};
type ComparisonData = {
  source: Source;
  candidates: Match[];
  status: string;
  version: string;
  changes: Partial<Source>;
  action: string | null;
  target: string | null;
  stale: boolean;
  editable: boolean;
  outcome: string;
  categories: Record<string, string>;
};
const labels: Record<string, string> = {
  duplicate: "Confirm duplicate",
  keep: "Keep both",
  update: "Update existing amount",
  exclude: "Undo simulated import",
  include: "Simulate missing import",
  undo: "Discard projection",
  correct: "Save correction",
};
function describe(t: Source, categories: Record<string, string>) {
  return [
    t.merchant,
    t.day,
    t.amount == null ? "Missing amount" : money(t.amount),
    t.category && categories[t.category],
  ]
    .filter(Boolean)
    .join(" · ");
}
function Comparison({ id }: { id: string }) {
  const path = "comparison/" + id;
  const { data: r, error, refetch } = useData<ComparisonData>(path);
  const client = useQueryClient();
  const save = useMutation({
    mutationFn: (data: object) => api(path, { ...data, version: r?.version }),
    onSuccess: async () => {
      await Promise.all([
        refetch(),
        client.invalidateQueries({ queryKey: ["insights", "coverage"] }),
        client.invalidateQueries({ queryKey: ["events", id] }),
        client.invalidateQueries({ queryKey: ["insights", "automation"] }),
      ]);
    },
  });
  if (!r) return <p>{error?.message ?? "Checking Actual…"}</p>;
  const t = r.source;
  function action(name: string, target?: string) {
    return (
      <button
        disabled={save.isPending}
        onClick={() => {
          if (
            confirm(
              labels[name] + " in Tally’s dry run? Actual will stay unchanged.",
            )
          )
            save.mutate({ action: name, target });
        }}
      >
        {labels[name]}
      </button>
    );
  }
  return (
    <div className="stack insight">
      <div>
        <b>{r.status}</b>
        <p>{describe(t, r.categories)}</p>
      </div>
      {r.editable && (
        <small>
          Dry run only. These choices change Tally’s projection. Actual and
          original processing records stay unchanged.
        </small>
      )}
      {r.candidates.map((c) => (
        <div key={c.id} className="stack candidate">
          <b>
            {c.name} · {money(c.amount)}
          </b>
          <p>
            {c.day} · {c.exact ? "Same source" : "Similar merchant"} ·{" "}
            {c.days === 0
              ? "same day"
              : Math.abs(c.days) +
                " days " +
                (c.days < 0 ? "earlier" : "later")}{" "}
            ·{" "}
            {c.same
              ? "same amount"
              : "difference " + money(t.amount - c.amount)}
          </p>
          {c.protected && <small>Protected in Actual</small>}
          {r.target === c.id && <b>Selected match</b>}
          {r.editable && !r.action && (
            <>
              {!c.same &&
                !c.protected &&
                t.amount * c.amount > 0 &&
                action("update", c.id)}
              {action("duplicate", c.id)}
            </>
          )}
        </div>
      ))}
      {r.status === "Pending" && <a href="/inbox">Review in Inbox</a>}
      {r.action ? (
        <>
          <strong>Dry run · {labels[r.action]}</strong>
          {r.stale ? (
            <p role="alert">
              Actual changed. Discard this projection and review the current
              entries.
            </p>
          ) : r.action === "correct" ? (
            <p>
              After correction ·{" "}
              {describe({ ...t, ...r.changes }, r.categories)}
            </p>
          ) : r.action === "update" ? (
            <p>New amount · {money(t.amount)}</p>
          ) : null}
          {r.editable && action("undo")}
        </>
      ) : (
        r.editable && (
          <>
            {r.status === "Missing" && action("include")}
            {r.candidates.length > 0 &&
              !r.candidates.some((c) => c.exact) &&
              action("keep")}
            {r.outcome === "simulated" && action("exclude")}
            <details>
              <summary>Correct transaction</summary>
              <form
                className="stack"
                onSubmit={(e) => {
                  e.preventDefault();
                  const f = new FormData(e.currentTarget);
                  save.mutate({
                    action: "correct",
                    day: f.get("day"),
                    merchant: f.get("merchant"),
                    category: f.get("category") || null,
                    amount: Math.round(Number(f.get("amount")) * 100),
                    learn: f.has("learn"),
                  });
                }}
              >
                <label>
                  Merchant
                  <input
                    className="w-full"
                    required
                    maxLength={180}
                    name="merchant"
                    defaultValue={t.merchant}
                  />
                </label>
                <label>
                  Transaction date
                  <input
                    type="date"
                    className="w-full"
                    required
                    name="day"
                    defaultValue={t.day}
                  />
                </label>
                <label>
                  Amount ($, negative for purchases)
                  <input
                    className="w-full"
                    type="number"
                    name="amount"
                    required
                    step=".01"
                    defaultValue={(t.amount / 100).toFixed(2)}
                  />
                </label>
                <label>
                  Category
                  <select
                    className="w-full"
                    name="category"
                    defaultValue={t.category ?? ""}
                  >
                    <option value="">Uncategorized</option>
                    {Object.entries(r.categories).map(([k, v]) => (
                      <option value={k} key={k}>
                        {v}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  <input name="learn" type="checkbox" /> Suggest this category
                  for future alerts from {t.merchant} on this account when no
                  Actual rule matches.
                </label>
                <button className="solid" disabled={save.isPending}>
                  Save dry-run correction
                </button>
              </form>
            </details>
          </>
        )
      )}
      {save.error && (
        <p role="alert">
          {save.error.message}{" "}
          <button onClick={() => void refetch()}>Refresh</button>
        </p>
      )}
    </div>
  );
}
export function Compare({
  id,
  label = "Check matches and corrections",
}: {
  id: string;
  label?: string;
}) {
  const [open, set] = useState(false);
  return (
    <details onToggle={(e) => set(e.currentTarget.open)}>
      <summary>{label}</summary>
      {open && <Comparison id={id} />}
    </details>
  );
}
type Group = {
  name: string;
  counts: Record<string, number>;
  items: {
    id: string;
    merchant: string;
    day: string;
    amount: number | null;
    status: string;
    projected: boolean;
  }[];
};
export function Coverage() {
  const { data, error, refetch, isFetching } = useData<Group[]>("coverage");
  const [all, show] = useFilter("all", false);
  return (
    <div className="stack insight">
      <p>
        Transactions extracted in the last 30 days. Exact source matches use a
        seven-day window either side of the alert date. A missing match in dry
        run may be expected.
      </p>
      <a href="/health">Scan Gmail for unprocessed alerts →</a>
      <div className="bar">
        <label>
          <input
            type="checkbox"
            checked={all}
            onChange={(e) => show(e.target.checked)}
          />{" "}
          Show matched and excluded
        </label>
        <button disabled={isFetching} onClick={() => void refetch()}>
          Refresh
        </button>
      </div>
      {error?.message ||
        (!data
          ? "Checking Actual…"
          : !data.length
            ? "No extracted transactions."
            : null)}
      {data?.map((g, i) => (
        <section key={i} className="panel stack">
          <h2>
            {g.name} · {g.items.length}
          </h2>
          <dl>
            {Object.entries(g.counts).map(([k, n]) => (
              <div key={k}>
                <dt>{k}</dt>
                <dd>{n}</dd>
              </div>
            ))}
          </dl>
          {g.items
            .filter(
              (t) =>
                all ||
                t.projected ||
                !["Matched", "Excluded"].includes(t.status),
            )
            .map((t) => (
              <Compare
                key={t.id}
                id={t.id}
                label={[
                  t.status,
                  t.merchant,
                  t.day,
                  t.amount != null && money(t.amount),
                ]
                  .filter(Boolean)
                  .join(" · ")}
              />
            ))}
        </section>
      ))}
    </div>
  );
}
type Rule = {
  kind: string;
  label: string;
  key: string;
  version: string;
  status: string;
  verified: number;
  observations: number;
  failures: number;
  paused: number;
  direct: boolean;
  category: string;
  account: string;
};
export function Automation() {
  const { data, error, refetch } = useData<{
    rows: Rule[];
    actual: number;
    accounts: Record<string, string>;
    categories: Record<string, string>;
  }>("automation");
  const client = useQueryClient();
  const save = useMutation({
    mutationFn: (body: object) => api("automation", body),
    onSuccess: async () => {
      await refetch();
      await client.invalidateQueries({ queryKey: ["insights", "coverage"] });
    },
  });
  if (!data) return <p>{error?.message ?? "Loading rules…"}</p>;
  return (
    <div className="stack insight">
      <section className="panel stack">
        <h2>Actual Budget · {data.actual} active rules</h2>
        <a href="https://budget.pajos.us" target="_blank" rel="noreferrer">
          Manage in Actual ↗
        </a>
        <a href="/merchants">Review remembered statement mappings →</a>
      </section>
      <CategoryReview />
      {save.error && <p role="alert">{save.error.message}</p>}
      {[
        ["exemption", "Remembered approvals"],
        ["suggestion", "Category suggestions"],
        ["template", "Bank templates"],
      ].map(([kind, title]) => {
        const rows = data.rows.filter((x) => x.kind === kind);
        return (
          <section key={kind} className="panel stack">
            <h2>
              {title} · {rows.length}
            </h2>
            {kind === "template" && (
              <p>
                Open a template to see which emails it recognizes and when it
                uses AI.
              </p>
            )}
            {rows.map((x) => {
              const action =
                kind === "template"
                  ? x.paused
                    ? "resume"
                    : "pause"
                  : "forget";
              return (
                <div className="candidate stack" key={x.key}>
                  <b>
                    {x.label || "Unknown merchant"} · {x.key.slice(-6)}
                  </b>
                  {kind === "template" && (
                    <>
                      <p>
                        {x.paused ? "Paused" : x.status} · {x.observations}{" "}
                        observations · {x.verified} verified · {x.failures}{" "}
                        failures
                      </p>
                      <small>
                        {x.direct && !x.paused && x.status === "active"
                          ? "Eligible for direct extraction"
                          : "AI extraction"}
                      </small>
                      <TemplateGuide id={x.key} />
                    </>
                  )}
                  {kind === "suggestion" && (
                    <p>
                      {data.accounts[x.account]} · {data.categories[x.category]}
                    </p>
                  )}
                  {(kind !== "template" || x.direct || !!x.paused) && (
                    <button
                      disabled={save.isPending}
                      onClick={() => {
                        if (
                          confirm("Confirm " + action + " for this Tally rule?")
                        )
                          save.mutate({
                            kind,
                            key: x.key,
                            version: x.version,
                            action,
                          });
                      }}
                    >
                      {action === "forget"
                        ? "Forget"
                        : action === "pause"
                          ? "Pause"
                          : "Resume"}
                    </button>
                  )}
                </div>
              );
            })}
          </section>
        );
      })}
    </div>
  );
}
