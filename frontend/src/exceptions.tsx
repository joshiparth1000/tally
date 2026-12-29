import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api, type Overview } from "./api";
import { useData } from "./queries";

type Issue = {
  key: string;
  version: string;
  label: string;
  type: string;
  stamp: number;
  advisory: boolean;
};
type Cases = {
  items: Issue[];
  recurring?: { label: string; stamp: number }[];
  history: { action: string; label: string; stamp: number }[];
  muted: { bank: string; fingerprint: string }[];
};
type Analysis = {
  fallback: string;
  subject?: string;
  email?: string;
  received?: string;
  why: string;
  impact: string;
  wait: string;
  options: Record<string, string>;
  advice?: {
    explanation: string;
    reason: string;
    action: string;
    confidence: string;
  };
};
const title: Record<string, string> = {
  process: "Process notification",
  retry: "Retry extraction",
  ignore: "Ignore once",
  later: "Review tomorrow",
  monitor: "Keep learning automatically",
  check: "Recheck saved evidence",
  reset: "Restart validation",
  mute: "Hide alerts of this format",
  restore: "Restore alerts",
};
const date = (stamp: number) =>
  stamp ? new Date(stamp * 1000).toLocaleString() : "";
export function exceptionCount(d: Overview) {
  return d.exceptions.reduce((total, x) => total + (x.advisory ? 0 : x.n), 0);
}
function useRefresh() {
  const client = useQueryClient();
  return () =>
    Promise.all(
      [
        ["insights", "exceptions"],
        ["overview"],
        ["insights", "health"],
        ["insights", "automation"],
      ].map((queryKey) => client.invalidateQueries({ queryKey })),
    );
}
function CaseCard({
  item,
  report,
}: {
  item: Issue;
  report: (s: string) => void;
}) {
  const [choice, set] = useState("");
  const refresh = useRefresh();
  const handle = { key: item.key, version: item.version };
  const analyze = useMutation({
    mutationFn: () => api<Analysis>("exceptions/analyze", handle),
    onSuccess: (d) => {
      const a = d.advice;
      set(
        a && a.confidence !== "low" && ["later", "monitor"].includes(a.action)
          ? a.action
          : "",
      );
    },
  });
  const d = analyze.data;
  const submit = useMutation({
    mutationFn: () =>
      api<{ message: string }>("exceptions/resolve", {
        ...handle,
        action: choice,
        mid: d?.email || "",
      }),
    onSuccess: async (result) => {
      report(result.message);
      await refresh();
    },
  });
  return (
    <article className="panel stack incident">
      <div>
        <small>
          {item.advisory ? "Advisory" : "Action required"} · {date(item.stamp)}
        </small>
        <h3>{item.label}</h3>
      </div>
      {!d ? (
        <>
          <p>
            {item.type === "template"
              ? "Validation found differences. Model processing continues."
              : item.type === "alert"
                ? "A bank email was seen outside regular processing. Check whether it represents a transaction."
                : "A bank email could not be processed after repeated attempts."}
          </p>
          <button disabled={analyze.isPending} onClick={() => analyze.mutate()}>
            {analyze.isPending ? "Checking evidence…" : "Analyze & review"}
          </button>
        </>
      ) : (
        <>
          {d.subject && <b>{d.subject}</b>}
          {d.email && (
            <a
              href={
                "https://mail.google.com/mail/u/0/#all/" +
                encodeURIComponent(d.email)
              }
              target="_blank"
              rel="noreferrer"
            >
              View original email ↗{" "}
              {d.received && new Date(d.received).toLocaleDateString()}
            </a>
          )}
          <div>
            <b>What happened and why</b>
            <p>{d.why}</p>
          </div>
          <div>
            <b>Impact</b>
            <p>{d.impact}</p>
          </div>
          <div>
            <b>If you do nothing</b>
            <p>{d.wait}</p>
          </div>
          {d.advice ? (
            <div className="recommendation">
              <b>AI suggestion · {d.advice.confidence} confidence</b>
              <p>{d.advice.explanation}</p>
              <strong>{title[d.advice.action]}</strong>
              <p>{d.advice.reason}</p>
            </div>
          ) : (
            <div role="status">
              AI advice is unavailable. The cautious choice is “
              {title[d.fallback]}” while you verify the evidence.
              <button
                type="button"
                disabled={submit.isPending}
                onClick={() => analyze.mutate()}
              >
                Retry AI analysis
              </button>
            </div>
          )}
          <fieldset className="stack">
            <legend>Choose an action</legend>
            {Object.entries(d.options).map(([k, text]) => (
              <label key={k}>
                <input
                  type="radio"
                  name={item.key}
                  value={k}
                  checked={choice === k}
                  onChange={() => set(k)}
                />
                <span>
                  <b>
                    {title[k]}
                    {d.advice?.action === k ? " · Suggested" : ""}
                  </b>
                  <small className="block">{text}</small>
                </span>
              </label>
            ))}
          </fieldset>
          <button
            className="solid"
            disabled={!choice || submit.isPending}
            onClick={() => {
              if (
                !["reset", "mute", "process", "retry"].includes(choice) ||
                confirm(d.options[choice] + " Continue?")
              )
                submit.mutate();
            }}
          >
            {submit.isPending
              ? "Saving…"
              : choice
                ? title[choice]
                : "Select an action"}
          </button>
        </>
      )}
      {(analyze.error || submit.error) && (
        <div role="alert">
          {analyze.error?.message || submit.error?.message}{" "}
          <button onClick={() => void refresh()}>Refresh list</button>
        </div>
      )}
    </article>
  );
}
export function Exceptions({ health = false }: { health?: boolean }) {
  const { data, error } = useData<Cases>("exceptions");
  const [message, report] = useState("");
  const cards = (advisory: boolean) =>
    data?.items
      .filter((i) => i.advisory === advisory)
      .map((i) => (
        <CaseCard key={i.key + i.version} item={i} report={report} />
      ));
  const tasks = cards(false),
    notes = cards(true);
  if (!data) return <p>{error?.message ?? "Checking exceptions…"}</p>;
  return (
    <div className="stack insight mt-6">
      {message && (
        <p role="status" className="success">
          {message}
        </p>
      )}
      {!health && !!tasks?.length && (
        <>
          <h2>Processing exceptions · {tasks.length}</h2>
          {tasks}
        </>
      )}
      {!!notes?.length && (
        <details open={health}>
          <summary>Advisories · {notes.length}</summary>
          <div className="stack">{notes}</div>
        </details>
      )}
    </div>
  );
}
export function ExceptionHistory() {
  const { data, error } = useData<Cases>("exceptions");
  const refresh = useRefresh();
  const restore = useMutation({
    mutationFn: (x: { bank: string; fingerprint: string }) =>
      api("exceptions/restore", { key: x.fingerprint, version: x.bank }),
    onSuccess: async () => {
      await refresh();
    },
  });
  if (!data) return <p>{error?.message ?? "Loading…"}</p>;
  return (
    <section className="panel stack">
      {!!data.recurring?.length && (
        <details>
          <summary>
            Recurring transaction alerts · {data.recurring.length}
          </summary>
          {data.recurring.map((x, i) => (
            <p key={i} className="candidate">
              {x.label}
              <br />
              <small>{date(x.stamp)}</small>
            </p>
          ))}
        </details>
      )}
      <h2>Exception history</h2>
      {data.muted.map((x) => (
        <div key={x.fingerprint}>
          {x.bank} · {x.fingerprint.slice(-6)}{" "}
          <button
            disabled={restore.isPending}
            onClick={() => restore.mutate(x)}
          >
            Restore alerts
          </button>
        </div>
      ))}
      {restore.error?.message}
      {!data.history.length && <p>No decisions recorded.</p>}
      {data.history.map((x, i) => (
        <div key={i}>
          <b>{x.label}</b>
          <p>
            {title[x.action]} · {date(x.stamp)}
          </p>
        </div>
      ))}
    </section>
  );
}
