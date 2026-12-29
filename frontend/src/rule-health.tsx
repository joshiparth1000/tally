import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "./api";

export type RuleHealth = {
  title: string;
  result: string;
  stage: string;
  id: string | null;
  status: "Healthy" | "Monitor" | "Needs review" | "Broken";
  kept: boolean;
  reasons: string[];
  days: number;
  count: number | null;
  last: string | null;
  compared: number;
  agreed: number;
  edits: number;
  outcomes: { name: string; count: number }[];
  remove?: string;
  keep?: string;
  explain?: string;
};
type Response = {
  advice?: {
    explanation: string;
    reason: string;
    action: string;
    confidence: string;
  } | null;
};
export function HealthList({
  rules,
  path,
  expires,
}: {
  rules: RuleHealth[];
  path: string;
  expires: number;
}) {
  const client = useQueryClient();
  const [review, setReview] = useState<string>();
  const [message, setMessage] = useState("");
  const act = useMutation({
    mutationFn: ({
      confirm,
      token,
    }: {
      confirm: "keep" | "remove-in-actual" | "explain";
      token: string;
    }) => api<Response>(path, { confirm, token, expires }),
    onSuccess: async (_, vars) => {
      if (vars.confirm === "explain") return;
      setReview(undefined);
      setMessage(
        vars.confirm === "keep"
          ? "Kept. This finding is muted for 90 days."
          : "Rule removed in Actual. Existing transactions are unchanged.",
      );
      await Promise.all(
        ["automation", path].map((p) =>
          client.invalidateQueries({ queryKey: ["insights", p] }),
        ),
      );
    },
    onError: () => setReview(undefined),
  });
  const n = rules.filter(
    (r) => !r.kept && ["Needs review", "Broken"].includes(r.status),
  ).length;
  return (
    <details className="rule-list">
      <summary>Rule health · {n} need attention</summary>
      <p>
        {rules.length} active rules. Estimates use current rules against
        ordinary transactions in open budget accounts. They can’t prove which
        rule ran or who changed a category.
      </p>
      {message && <p role="status">{message}</p>}
      {act.error && <p role="alert">{act.error.message}</p>}
      {rules.map((r, i) => (
        <details key={r.id ?? i} className="candidate">
          <summary>
            <span className="rule-level" data-level={r.status}>
              {r.status}
              {r.kept ? " · Kept" : ""}
            </span>
            {r.result || "Check actions in Actual"}
            <small>{r.title}</small>
          </summary>
          <div className="stack">
            <small>
              {r.stage} stage ·{" "}
              {r.days === 0
                ? "First seen today"
                : "Tracked for " + r.days + " days"}
              {r.id && " · Rule " + r.id.slice(0, 8)}
            </small>
            {r.count !== null && (
              <p>
                {r.count} estimated matches{r.last && " · Latest " + r.last}
                {r.compared > 0 &&
                  " · " + r.agreed + " of " + r.compared + " agree with target"}
                {r.edits > 0 && " · " + r.edits + " linked category changes"}
              </p>
            )}
            {!!r.outcomes.length && (
              <dl className="cat-history">
                {r.outcomes.map((o, j) => (
                  <div key={j}>
                    <dt>{o.name}</dt>
                    <dd>{o.count}</dd>
                  </div>
                ))}
              </dl>
            )}
            {r.reasons.map((s, j) => (
              <p key={j}>{s}</p>
            ))}
            {r.explain &&
              (act.variables?.token === r.explain && act.isSuccess ? (
                <p>
                  {act.data.advice ? (
                    <>
                      <b>
                        AI suggestion · {act.data.advice.action} (
                        {act.data.advice.confidence} confidence)
                      </b>{" "}
                      {act.data.advice.explanation} {act.data.advice.reason}
                    </>
                  ) : (
                    <>
                      AI unavailable. Use the evidence above.
                      <button
                        type="button"
                        className="btn"
                        onClick={() =>
                          act.mutate({ confirm: "explain", token: r.explain! })
                        }
                      >
                        Retry AI analysis
                      </button>
                    </>
                  )}
                </p>
              ) : (
                <button
                  className="btn"
                  disabled={act.isPending}
                  onClick={() =>
                    act.mutate({ confirm: "explain", token: r.explain! })
                  }
                >
                  Explain with AI · counts only
                </button>
              ))}
            {r.remove && review === r.remove ? (
              <div className="stack confirm-rule">
                <h3>Remove this rule from Actual Budget?</h3>
                <p>
                  {r.title} → {r.result}
                </p>
                <p>
                  This permanently deletes rule {r.id} even in dry run. Future
                  imports including n8n may change. Existing transactions stay
                  unchanged.
                </p>
                <button
                  className="btn danger-rule"
                  disabled={act.isPending}
                  onClick={() =>
                    act.mutate({
                      confirm: "remove-in-actual",
                      token: r.remove!,
                    })
                  }
                >
                  Remove rule in Actual
                </button>
                <button
                  className="btn"
                  disabled={act.isPending}
                  onClick={() => setReview(undefined)}
                >
                  Cancel
                </button>
              </div>
            ) : (
              <>
                {r.remove && (
                  <button
                    className="btn"
                    disabled={act.isPending}
                    onClick={() => {
                      act.reset();
                      setMessage("");
                      setReview(r.remove);
                    }}
                  >
                    Review removal
                  </button>
                )}
                {r.keep && (
                  <button
                    className="btn"
                    disabled={act.isPending}
                    onClick={() =>
                      act.mutate({ confirm: "keep", token: r.keep! })
                    }
                  >
                    Keep rule · mute finding for 90 days
                  </button>
                )}
              </>
            )}
          </div>
        </details>
      ))}
      <p>For other edits, open Actual → Settings → Rules.</p>
    </details>
  );
}
