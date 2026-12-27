import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { api } from "./api";
import { money, useData } from "./queries";

type Guide = {
  sender: string | null;
  subject: string | null;
  direction: string | null;
  sample: string | null;
  fields: string;
  method: string;
  route: string;
  variants: number;
  position: number;
  required: number;
  verified: number;
  rows: number;
  rowGoal: number | null;
  last: { stamp: number; reasons: string[] } | null;
  recent: {
    id: string;
    mid: string | null;
    merchant: string;
    day: string | null;
    amount: number | null;
    method: string;
  }[];
};
type Layout = {
  position: number;
  selected: boolean;
  labels: string[];
  structure: Record<string, number>;
  available: boolean;
};
function GuideBody({ id }: { id: string }) {
  const path = "automation/templates/" + encodeURIComponent(id);
  const { data: g, error } = useData<Guide>(path);
  const compare = useMutation({
    mutationFn: () => api<Layout[]>(path + "/compare", {}),
  });
  if (!g) return <p>{error?.message ?? "Loading guide…"}</p>;
  return (
    <div className="stack guide">
      <div>
        <b>How Tally recognizes the email</b>
        <dl>
          <div>
            <dt>From</dt>
            <dd>{g.sender ?? "Sender unavailable"}</dd>
          </div>
          <div>
            <dt>Subject starts with</dt>
            <dd>
              {g.subject ? "“" + g.subject + "”" : "No standard subject prefix"}
            </dd>
          </div>
          <div>
            <dt>Field mapping</dt>
            <dd>{g.method}</dd>
          </div>
          {g.direction && (
            <div>
              <dt>Direction</dt>
              <dd>{g.direction}</dd>
            </div>
          )}
        </dl>
      </div>
      <p>{g.fields}</p>
      {g.sample && (
        <div className="example">
          <b>Example email · fictional</b>
          <p>{g.sample}</p>
        </div>
      )}
      <div>
        <b>
          Why this layout is tracked
          {g.variants > 1 ? " · " + g.position + " of " + g.variants : ""}
        </b>
        <p>
          Tally groups emails by bank, subject pattern, field labels in order
          and HTML table structure. A change to any of these can create a
          separate template with its own validation history.
        </p>
      </div>
      {g.variants > 1 && (
        <div className="stack">
          <button disabled={compare.isPending} onClick={() => compare.mutate()}>
            {compare.isPending ? "Checking Gmail…" : "Compare layouts"}
          </button>
          <small>
            Reads one recent email per layout from Gmail
            {g.variants > 8 ? " (first eight plus this layout)" : ""}. Only
            recognized labels and table counts are shown.
          </small>
          {compare.error?.message}
          {compare.data?.map((x) => (
            <div className="example" key={x.position}>
              <b>
                Layout {x.position}
                {x.selected ? " · this template" : ""}
              </b>
              {x.available ? (
                <>
                  <p>{x.labels.join(" → ") || "No standard labels"}</p>
                  <small>
                    Tables {x.structure.table || 0} · Rows {x.structure.tr || 0}{" "}
                    · Header cells {x.structure.th || 0} · Cells{" "}
                    {x.structure.td || 0}
                  </small>
                </>
              ) : (
                <p>No matching example available in Gmail.</p>
              )}
            </div>
          ))}
          {compare.data && (
            <small>
              Counts can match even if the order of table elements differs.
            </small>
          )}
        </div>
      )}
      <div>
        <b>How it processes transactions</b>
        <p>{g.route}</p>
      </div>
      <div>
        <b>Validation progress</b>
        <p>
          {g.verified} verified against a target of {g.required} for each
          financial field
          {g.rowGoal
            ? " · " +
              g.rows +
              " verified transaction rows (target " +
              g.rowGoal +
              ")"
            : ""}
          .
        </p>
        <progress
          aria-label="Validation progress"
          value={Math.min(
            1,
            g.verified / g.required,
            g.rowGoal ? g.rows / g.rowGoal : 1,
          )}
          max={1}
        />
        <p>
          A discrepancy resets the affected field’s progress. A financial
          mismatch can suspend direct extraction. A merchant mismatch alone does
          not.
        </p>
      </div>
      {g.last && (
        <div>
          <b>
            Last recorded difference ·{" "}
            {new Date(g.last.stamp * 1000).toLocaleDateString()}
          </b>
          {g.last.reasons.map((reason) => (
            <p key={reason}>{reason}</p>
          ))}
        </div>
      )}
      {!!g.recent.length && (
        <div>
          <b>Recent transactions</b>
          {g.recent.map((x) => (
            <div className="candidate" key={x.id}>
              <a href={"/transactions?transaction=" + x.id}>
                {x.merchant || "Transaction"}
                {x.amount !== null ? " · " + money(x.amount) : ""} →
              </a>
              <p>
                {x.day} ·{" "}
                {x.method === "direct" ? "Direct extraction" : "AI extraction"}
              </p>
              {x.mid && (
                <a
                  target="_blank"
                  rel="noreferrer"
                  href={"https://mail.google.com/mail/u/0/#all/" + x.mid}
                >
                  View original email ↗
                </a>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
export function TemplateGuide({ id }: { id: string }) {
  const [open, set] = useState(false);
  return (
    <details onToggle={(e) => set(e.currentTarget.open)}>
      <summary>How this template works</summary>
      {open && <GuideBody id={id} />}
    </details>
  );
}
