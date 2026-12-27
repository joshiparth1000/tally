# Tally

Port of the active **ActualBudget Import Transaction** n8n workflow. [PARITY.md](PARITY.md) maps all 108 nodes and outputs. The checked-in manifest defaults to scheduling disabled. The running deployment can override this.

## Tally on the web

Tally is a single-owner companion to Actual Budget. The React frontend in `frontend/` and the FastAPI processor in `budget/` run in separate deployments behind one HTTPS host. The five destinations are Overview, Inbox, Reconcile, Receipts and Activity. The processor owns all calculations, review state and database writes. The frontend packages the shared receipt and statement editors. The scoped email views and dashboard use the same decision rules.

Sign in at `/` with the Actual Budget server password. The backend reads `TALLY_PASSWORD` from the same `actualbudget-api-secrets/password` Secret reference as the Actual adapter in this cluster. Verify that mapping before installing elsewhere. No credentials are embedded in frontend assets. Rotate the shared credential and restart affected services together. Changing it invalidates previous dashboard sessions. Treat disclosure as affecting both applications. The single-login throttle applies globally. Normal sessions expire after 30 minutes idle or 24 hours total. Remembered sessions last up to 30 days. Secure host-only cookies and an origin check protect dashboard actions. Email links only open the specific review and never sign the browser into Tally.

The home page displays observed integration failures and the last successful Gmail poll. These are passive indicators, not live integration probes. Activity is searchable by merchant, transaction date or processing result. The weekly totals use the last seven days of received messages. Pending counts cover all dates.

## Runtime

Use one Python process, one replica and a persistent writable /data volume. The included Deployment uses Recreate, a ClusterIP Service, a PVC and the existing automation namespace. The deployment manifest pins a tested GHCR build and keeps scheduling disabled until Gmail is configured. GitHub Actions tests pull requests and publishes application changes on main as latest and sha-<commit>. Rollouts are explicit. Verify anonymous access before applying deployment.yaml. The image contains the Python source, prompt and bank filters. Keep personal configuration, OAuth tokens and financial records outside the build context. The companion review-ingress.yaml routes the public pages to Nginx and only the required API, asset and callback paths to the processor. Keep it separate from Actual Budget, whose root service worker can intercept navigation to webhook URLs. The old host retains the two server routes for previously issued links. The app sends no transaction-completion emails. Monitoring lives in Grafana.

| Setting | Meaning |
|---|---|
| SCHEDULER_ENABLED | The application defaults to true when unset. The checked-in deployment.yaml explicitly sets false. Applying it unchanged disables scheduling. Enabling starts scheduled jobs and workers and requires full credentials. |
| MODE | Defaults to dry-run. Only live changes bank alerts or transactions in Actual. A signed-in owner can explicitly save one real category rule even in dry-run. Dry-run cleanup is limited to its own review notices. Each mode opens a separate SQLite file. |
| CLIENT_ID, CLIENT_SECRET, REFRESH_TOKEN | Gmail OAuth offline credentials for the source mailbox. Both modes require gmail.modify for message-level Trash. Gmail must have the four existing activebudget labels. |
| ACTUAL_URL, BUDGET_ID | API root including /v1 (default http://actualbudget-api:5007/v1) and budget sync ID |
| ACTUAL_HEADER, ACTUAL_KEY | Header name (default X-API-KEY) and complete value, including any prefix required by the server. Check against the deployed adapter. |
| LITELLM_URL, LITELLM_KEY, MODEL | OpenAI-compatible base ending in /v1, bearer key and model (default nemotron-super) |
| PUBLIC_URL, REVIEW_TO | Dedicated HTTPS origin and review mailbox. Use a different origin from the active n8n routes. |
| SIGNING_KEY | Stable random secret of at least 32 characters. Keep separate from database backups. Rotation invalidates signed decisions, grouped links and grouped sessions. Upload and edit tokens and sessions are independent of this key and remain valid until used, invalidated or expired. |
| MAX_ATTEMPTS | Retry limit for extraction and financial processing, default 8, range 1–20. Exhausted financial operations return for manual review. |
| REVIEW_DAYS | Lifetime in days of direct signed actions and edit links. Defaults to 7 with a range of 1–30. Grouped and upload links use separate time limits. |
| REMEMBER_APPROVALS, REMEMBER_MAX_CENTS | Default 5 verified approvals and 25000 cents. Configuration can tighten these thresholds. |
| CATEGORY_CONFIDENCE_PERCENT | Default 95, range 95–100. |
| DATA_DIR | SQLite directory, default /data. Protect the database and WAL as financial data. |

Route GET /webhook/activebudget-review-confirm and POST /webhook/activebudget-review-decision through TLS. Tally serves /reconcile, /review and /review/submit. The old /upload and /access links redirect to the new pages. Previously opened forms can still submit to their original endpoints. Keep health and metrics endpoints internal. Suppress query strings and request bodies in proxy logs. GET serves the auto-submitting form. POST accepts one signed decision while the review is pending. JavaScript-capable scanners or anyone with the link may still submit a decision. The service has no separate approval login. Existing n8n links belong to n8n and must finish there before cutover.

## Passwordless access

Visit `/reconcile` to compare a statement directly after signing in. For legacy upload link requests only REVIEW_TO can receive the email. The service permits one request per minute and five per rolling hour. Upload links expire in 15 minutes. Edit & Approve links in review messages expire after REVIEW_DAYS (default seven days) or when the review is resolved or deferred. Treat these links like passwords. Anyone who has the link can use it.

Open the email link to go directly to the edit, upload or grouped review form. Opening a form never approves a transaction. Edit & Approve shows the original account, merchant, date and amount. Choose Expense or Income, enter a positive amount, then approve the changes. Validation errors keep the form available for correction. The browser removes the secret from the URL fragment and exchanges it via POST. The resulting form works once for 15 minutes. SQLite stores only hashes of these credentials. Use the configured HTTPS origin and preserve the Origin header. Turn off email link rewriting and request body logging.

Choose a single account per submission. Upload up to five UTF-8 CSV, OFX or QFX files of at most 1 MB each. CSV supports comma, tab, semicolon and pipe delimiters. The form recognizes common date, payee and amount header variants in any order and offers per-file column selection for unknown or ambiguous formats. Choose columns manually to override the defaults or reverse a positive-spending amount column. Use ISO or US month/day/year dates and either signed Amount (negative for spending) or separate Debit and Credit columns. Use a positive value on one side and leave the other blank or zero. Debits become negative and credits positive. Transaction Date takes precedence over Date. When present, Posted Date is a second matching date and determines statement coverage. First select the account explicitly. OFX/QFX account mappings use a keyed fingerprint and can be reused on later uploads. CSV always requires selection. The comparison itself is read-only. The service retains fingerprints and proposal details, not statement files. Enter the signed net total to check the combined file total. Only provide coverage dates when the export represents the entire interval. Confirm the account, dates and sign convention before interpreting the results.

### Grouped reviews

Recurring recommendations and legacy emailed statement reviews use one link for up to 100 items. Open it to choose actions and save once. On the first digest cycle after 24 hours, the processor moves its verified grouped email from Inbox to Trash if the link was never opened, regardless of Gmail read status. Failed cleanup retries on subsequent cycles. Each grouped link expires after 24 hours, opens once and creates a single-use 15-minute session. Save before it expires. This email flow applies only to older emailed statement reviews until resumed in the statement page. If a selected item changed, nothing is saved. Single-item emails retain direct actions.

Skipped recurring recommendations wait for the next Monday review at 08:15 Phoenix time. The same timing applies when a recurring review session times out or a grouped link expires unopened. A failed Gmail cleanup does not delay the review. Unopened statement discrepancies follow the REVIEW_DAYS reissue interval measured from the original send. Saving or timing out an opened form does not trigger unopened-email cleanup.

### Statement decisions

The comparison table shows signed statement and Actual totals for debits, credits and net. Difference means statement minus Actual. Without explicit coverage the comparison includes the first purchase through the last posting plus paired entries just outside this span. Unpaired rows from partial exports can affect the gap. The breakdown separates paired amount differences from unpaired totals. Suggestions use local transaction evidence only. They never change matches or approve decisions.

Net spending is purchases minus credits and payments for the compared period. The projection includes successful dry-run imports and corrections that still apply to this file, plus selected changes, including filtered selections. Submitted changes are estimates until verified. Compare the file again after processing to refresh the projection. Resume review alone has no statement totals because uploads are not retained.

For partial exports with separate posting dates, a second estimate excludes unpaired purchases after the last transaction date through the last posting date. Expand Possible cutoff charges to inspect the entries. This estimate never changes the ledger, the original totals or the review decisions. Explicit complete periods do not use the estimate.

Review discrepancies on the comparison page, newest transaction first. Actual-only entries use their Actual date. Select actions and save once within 15 minutes. Unselected rows stay on the page. Use Resume review from a fresh statement access link to return later without the file. Discard all pending clears the currently available statement reviews across accounts after confirmation. To discard individual rows, choose Discard from review and save. Discarded items can return on a new comparison. Saved decisions and future deferrals stay intact. Defer hides a row for seven days. Inline comparisons, unfinished sessions and deferrals do not generate separate review emails. A new comparison refreshes previously pending rows for the same statement lines. Existing decisions stay recorded.

Matching reserves exact bank references first. Equal signed amounts within three calendar days of purchase or posting are ranked by date proximity, preferring purchase dates on ties. It checks imported names, Actual payees, exact imported-payee rules, remembered names, common merchant formatting and positive card payments against transfers. For a statement name such as '1234 Example Market AT Plaza', the full merchant before AT can match a unique unclaimed entry with the same signed amount on the purchase or posting date. This fallback requires at least eight normalized merchant characters and never proposes an amount change. A statement brand can also match the complete opening words of a longer Actual name when the purchase date and signed amount agree and there is only one eligible candidate. This fallback requires at least five letters and excludes common payment labels and transfers. After stronger matches claim their entries, unresolved repeated charges compete for remaining candidates for up to eight passes. A repeated ledger ID counts once. Conflicting versions stop comparison. Identical statement rows remain separate review items. Ties stay in review. A ledger entry can only match once. Possible combined charges and splits are review-only suggestions.

Same merchant · remember is available for a unique unclaimed candidate. It defaults to pending unless a consistent abbreviation has unique same-day evidence across at least three dates (five for weaker shorthand) and two amounts. Save selections includes filtered rows. Saving records the keyed name fingerprint, account, statement merchant label and Actual payee ID for future comparisons (up to 2,000 mappings per database). Use Remembered merchants on the upload page to review and forget a mapping. Older mappings without available labels show a short identifier. Filtered selections show separate visible and hidden counts and require confirmation before saving. Actual rules are unchanged. Recompare the file to refresh results. Both dates are checked again before applying decisions. Imports retain the purchase date when supplied. Ambiguous matches require investigation. Select Import, Keep Actual or Defer for a missing entry. Only missing entries with bank IDs are eligible for bulk approval. Select eligible imports fills the corresponding choices for review before saving. Bulk approval queues separate rechecked operations, so a conflict can block an individual entry.

A unique nearby imported name can suggest a possible amount adjustment even if one name is truncated by up to six characters after at least twelve matching letters or digits. Different transactions excludes the rejected pairing when you compare the file again. Other candidates can be considered. This choice performs no import or edit. Eligible corrections preselect Update amount on the comparison page. Save selections approves the proposed amount changes, including filtered rows. Choose Leave pending to skip an update. Only the amount changes in live mode. The writer rechecks the account, target ID, date, payee, imported name and reference, previous amount, category, cleared status and protection flags. Older proposals without a target fingerprint need a fresh comparison. Transfers, splits and locked or reconciled entries are ineligible. Changed or conflicting matches return for investigation. The processor never deletes ledger entries. Actual remains responsible for final reconciliation and locking.

### Review and category policy

Native Actual rules take priority. Tally previews supported imported names, payee renames, account, direction and amount conditions in pre, default and post order. Conflicting or unsupported matches prevent automatic assignment. Unrelated rules with a definite nonmatch do not block other payees. Actual runs the full rules on import.

Category history uses the same account and direction over the preceding year. Five or more unanimous categorized examples can avoid a model call. Otherwise AI receives the merchant, direction, visible categories and up to 20 prior categories. Automatic AI assignment requires at least three unanimous examples and the configured confidence threshold (95% by default). Mixed, split or incomplete evidence limits the result to a suggestion. No additional review emails are generated. Learning preferences are read through fixed ActualQL selects over the bridge's POST /run-query endpoint. If the bridge disables these reads, learning suggestions pause while native rule preview stays available.

Approve & Remember requires five approvals within 180 days with no relevant rejection or edit. It applies only to the same template, bank binding, account and merchant, for generic pending purchases up to $250 and three times the historical median. Ordinary approval never grants an exemption. Remember requests take effect only after a verified creation or update, or a successful simulated import. A discrepancy, hold risk or unusual amount can suspend it. Duplicate checks still run. New transaction reviews omit the statement and timed snooze buttons. Unexpired links in older emails remain valid.

### Native schedules

At 08:15 Phoenix time the service checks Actual schedules for missed observations, possible duplicate charges and changes in recurring amounts. Missing observations do not establish a failed payment. The first scan and Monday scans suggest weekly, biweekly or monthly schedules. Create Schedule always disables automatic posting. Failed accounts and malformed schedules are logged separately. Exhausted schedule retries return to recurring review for verification, retry or dismissal. Ignore dismisses the proposal, and Remind Later defers it seven days. Single-item schedule emails retain direct actions and do not repeat automatically. The default grace and date tolerance are three days. The fixed increase threshold is 5% and the variable threshold is 50% after six observations. Override with `SCHEDULE_GRACE_DAYS`, `SCHEDULE_TOLERANCE_DAYS`, `FIXED_INCREASE_PERCENT` and `VARIABLE_CHANGE_PERCENT`.

## Receipt splits

Open `/receipts` to start directly after signing in. Previously issued email links are valid for 15 minutes. Sessions expire after 15 minutes of inactivity or one hour in total. Approval and cancellation end the session and queue the verified receipt-link email for Gmail Trash. Scheduled cleanup also removes read or unread inbox copies after an unopened link or active session expires. Archived messages are left alone. A session permits five model requests including retries. Manual entry remains available after the limit.

Select an existing cleared USD purchase or start with a receipt. Use the camera, choose up to five pages of JPEG, PNG, HEIC or PDF for one receipt, or enter items manually. Crop, mask and review each page locally. Extraction sends prepared images and visible category names through the configured proxy to OpenAI. Manual entry skips the model. Check the match, item categories, adjustments and final totals before approval. The processor rechecks the transaction and visible categories before saving.

Receipt approval only simulates the split. It never creates a transaction or writes to Actual. SQLite retains approval totals, transaction references, keyed fingerprints and category learning, without receipt files or item descriptions. The form suggests Learn across merchants for common product names or a previously shared match. Conflicting categories, returns, prior store-only learning and unfamiliar codes default to this store. Override each checkbox before approval. Suggestions use local history and a conservative list of exact product names without additional model calls. Merchant-specific matches take precedence. Learning keeps at most 5,000 keyed mappings across both scopes, ranked by usage and confidence. The cache contains no transaction IDs, dates, quantities, prices or names. Startup removes the old transaction-linked votes. Revisions replace active duplicate fingerprints and can correct mappings present in the revision without increasing their usage. Removed items cannot be traced back to undo earlier learning.

Page changes discard the current draft. Finish all masks and crops before sending. Check repeated items across pages before approval. The processor applies item discounts before basket discounts, then tax, fees, membership, tips, other adjustments and other payments. Proportional allocations use the running item balances and distribute rounding cents in a consistent order.

The receipt date helps match transactions and detect repeat purchases. If blank, it defaults to the selected transaction date without changing Actual. Each item shows its price, allocated adjustments and final total. Adjustments assigned directly to a category only affect the category totals. Adjustments update the temporary draft automatically. Include in sales tax appears for proportional sales tax and defaults to Yes unless an item was explicitly marked No. For all merchants the form checks printed merchandise subtotals and extended prices against quantity or weight times unit price when supplied. With consent, inconsistent arithmetic triggers at most one additional paid extraction within the session limit. Quantity and unit price are used only during extraction and omitted from the form. The entered item amount controls the split. Only monetary discrepancies trigger a recheck, and unresolved subtotal, receipt or posted charge differences block approval. The processor never adds a balancing entry. Sales taxes use the discounted base, printed groups or a unique non-overlapping rate match. Uncertain shares are labeled estimated and allocated proportionally. Expand adjustment or item options to override defaults. Confirm repeated items only when flagged. Follow any prompts above Review category totals, then choose Approve simulation to save the category totals.

Set `RECEIPT_MODE=dry-run` with the scheduler enabled to serve the page. The default is disabled. Configure `RECEIPT_LITELLM_KEY` from a separate Kubernetes Secret restricted to the `receipt-vision` alias (GPT-5.4 Mini). The proxy enforces the spending limit externally. Extraction can incur costs even in dry run. The processor only posts to `/chat/completions` under `LITELLM_URL`. It handles structured budget or quota errors and HTTP 429 without automatic retries. A 502, 503 or 504 gets one retry. Monthly call and estimated cost metrics are for monitoring only.

For local browser testing, run `npm ci --omit=optional --ignore-scripts` in `budget/receipt_ui`. Docker includes the required browser assets.

## Dry run

**One real side effect in Actual is available to the signed-in owner.** Activity → Rules → Category learning shows proposed native rules. Review the evidence and confirm Create rule in Actual or Update rule in Actual to change a single rule for future matching imports, including n8n. No historical transactions are rewritten. The scheduled scan, email approvals and transaction simulations never save rules.

**Dry run sends real review requests, reminders, requested upload links, schedule recommendations, exceptions and statement digests.** Schedule and statement approvals are simulated. Transaction approvals re-read the alert and run the same validation and duplicate checks as live processing. When Wells Fargo summaries include an earlier withdrawal date inside a description, the processor uses the summary date if every row passes the amount, account, merchant, source, date and reference checks. After approval, a unique cleared posting up to three days later can match by exact Gmail import ID, source notes, transaction index, account, merchant and amount. Other conflicts invalidate previous links and reopen review. Superseded emails are cleaned once a replacement has been sent. Subjects start with [DRY RUN]. It records clicks only in dry-run.sqlite. It performs Gmail reads, OAuth refresh, LiteLLM inference and Actual reads. It also cleans up expired unopened grouped emails as described under Grouped reviews. After approval or denial it moves its own verified transaction review requests and reminders from Inbox to Trash by message ID. It checks the stored notice ID, Sent label, dry-run subject and both signed actions. Already archived messages stay archived. Failed cleanup retries on subsequent polls. It never changes source alerts, trashes threads, imports or clears transactions. Run alongside n8n only in this mode. Two review emails for one alert are possible during comparison. Only the original n8n email links affect the current budget.

The prediction table stores the initial verdict, timestamp, classification and reason or match ID. Join prediction.item to item.id for the current payload, Gmail ID, index and eventual decision. Edit & Approve replaces item.payload and records the previous payload in audit.detail under the edited event. Mail ingestion failures remain on mail.error. The audit table stores local processing events. No email bodies or credentials are intentionally logged. Keep records private.

For an offline comparison, supply one normalized JSON line per n8n candidate for the same observation window. Include mid (Gmail message ID), index, verdict (import, review, matched or defer), account, date, merchant, amount_cents, category, imported_id, review_classification, import_cleared (default true), auto_clear_on (default null), and optionally decision. The tool compares the original verdict and first pre-edit payload when available. Decisions, message-level evidence counted per item and final outcomes have separate totals. Supply both --start and --end as UTC Unix seconds to filter mail creation and baseline observed_at over the same half-open interval. Use a consistent SQLite backup including committed WAL data.

    python tools/compare.py /path/to/dry-run.sqlite /private/n8n.jsonl

The tool reports aggregate differences, one-sided records, ambiguous baselines and missing evidence. It makes no external calls. The n8n export must be normalized separately. A message already labeled or trashed by n8n can be missed. An earlier n8n import can appear to Python as a duplicate. Recheck those timestamps against the original execution before drawing conclusions. A dry run cannot validate external writes.

## Verification and scope

    uv sync --frozen
    uv run --frozen pytest -q --cov=budget
    uv run --frozen ruff check .
    uv run --frozen ruff format --check .
    uv run --frozen vulture budget tools --min-confidence 80
    docker build -t tally-backend .
    docker build -f frontend/Dockerfile -t tally-frontend .

The local test suite uses mock services and synthetic emails. Six historical candidates from five n8n executions matched on routing and compared fields using saved model outputs. No production fixtures are included. The sample contained four imports and two reviews. It did not exercise every path. Dry-run deployment checks have verified Gmail access, delivery of grouped recommendations, the public review route, Actual reference reads and rejection of invalid webhook requests. The processor has recorded simulated decisions. These checks do not establish full routing parity, model accuracy or successful live budget writes.

Discovery runs every five minutes. Two extraction workers feed a serialized financial writer. Decisions take priority over ordinary routing. Reminder checks run every quarter hour with targets at 6 and 24 hours after the initial transaction review, then every 48 hours from the last reminder, outside 22:00–07:00 Phoenix quiet hours. Nightly clearing runs at 23:55 Phoenix time.

Each batch shares reference data and merges overlapping account lookups, retaining the original three-day window on either side of each transaction. Writes invalidate cached results. The database tracks mode, decision, processing state, import outcome and cleanup separately. On first startup the service migrates its own SQLite records in place. Existing n8n decisions remain in n8n.

Live cleanup trashes each resolved item's review messages and reminders by Gmail message ID. The source alert stays until all siblings resolve and notice cleanup succeeds. Failed cleanup retries without replaying verified imports. Dry-run decisions trigger only review message cleanup.

Implementation differences include signed action-specific links, stricter date and index validation, retrying missing imports only, and per-item failure isolation. Multiple unresolved verification matches stop automatic completion. The AI prompt uses the exported system instructions and schema with an explicit untrusted-input instruction. Gmail MIME parsing and structured output enforcement may differ from n8n. Do not switch to live while the original writer is enabled.

## Tally dashboard

**Home → Automation health** shows service observations since startup, the latest Gmail poll, queued work and failed jobs. The connection test reads Gmail profile and Actual accounts. AI status uses existing traffic. Renew OAuth on the trusted desktop if necessary.

In dry run, scan up to 100 matching messages per bank over seven days including Trash, excluding spam. Up to 20 unseen notifications are offered per scan. Each recovery requires confirmation within ten minutes. A retry of an exhausted extraction requires the original job and queued message. Both use the regular extraction worker and may call a model or send review mail. Neither changes the source message.

**Activity → Transactions** shows processing evidence and the source email link. Actual lookup uses an exact source identifier within seven days either side of the transaction date. Related receipt and statement information requires one unique match.

**Activity → Merchants** groups completed records by account and normalized merchant. Forgetting a local mapping affects future statement comparisons and leaves Actual rules intact.

**Activity → Refunds** compares cleared purchases and credits for a selected account over the last 365 days. Suggestions require the same normalized payee and a credit dated on or after purchase. Confirm each credit once. Partial credits may accumulate up to the purchase amount. Expected amounts include already confirmed credits. Local tables store transaction and account IDs and expected cents only. Review stale links if ledger entries change or leave the date range. Tracking never edits Actual.

**Activity → Coverage** compares transactions extracted from notifications received over 30 days against Actual. The account lookup covers transaction dates within the past year and allows seven days on either side for posting. A single matching source identifier and amount counts as matched. Merchant similarities, ambiguous matches and possible tips (same sign, up to 40% difference within three days) require inspection. Missing means no candidate was found within those limits. It does not prove a transaction is missing from the bank or replace statement reconciliation. Use Health for messages that never reached extraction.

**Check matches and corrections** is available in Coverage and transaction details. In dry run, confirming a duplicate, keeping both, adjusting an amount, simulating a missing entry, correcting fields or undoing a simulated import creates a reversible projection. A projection is a local record with a source reference and ledger snapshot digest. It leaves the original processor result, statement reconciliation, Gmail and Actual unchanged. Changed matches require another review. Use Discard projection to undo it. Protected ledger entries cannot receive projected amount updates. Live ledger editing is disabled.

**Activity → Rules** shows active Actual rule count and links to Actual and local statement mappings. Pause or resume direct template processing, forget remembered approvals and remove category suggestions. Pausing uses normal model extraction and may incur model usage. Resuming cannot override validation. Opting into category learning during correction creates a suggestion for the original account and normalized merchant. Conflicting suggestions are ignored. Suggestions never approve transactions or change Actual rules.

**Activity → Rules → Category learning** refreshes on opening and daily at 04:15 Arizona time. It checks up to 365 days in open budget accounts. It shows rule coverage, category changes since the first verified posting, potential payee aliases, mixed payees and rule health. AI agreement compares labels against current linked categories and cannot prove user acceptance. The daily scan stores aggregate counts and a timestamp. Transaction history stays in Actual.

New suggestions require a single category across at least five qualifying transactions on three dates for a payee, account and direction. Transfers, starting balances, disabled payees and split purchases are excluded. Updates require an exact simple rule, five recent entries agreeing and at least three distinct dates with linked changes from that rule's category. Changes to broad or complex rules stay in Actual's rule editor. Each confirmation is session-bound, expires after 15 minutes, and requires fresh evidence. If the bridge cannot confirm a save, inspect Actual before retrying.

**Activity → Rules → Bank templates** includes a guide for each observed email layout. The guide shows the sender, subject prefix, expected body fields, a fictional example when supported, validation progress and recent matches. The subject prefix identifies the message type after Gmail filtering. It does not itself enroll new mail in processing. Validation progress uses the same evidence window and field thresholds as the processor. An active template may still use AI.

**Compare layouts** explicitly reads the most recent available observation’s email per variant (first eight plus the selected variant) and verifies the fingerprint. Only recognized labels and HTML table element counts return to the browser. The comparison does not retain the email, invoke a model, change labels or rerun extraction. Opening a guide alone uses local records.

**Inbox → Analyze & review** explains unknown alerts, failed extraction jobs and suspended templates inline. Templates already processed through the model, including summaries, appear under Advisories and Automation health. Advisories are excluded from the actionable badge. Account edits, cleanup and statement investigation retain their existing workflows.

Opening Inbox never invokes a model. An explicit analysis can use the configured chat model and fallback. Only fixed vocabulary, counts, recognized keywords, status and permitted choices go into the prompt. No raw mail, account IDs, transaction amounts or subject text are sent for advice. Equivalent evidence shares advice for seven days. Errors are cached for five minutes. A 429 stops advice attempts. Suggestions cannot apply decisions, override validation, restart learning or mute alerts. AI confidence is self-reported.

Unknown format samples use hashed message references. Analysis searches up to 500 recent messages from the bank and verifies the format before offering processing. Source references in Actual are checked within seven days of the email. This cannot verify unrelated manual entries. Ignore once dismisses a single case. Hiding a format affects exception reporting only. Use Activity → Exceptions to see the last 30 decisions or restore alerts. Processing and extraction retries are dry-run only and can generate real review email.

Keep learning acknowledges the current evidence and leaves validation active. Recheck recalculates scores using stored evidence. Restart validation sets a new cutoff for future confirmations without deleting historical comparisons. Neither can force activation. Review tomorrow defers the case up to 24 hours. Unrecognized alert samples leave the inbox seven days after discovery or when processed.

## Transaction troubleshooting

Use the read-only lookup inside the running processor. It returns private JSON to the operator, including merchant, signed amount in cents, category, account, review reason and decision. Keep that output out of public issues. Combine filters to narrow results.

    kubectl -n automation exec deploy/tally-backend -- python -m budget.trace --item 42
    kubectl -n automation exec deploy/tally-backend -- python -m budget.trace --merchant "Sample Shop" --date 2026-01-01 --cents -2599

Use mail_ref to find all events for one Gmail message, trace_id for a single transaction, and run_id for one job. Events before extraction belong to the whole email. Shared import attempts list the affected item IDs. Pod logs omit amounts, merchant names, full message IDs, raw prompts, model responses, review links and credentials. The saved_transaction summary comes from the persistent record. Older transactions can return no_detailed_trace. Detailed message events are pruned after 30 days on subsequent trace writes. The existing transaction and audit records have separate lifetimes.

    kubectl -n automation logs deploy/tally-backend --since=24h | jq -c 'select(.item == 42 or .event == "job_failed" or .outcome == "with_errors")'

A job finishing with errors may still have recovered. Look for model_failed followed by model_validated, the duplicate_check counts, routing reason, verification attempts and final state_changed. Request durations and model durations overlap. Token counts are available when the upstream model reports usage.

## Pattern learning

The learner fingerprints bank, subject family, ordered field labels and HTML layout. Ten parsers cover Chase purchases and pending credits, Citi transactions, Capital One purchases and posted credits, and Wells Fargo summaries, payroll, sent and received Zelle payments and mobile deposits. The existing searches still decide which alerts enter the workflow. An hourly read-only scan of the last two days, including Trash, inventories additional transaction-related subjects from the same senders in layout_sample. These samples never trigger model extraction, reviews or transaction processing.

The SQLite pattern registry tracks observations by distinct Gmail ID. The normal configured model independently extracts and classifies alerts. For unfamiliar single-transaction layouts, the model may select from fixed field labels and directions. These choices cannot contain executable expressions. Unsupported layouts fall back to the normal model. An altered structure gets a separate fingerprint. No raw email body is stored by the learner.

SQLite tracks field-level observations for count, account, date, signed cents, merchant and reference. Promotion requires matching parser, model and ledger evidence on distinct messages. Purchases need ten examples, credits eight, payroll, Zelle and mobile deposits five, and summaries ten messages containing at least 25 rows. Direct extraction never counts as independent model evidence. One discrepancy resets the affected field's streak. An amount-only change after an exact ledger match is recorded separately and suspends merchant exemptions. Fresh evidence can restore it. Reconciliation retries with backoff for 30 days and rechecks recent matches daily. Denied and manually edited transactions are excluded.

Direct processing requires a known binding, repeated matching policy examples, stable financial fields and no risk signals. Merchant normalization can use a constrained model call. Sampling checks every fifth example, then every twentieth after 50 confirmations. Complex alerts including summaries retain full model validation. Use separate mode databases. After migration, matching a processor-written record confirms the write but cannot by itself prove the original bank amount.

JSON events include pattern_discovered, pattern_comparison, pattern_validation, pattern_writer_comparison, pattern_direct and pattern_outside_queue. Inspect aggregate progress without displaying mail contents using the following query in the dry-run database.

    SELECT bank,kind,fingerprint,status,observations,verified,failures FROM pattern ORDER BY last_seen DESC;

## Extraction recovery

Parsing runs before extraction and logs pattern_parsed with the candidate count. Only validated alerts meeting the existing direct-processing criteria may skip model checks. The primary MODEL defaults to nemotron-super with a 90-second HTTP timeout. On failure or invalid output the processor tries FALLBACK_MODEL once (gemini-flash-lite, 60 seconds) through the same LiteLLM key. Both routes must be allowed on that key. An empty fallback or the same alias disables the second attempt. These are HTTP operation timeouts, not a deadline for the entire poll. If both models fail the message stays queued. Pattern updates commit before the trace handler writes to SQLite.

## Process lifecycle

The single server process handles SIGTERM and SIGINT directly. It waits for scheduler shutdown, closes the trace handler and HTTP client, then exits without replaying the signal. A graceful exit emits shutdown_started and shutdown_complete. Failures use startup_failed, runtime_failed or shutdown_failed with the exception type, source file, function, line and errno when available. The JSON formatter omits raw exception messages and local variables.


## History retention

Daily maintenance removes statement file fingerprints and cleaned notices for completed items after 365 days. Routine request, retry and reminder audit entries for completed items expire after the same period. Validation history retains the first, latest and first externally verified samples per message plus the last 365 days. Financial decisions, edit history and import identities remain. Receipt files and product descriptions are never persisted.

## Worker recovery and monitoring

Run one replica with Recreate. A single writer handles decisions, statement actions, schedule creation, imports and clearing. Active jobs renew their SQLite leases every 30 seconds. A job left behind after a failed completion becomes reclaimable when its 120-second lease expires. A failed integrity check stops processing and fails readiness. After MAX_ATTEMPTS failed extraction attempts (default eight), inspect jobs with `python -m budget.jobs` in the processor container. Requeue a specific failed extraction with `python -m budget.jobs --retry ID`. Output contains hashed message references. Maintenance runs daily at 03:30 Phoenix time. No scheduled backups are created. If explicitly requested, use the SQLite backup API to export to private off-volume storage. Keep only the latest verified export. To restore, stop the worker, restore into a fresh directory without stale WAL files, run PRAGMA quick_check and verify the mode and item counts before starting one replica. Schema version 2 retains prior notices and rebuilds field scores.

The Service advertises the internal Prometheus endpoint to Alloy. Keep `/metrics`, `/healthz` and `/readyz` off public ingress. Run `python tools/monitoring.py` to regenerate dashboard and alert JSON. Set `GRAFANA_FOLDER_UID`, `GRAFANA_PROMETHEUS_UID` and `GRAFANA_LOKI_UID` for a dedicated folder and existing data sources. Run `python tools/provision.py` to render a local plan. To publish, set `GRAFANA_URL` and a separate restricted `GRAFANA_SERVICE_TOKEN` with dashboard and alert provisioning access, then run `python tools/provision.py --apply`. The command updates the processor dashboard and group, verifies both and leaves contact points and notification policy unchanged. Check routing for the service label `actual-budget-processor`. The unexpected-live alert intentionally assumes dry-run operation. Revisit it before an approved cutover.


### Deployment and verification

Build the UI with `cd frontend && npm ci --ignore-scripts && npm run build`. Run `PYTHONPATH=.:tests uv run --frozen --with playwright python tests/mobile_tally.py` from the repository root with Chromium, WebKit and OpenSSL installed. GitHub Actions tests both clients and publishes two GHCR images. Verify anonymous pulls and pin both digests before rollout.

For the first migration, back up the database and test the copy. Apply `deploy/frontend.yaml`. Stop the old processor and wait for its pod to exit before starting Tally. Never run two processors on this PVC. Preserve the original PVC and Kubernetes secrets. Apply the running overlay, then `review-ingress.yaml`. Check the login page, API authentication, dry-run mode, queue, data counts and polling. To roll back, stop Tally first, restore the prior ingress and restart the old deployment with the same PVC. The Tally session tables are additive. Only restore a snapshot if the database is damaged, after accounting for intervening transactions.

`LEGACY_REVIEW_URL` allows pending links from the prior host through the transition. Its GET pages redirect to Tally while old signed callbacks and already-open forms can finish. Retire that host and setting once outstanding links expire. `MESSAGE_ID_ORIGIN` preserves Gmail message deduplication across the rename.

Use `kubectl apply -k deploy/running` for the scheduled dry-run processor. The staging overlay disables workers. Both target the same workload, so applying staging stops scheduling. The running overlay sets SCHEDULER_REQUIRED=true so readiness fails if scheduling is disabled. Verify the effective configuration with

    kubectl -n automation get deployment tally-backend -o json | python tools/check_deployment.py running

Check scheduler_enabled, never_polled, approval_age_seconds, oldest_pending_notice_seconds, held_deposits and expired_schedules under the budget_processor_ prefix. The last successful poll timestamp starts at zero.

### Safety checks

Conflicting identifiers and ambiguous import results require review. Only verified held deposits tracked by the processor qualify for automatic clearing. A matching posting can resolve a pending review as a duplicate before delivery or a reminder. Earlier predictions are preserved. Schedule proposals use cleared transactions and preserve the monthly anchor. Expired single recommendations are marked expired. Grouped delivery reserves all versions before sending.

Identical receipt baskets for different transactions require distinct receipt numbers and explicit confirmation. Duplicate images and duplicate receipt identifiers remain blocked. Use explicit returns for credits.

## License

This project is licensed under the [MIT License](LICENSE).

### Versioned template checks

The existing reconciliation worker checks for parser and validation version changes on startup and after polling. It handles up to 50 older messages per pass. Update the bank and format entry in `budget/validation.py` when changing a parser, or increment POLICY for a shared scoring change. The worker uses saved observations, retrieving the original message through read-only Gmail access for affected model extractions when needed. A missing source or changed layout defers the check for a day. Replay makes no model calls, sends no messages and creates no import jobs.

The validation history records old and new results separately from predictions and reviewer decisions. Legacy records have only the available evidence, which can include earlier successful validation traces. Without evidence of a previous match, an amount discrepancy remains unresolved. A verified transaction that changes later is tracked separately by amount, split, category, payee or merchant. Ledger IDs, payees and categories in the comparison baseline are hashed. A changed amount alone does not identify who changed it. Source identity conflicts still require investigation.

Wells Fargo summaries require a known account binding and agreement on every row. Recognized card authorizations retain their embedded purchase date. Recognized MONEYLINE and PAYMENT entries use the posting date after reference and date checks. A known Chase autopay abbreviation can be normalized. Distinct import IDs still count as external conflicts.

The dashboard table lists confirmation counts and the leading discrepancy or adjustment for up to 64 local template slots. Overall counts include all templates. Summary activation also requires 25 transaction rows. Agreement measures fully aligned model observations with external evidence. It is not a migration readiness score. The offline comparison report includes original and current message validation totals, versions and ledger changes in the selected window.
