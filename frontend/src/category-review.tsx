import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "./api";
import { useData, money } from "./queries";

type Candidate = {
  name: string;
  account: string;
  direction: string;
  previous: string | null;
  reason: string;
  category: string | null;
  count: number;
  examples: { amount: number; day: string; category: string }[];
  token?: string;
};
type Report = {
  last: { stamp: number; updates: number; issues: number } | null;
  enabled: boolean | null;
  expires: number;
  items: Candidate[];
  issues: string[];
  aliases: string[][];
  total: number;
  covered: number;
  missing: number;
  compared: number;
  agreement: number;
  changes: {
    day: string;
    name: string;
    kind: string;
    prior: string;
    current: string;
  }[];
};
const path = "automation/categories";
function Evidence({
  item,
  confirm,
}: {
  item: Candidate;
  confirm?: () => void;
}) {
  return (
    <details className="candidate">
      <summary>
        {item.previous && "Update · "}
        {item.name} · {item.category ?? "Review categories"}{" "}
        <small>
          {item.account} · {item.direction} · {item.count} of{" "}
          {item.examples.length}{" "}
          {item.previous
            ? "match the proposed category"
            : item.token
              ? "consistent"
              : "· " + item.reason}
        </small>
      </summary>
      <div className="stack">
        {item.token && (
          <p>
            For future {item.direction.toLowerCase()}s to or from{" "}
            <b>{item.name}</b> on <b>{item.account}</b>, set the category to{" "}
            <b>{item.category}</b>.
          </p>
        )}
        <dl className="cat-history">
          {item.examples.map((x, i) => (
            <div key={i}>
              <dt>
                {x.day} · {money(x.amount)}
              </dt>
              <dd>{x.category}</dd>
            </div>
          ))}
        </dl>
        {item.token && (
          <button type="button" className="btn" onClick={confirm}>
            Review rule
          </button>
        )}
      </div>
    </details>
  );
}
export function CategoryReview() {
  const { data: r, error, refetch, isFetching } = useData<Report>(path);
  const [review, setReview] = useState<string>();
  const [message, setMessage] = useState("");
  const client = useQueryClient();
  const save = useMutation({
    mutationFn: ({ token, expires }: { token: string; expires: number }) =>
      api(path, {
        confirm: r?.items.find((i) => i.token === token)?.previous
          ? "update-in-actual"
          : "create-in-actual",
        token,
        expires,
      }),
    onSuccess: async () => {
      setReview(undefined);
      setMessage("Rule saved in Actual. Existing transactions are unchanged.");
      await Promise.all(
        ["automation", path].map((p) =>
          client.invalidateQueries({ queryKey: ["insights", p] }),
        ),
      );
    },
    onError: () => setReview(undefined),
  });
  const selected = r?.items.find((x) => x.token && x.token === review);
  const suggested = r?.items.filter((x) => x.token) ?? [];
  const other = r?.items.filter((x) => !x.token) ?? [];
  return (
    <section className="panel stack category-review">
      <h2>Category learning</h2>
      {error ? (
        <p role="alert">Could not load current evidence. {error.message}</p>
      ) : !r ? (
        <p>Checking Actual’s rules and recent transactions…</p>
      ) : (
        <>
          <p>
            Past 365 days · {r.total} transactions · {r.covered} match a
            supported category rule · {r.missing} uncategorized
          </p>
          {r.enabled !== true && (
            <p>
              {r.enabled === false
                ? "Category learning is off in Actual."
                : "Learning settings unavailable. Suggestions paused."}
            </p>
          )}
          <small>
            Checked when opened and daily at 4:15 am Arizona time.
            {r.last &&
              " Last scheduled check " +
                new Date(r.last.stamp * 1000).toLocaleString() +
                " · " +
                r.last.updates +
                " suggested updates · " +
                r.last.issues +
                " health findings"}
          </small>
          {message && <p role="status">{message}</p>}
          {save.error && <p role="alert">{save.error.message}</p>}
          {selected ? (
            <div className="stack confirm-rule">
              <h3>
                {selected.previous
                  ? "Change the existing rule in Actual Budget?"
                  : "Save a real rule in Actual Budget?"}
              </h3>
              <dl>
                <div>
                  <dt>Payee</dt>
                  <dd>{selected.name}</dd>
                </div>
                <div>
                  <dt>Account</dt>
                  <dd>{selected.account}</dd>
                </div>
                <div>
                  <dt>Direction</dt>
                  <dd>{selected.direction}</dd>
                </div>
                <div>
                  <dt>Set category</dt>
                  <dd>
                    {selected.previous && selected.previous + " → "}
                    {selected.category}
                  </dd>
                </div>
              </dl>
              <p>
                This writes to Actual even in dry run. It can affect future
                imports from n8n. Existing transactions stay unchanged.
              </p>
              <button
                className="btn"
                disabled={isFetching || save.isPending}
                onClick={() =>
                  save.mutate({ token: review!, expires: r.expires })
                }
              >
                {save.isPending
                  ? "Saving…"
                  : selected.previous
                    ? "Update rule in Actual"
                    : "Create rule in Actual"}
              </button>
              <button
                className="btn"
                disabled={save.isPending}
                onClick={() => setReview(undefined)}
              >
                Cancel
              </button>
            </div>
          ) : (
            <>
              <details>
                <summary>Suggested rules · {suggested.length}</summary>
                <p>
                  New rules need five consistent entries across three dates.
                  Updates need five recent entries in agreement and verified
                  changes on at least three dates.
                </p>
                {suggested.map((item, i) => (
                  <Evidence
                    key={item.token ?? i}
                    item={item}
                    confirm={() => {
                      setReview(item.token);
                      save.reset();
                      setMessage("");
                    }}
                  />
                ))}
              </details>
              <details>
                <summary>Rule health · {r.issues.length}</summary>
                {r.issues.map((s, i) => (
                  <p className="candidate" key={i}>
                    {s}
                  </p>
                ))}
                <p>
                  Check exceptions in Actual → Settings → Rules. Differences may
                  reflect intentional edits.
                </p>
              </details>
              <details>
                <summary>Mixed or limited history · {other.length}</summary>
                {other.map((item, i) => (
                  <Evidence key={i} item={item} />
                ))}
              </details>
              <details>
                <summary>Possible payee aliases · {r.aliases.length}</summary>
                <p>
                  Review in Actual → Settings → Payees. Similar names may be
                  different locations.
                </p>
                {r.aliases.map(([a, b], i) => (
                  <p className="candidate" key={i}>
                    {a} · {b}
                  </p>
                ))}
              </details>
              <details>
                <summary>Category changes · {r.changes.length}</summary>
                <p>
                  Compared with the first verified posting. These changes don’t
                  identify who made the edit.
                </p>
                <p>
                  {r.compared
                    ? "AI suggestions agree with " +
                      r.agreement +
                      " of " +
                      r.compared +
                      " linked, categorized postings."
                    : "No comparable AI suggestions yet."}
                </p>
                {r.changes.map((c, i) => (
                  <p key={i} className="candidate">
                    <b>
                      {c.name} · {c.kind}
                    </b>
                    <br />
                    {c.day} · {c.prior} → {c.current}
                  </p>
                ))}
              </details>
            </>
          )}
        </>
      )}
      {!selected && (
        <button
          className="btn"
          disabled={isFetching || save.isPending}
          onClick={() => {
            save.reset();
            setReview(undefined);
            void refetch();
          }}
        >
          {isFetching ? "Checking…" : "Refresh evidence"}
        </button>
      )}
    </section>
  );
}
