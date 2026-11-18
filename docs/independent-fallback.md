# Independent morning fallback (2026-11-17)

## Why this exists
On 2026-11-17 the first newsletter Actions run was created at 11:07 Beijing and completed around 11:12. No usual 07:10 workflow_dispatch run appeared. Earlier days had 07:10 dispatches. Changing GitHub cron alone cannot fix a missing/delayed cron event. The desktop is currently offline; its historical Task Scheduler/backup_trigger.log cause is not yet verified.

The independent scheduler must run outside GitHub schedule and outside the user's desktop. It updates one request file through the existing GitHub connection. This still depends on GitHub push processing and Actions runners and does not guarantee an exact delivery time.

## Trigger contract
Repository: 863370612aigc-dev/YYY_AI_Morning_Brief
Branch: main
Path: data/dispatch_request.json

1. Determine today's date in Asia/Shanghai.
2. Read the current data/run_logs.json. If any entry for today has email_sent=true and dry_run != true, stop. The record is SMTP/process success, not proof of inbox receipt.
3. Read current runs for daily-ai-news.yml. If any relevant non-completed run is queued, in_progress, waiting, requested, or pending, do not enqueue another or cancel it. Unknown/error/ambiguous status: stop and investigate.
4. If no success and no active run, inspect today's failed/timeout runs before retry. Do not automatically retry a run with uncertain delivery (see below).
5. Fetch data/dispatch_request.json at main to obtain its current blob SHA. Update that exact file on main using compare-and-swap with:
   {"report_date":"YYYY-MM-DD","action":"send_if_missing","requested_at":"current ISO timestamp","reason":"independent morning fallback"}
   Use a normal commit message WITHOUT [skip ci] or similar. Never set force_refresh or send-test.
6. Verify that a new push run for the returned commit appears. Poll once after a short wait, then inspect rather than writing repeated requests if the accepted commit has no run.
7. Follow the run to completion and read fresh delivery state. A completed green workflow alone is not proof of a send; the dated gate or sent_on can intentionally skip.
8. On a content SHA conflict, re-read delivery/runs before retrying the write.

Recommended scheduler checkpoints: 05:55 initial check; 06:10 and 06:25 follow-up checks in Beijing. Only the coordinating scheduler should submit requests. Stop writing after today's successful record; report to the owner only when an exception warrants it. Never resend to a client merely to test the trigger.

## Safety and retry boundaries
- Only this path on main triggers the workflow. Code changes, ordinary state persistence, and README changes do not.
- A push request with a stale date, invalid JSON, wrong action, or missing file skips the newsletter step. Its date is checked after checkout, at execution time, preventing a delayed prior-day request from sending the next day's report.
- Scheduled and manual runs retain their old behavior.
- All production paths share daily-ai-news-${{ github.ref }} and cancel-in-progress=false. Checkout uses the latest branch so a waiting run sees the previous run's saved success. Do not cancel an active send to improve timing.
- Normal main execution skips before collection if sent_on(today) is true. A test message has separate receipts. Only full SMTP acceptance of the newsletter records daily success.
- After partial acceptance the next run sends only to addresses with a definite rejection or no previous attempt. Addresses with an uncertain receipt are held for manual verification for the report date, including on force_refresh. After a complete delivery force_refresh explicitly starts a new copy. The fallback must always use the normal run.
- The current implementation is not transactional exactly-once delivery. SMTP may accept a message before a timeout, process crash, or failed state persistence. A failed run with "Email sent", uncertain SMTP response, interrupted send step, or unsuccessful Persist run state requires checking Gmail/available receipts and logs before another request. Do not treat missing run_logs success as conclusive non-delivery after such failures.
- A definite pre-send failure can be retried after it completes, provided the latest state still has no success and no other active run.
- Do not enqueue repeated runs behind a stuck job. If no completion within roughly 15 minutes, investigate and notify the owner; do not auto-cancel, bypass the lock, or force-refresh.
- Existing GitHub scheduled runs remain enabled. Their historic automatic retry behavior is unchanged.
- Cloud CLI is not authenticated and the desktop was unavailable when this change was made. This trigger uses the existing connector and does not require copying tokens or changing security settings.

## Verification
Run: python tests/test_delivery_safety.py -v (requires PyYAML).
Six offline tests cover successful-send skip before collection, dry-run no-send, a mocked send followed by retry, definite mocked failure followed by retry, workflow path/concurrency/latest-checkout configuration, and dated trigger validation.
Tests load local function definitions only and replace every external collection/export/send dependency with mocks. No actual SMTP, collection, workflow dispatch, or client mail occurs.
Production push-to-run delivery has deliberately not been end-to-end tested. The initialized request is inactive (old date, action disabled). First real scheduled use must be observed.
