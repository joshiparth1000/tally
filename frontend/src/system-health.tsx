import { useFilter } from "./return-state";
import { useData } from "./queries";

type Counts = Record<string, number>;
export type Snapshot = {
  signals: Counts;
  now: number;
  poll: number;
  failed: { id: number; kind: string; stamp: number; mid: string }[];
  queue: { kind: string; n: number; age: number; attempts: number }[];
  dry: boolean;
  services: { name: string; last: number; failed: number }[];
  agreement: {
    stamp: number;
    agreed: number;
    compared: number;
    attention: number;
  } | null;
};
type Point = { start: number; end: number; recorded: boolean; values: Counts };
type HistoryData = {
  points: Point[];
  totals: Counts;
  timing: Record<string, { mean: number; p95: number; count: number }>;
  services: { name: string; ok: number; failed: number }[];
};
export const elapsed = (s: number) =>
  s >= 86400
    ? Math.floor(s / 86400) + "d " + Math.floor((s % 86400) / 3600) + "h"
    : s >= 3600
      ? Math.floor(s / 3600) + "h " + Math.floor((s % 3600) / 60) + "m"
      : s >= 60
        ? Math.floor(s / 60) + "m " + Math.floor(s % 60) + "s"
        : Math.max(0, s).toFixed(1) + "s";
const rate = (a: number, b: number) =>
  b ? Math.round((100 * (a || 0)) / b) + "%" : "—";
const usd = (n: number) => "$" + (n / 1e6).toFixed(4);
const date = (n: number, hourly = false) =>
  new Date(n * 1000).toLocaleString("en-US", {
    timeZone: "America/Phoenix",
    month: "short",
    day: "numeric",
    ...(hourly ? { hour: "numeric" } : {}),
  });
function Stats({ rows }: { rows: [string, string | number, string?][] }) {
  return (
    <dl>
      {rows.map(([label, value, href]) => (
        <div key={label}>
          <dt>{href ? <a href={href}>{label} ↗</a> : label}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}
export function Overview({ data: d }: { data: Snapshot }) {
  const s = d.signals;
  const alerts: [string, string][] = [];
  if (!s.scheduler_enabled) alerts.push(["Scheduler disabled", "#diagnostics"]);
  if (s.integrity_failed)
    alerts.push(["Database integrity check failed", "#diagnostics"]);
  if (!d.poll || d.now - d.poll > 900)
    alerts.push([
      d.poll ? "Gmail poll overdue" : "Waiting for a successful Gmail poll",
      "#diagnostics",
    ]);
  for (const service of d.services)
    if (service.failed)
      alerts.push([service.name + " request failed", "#diagnostics"]);
  if (d.failed.length)
    alerts.push([d.failed.length + " failed jobs", "#diagnostics"]);
  if (s.failed_items)
    alerts.push([s.failed_items + " failed transactions", "/inbox"]);
  if (s.queue_age_seconds > 900) alerts.push(["Queue delayed", "#diagnostics"]);
  if (s.approval_age_seconds > 600)
    alerts.push(["Approvals delayed", "/transactions?view=delayed"]);
  if (s.cleanup_age_seconds > 900)
    alerts.push([
      "Review email cleanup delayed",
      "/transactions?view=uncleaned",
    ]);
  if (s.retrying + s.proposal_retries)
    alerts.push(["Repeated attempts", "#diagnostics"]);
  return (
    <section className="panel stack">
      <h2>{alerts.length ? "Needs attention" : "No active warnings"}</h2>
      {alerts.map(([name, url]) => (
        <a key={name} className="health-alert" href={url}>
          {name} →
        </a>
      ))}
      <Stats
        rows={[
          ["Scheduler", s.scheduler_enabled ? "Enabled" : "Disabled"],
          [
            "Last Gmail poll",
            d.poll ? elapsed(d.now - d.poll) + " ago" : "Waiting",
          ],
          ["Queued jobs", s.queue_depth, "#diagnostics"],
          [
            "Oldest queued job",
            s.queue_depth ? elapsed(s.queue_age_seconds) : "—",
          ],
          [
            "Oldest unprocessed approval",
            s.approval_age_seconds ? elapsed(s.approval_age_seconds) : "—",
          ],
          [
            "Oldest pending cleanup",
            s.cleanup_age_seconds ? elapsed(s.cleanup_age_seconds) : "—",
          ],
          [
            "Oldest unanswered review",
            s.oldest_pending_notice_seconds
              ? elapsed(s.oldest_pending_notice_seconds)
              : "—",
            "/inbox",
          ],
          ["Jobs or proposals at 5+ attempts", s.retrying + s.proposal_retries],
        ]}
      />
      <div className="health-links">
        <a href="#processing">Processing</a>
        <a href="#intelligence">Intelligence</a>
        <a href="#diagnostics">Diagnostics</a>
      </div>
    </section>
  );
}
const metrics = {
  transactions: "Transactions",
  completed: "Completed",
  automatic: "Automatic",
  reviewed: "Decisions",
  failed: "Failed transactions",
  mail: "Received emails",
  handled: "Processed emails",
  automatic_seconds: "Average automatic time",
  approval_seconds: "Average approval delay",
  cleanup_seconds: "Average cleanup delay",
  retries: "Job retries",
  job_failures: "Failed job attempts",
  direct: "Direct extractions",
  agreement: "Extraction agreement",
  automatic_rate: "Automatic share of completions",
  completion_rate: "Completion rate",
  gmail_rate: "Gmail request success",
  actual_rate: "Actual request success",
  oauth_rate: "Authorization request success",
  model_rate: "AI request success",
  input_tokens: "AI input tokens",
  output_tokens: "AI output tokens",
  reported_micros: "Reported AI cost",
  model_ok: "Successful AI calls",
  receipt_calls: "Receipt calls",
  receipt_micros: "Receipt cost",
};
type Metric = keyof typeof metrics;
const filters: Partial<Record<Metric, string>> = {
  transactions: "all",
  automatic: "automatic",
  reviewed: "reviewed",
  completed: "processed",
  failed: "failed",
};
function Chart({ points, hourly }: { points: Point[]; hourly: boolean }) {
  const [metric, choose] = useFilter<Metric>("chart", "transactions");
  const [selected, select] = useFilter("bucket", 0);
  const values = points.map(({ values: v, recorded }) => {
    if (metric === "agreement")
      return v.verified ? (100 * (v.aligned || 0)) / v.verified : null;
    if (metric === "automatic_rate")
      return v.completed ? (100 * (v.automatic || 0)) / v.completed : null;
    if (metric === "completion_rate")
      return v.transactions
        ? (100 * (v.completed || 0)) / v.transactions
        : null;
    if (metric.endsWith("_rate")) {
      const service = metric.split("_")[0];
      const ok = v[service + "_ok"] || 0,
        total = ok + (v[service + "_failed"] || 0);
      return total ? (100 * ok) / total : null;
    }
    if (
      metric.endsWith("_tokens") ||
      metric === "reported_micros" ||
      metric.endsWith("_seconds")
    )
      return v[metric] ?? null;
    if (
      [
        "model_ok",
        "retries",
        "job_failures",
        "receipt_calls",
        "receipt_micros",
      ].includes(metric)
    )
      return v.samples || metric in v ? v[metric] || 0 : null;
    return recorded ? v[metric] || 0 : null;
  });
  const percent = metric.endsWith("_rate") || metric === "agreement";
  const peak = percent ? 100 : Math.max(1, ...values.map((v) => v ?? 0));
  const index = points.findIndex((p) => p.start === selected);
  const i = index < 0 ? points.length - 1 : index;
  const format = (v: number | null) =>
    v === null
      ? "No data"
      : metric.endsWith("_seconds")
        ? elapsed(v)
        : percent
          ? Math.round(v) + "%"
          : metric.endsWith("_micros")
            ? usd(v)
            : v;
  const point = points[i];
  const filter = filters[metric];
  return (
    <div className="stack">
      <select
        aria-label="Chart metric"
        value={metric}
        onChange={(e) => choose(e.target.value as Metric)}
      >
        {Object.entries(metrics).map(([key, label]) => (
          <option key={key} value={key}>
            {label}
          </option>
        ))}
      </select>
      <small>
        {values.every((v) => v === null)
          ? "No observations in this period."
          : "Peak " +
            format(Math.max(...values.map((v) => v ?? 0))) +
            " · Select a bar to inspect it."}
      </small>
      <svg
        className="health-bars"
        viewBox={`0 0 ${points.length * 20} 112`}
        preserveAspectRatio="none"
        aria-label={metrics[metric] + " trend"}
        role="img"
        onClick={(e) => {
          const r = e.currentTarget.getBoundingClientRect();
          const p =
            points[
              Math.floor(((e.clientX - r.left) / r.width) * points.length)
            ];
          if (p) select(p.start);
        }}
      >
        {values.map((v, j) => {
          const h = v === null ? 0 : Math.max(2, (100 * v) / peak);
          return (
            <g key={j}>
              <rect
                x={20 * j + 1}
                width="18"
                height="108"
                rx="3"
                fill={j === i ? "#d5ebe3" : "#f3f6f4"}
              />
              <rect
                x={20 * j + 3}
                width="14"
                y={105 - h}
                height={h}
                rx="2"
                fill={j === i ? "#00594b" : "#58a496"}
              />
            </g>
          );
        })}
      </svg>
      <div className="health-links">
        <span>{date(points[0].start, hourly)}</span>
        <span>{date(points.at(-1)!.start, hourly)}</span>
      </div>
      <div className="health-links">
        <button
          aria-label="Previous period"
          disabled={!i}
          onClick={() => select(points[i - 1].start)}
        >
          ←
        </button>
        <b aria-live="polite">
          {date(point.start, hourly)} · {format(values[i])}
        </b>
        <button
          aria-label="Next period"
          disabled={i === points.length - 1}
          onClick={() => select(points[i + 1].start)}
        >
          →
        </button>
      </div>
      {filter && !!values[i] && (
        <a
          href={`/transactions?view=${filter}&start=${point.start}&end=${point.end}`}
        >
          View transactions for this period →
        </a>
      )}
    </div>
  );
}
export function Trends({ data: d }: { data: Snapshot }) {
  const [period, set] = useFilter("window", "7d");
  const { data: r, error } = useData<HistoryData>(
    "health/trends?window=" + period,
  );
  const s = d.signals,
    a = d.agreement;
  const t = r?.totals ?? {};
  const view = (filter: string) =>
    r
      ? `/transactions?view=${filter}&start=${r.points[0].start}&end=${r.points.at(-1)!.end}`
      : undefined;
  return (
    <>
      <section id="processing" className="panel stack">
        <h2>Processing</h2>
        <div className="health-links">
          {["24h", "7d", "30d"].map((k) => (
            <button key={k} aria-pressed={period === k} onClick={() => set(k)}>
              {k}
            </button>
          ))}
        </div>
        <small>
          Arizona time · includes the current partial{" "}
          {period === "24h" ? "hour" : "day"}. Transaction results follow email
          arrival time. Refreshes every minute.
        </small>
        {error ? (
          <p role="alert">{error.message}</p>
        ) : !r ? (
          <p>Loading history…</p>
        ) : (
          <>
            <Chart points={r.points} hourly={period === "24h"} />
            <Stats
              rows={[
                [
                  "Emails processed / received",
                  (t.handled || 0) + " / " + (t.mail || 0),
                ],
                [
                  "Completed / total",
                  (t.completed || 0) + " / " + (t.transactions || 0),
                  view("processed"),
                ],
                [
                  "Automatic share of completions",
                  rate(t.automatic, t.completed),
                  view("automatic"),
                ],
                ["Review decisions", t.reviewed || 0, view("reviewed")],
                ["Failed transactions", t.failed || 0, view("failed")],
                ["Job retries", t.samples ? t.retries || 0 : "—"],
                ["Failed job attempts", t.samples ? t.job_failures || 0 : "—"],
              ]}
            />
            <h3>Average and 95th percentile</h3>
            <Stats
              rows={Object.entries(r.timing).map(([k, v]) => [
                (k === "automatic"
                  ? "Automatic"
                  : k === "approval"
                    ? "After approval"
                    : "Email cleanup") +
                  " (" +
                  v.count +
                  ")",
                elapsed(v.mean) + " / " + elapsed(v.p95),
              ])}
            />
            <small>
              {Object.keys(r.timing).length
                ? "Only measured, completed intervals."
                : "No completed timing samples yet."}
            </small>
          </>
        )}
      </section>
      {r && (
        <section id="intelligence" className="panel stack">
          <h2>Intelligence · {period}</h2>
          <Stats
            rows={[
              ["Extracted without AI", rate(t.direct, t.extractions), "/rules"],
              ["Agreement with verified evidence", rate(t.aligned, t.verified)],
              ["Verified model samples", t.verified || 0],
              ["Successful AI requests", t.samples ? t.model_ok || 0 : "—"],
              [
                "Input / output tokens",
                (t.input_tokens ?? "—") + " / " + (t.output_tokens ?? "—"),
              ],
              [
                "Reported AI cost",
                t.reported_micros_calls
                  ? usd(t.reported_micros) +
                    " · " +
                    t.reported_micros_calls +
                    " priced calls"
                  : "Unavailable",
              ],
              ["Receipt calls", t.samples ? t.receipt_calls || 0 : "—"],
              ["Receipt tokens", t.receipt_tokens ?? "—"],
              [
                "Estimated receipt cost",
                t.samples ? usd(t.receipt_micros || 0) : "—",
              ],
            ]}
          />
          <small>
            AI request totals exclude receipt vision. Tokens and costs cover
            reported usage only.
          </small>
          <h3>Current learning</h3>
          <Stats
            rows={[
              [
                "Active / learning templates",
                s.patterns_active + " / " + s.patterns_learning,
                "/rules",
              ],
              [
                "Suspended / paused",
                s.patterns_suspended + " / " + s.patterns_paused,
              ],
              ["Templates awaiting evidence", s.templates_awaiting],
              [
                "Receipt cost this month (UTC)",
                usd(s.receipt_month_micros) +
                  " · " +
                  s.receipt_month_calls +
                  " calls",
              ],
              ...(a
                ? ([
                    [
                      "Category suggestions matching current postings",
                      rate(a.agreed, a.compared),
                    ],
                    ["Rules needing attention", a.attention, "/rules"],
                  ] as [string, string | number, string?][])
                : []),
            ]}
          />
          <small>
            {a
              ? "Category and rule snapshot from " +
                date(a.stamp) +
                ". Agreement does not imply acceptance."
              : "Category agreement will appear after the next scheduled scan."}
          </small>
          <h3>Service requests · {period}</h3>
          <Stats
            rows={r.services.map((v) => [
              v.name,
              v.ok + v.failed
                ? rate(v.ok, v.ok + v.failed) +
                  " · " +
                  v.failed +
                  " failed of " +
                  (v.ok + v.failed)
                : "No requests observed",
            ])}
          />
          <small>
            Request success measures observed calls only.{" "}
            {r.points.filter((p) => p.values.samples).length} of{" "}
            {r.points.length} periods have operational samples. Empty chart
            slots mean no measurement.
          </small>
        </section>
      )}
    </>
  );
}
