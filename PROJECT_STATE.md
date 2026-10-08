# PROJECT_STATE

## Current objective
- Restore project operation and reduce late daily sends. User confirms daily receipt; the immediate scope is access, current-state synchronization, scheduling safety, and the local backup trigger.

## Current status
- Cloud sending is active. Latest verified success: 2026-10-08 08:26 +08:00, 26 selected items. The recent seven daily success records contain six sends after 07:30.
- Local `main` was fast-forwarded by 212 commits to `39aacd9e8ff60a5ecf67cc3eb36bfbfba3a2b4d4`; upstream changes since the old checkout were only the two tracked state JSON files.
- Recovery implementation and runtime verification are complete. Workflow mutual exclusion and fresh branch checkout are deployed in commit `9f9b120`; the hardened backup script has passed native Windows PowerShell tests and the registered task has executed successfully.

## Completed — do not repeat
- News collection, relevance scoring, deduplication, translation, market/fund-flow modules, report rendering, SMTP sending, and run-state logging are connected in `src/main.py`.
- Workbench JSON export covers the guide, US/Korean markets, China AI50, A-share leaders, capital flow, policy/domestic/overseas news, catalysts, risks, sector map, technical radar, and sources.
- Scheduled workflow definitions include five daily send slots, same-day sent guard, failure alerts, and an independent health check.
- Windows task `YYY_AI_MorningBrief_BackupTrigger` is installed, enabled, and Ready. It runs daily at 07:10 as the current interactive user, uses absolute executable paths, ignores overlapping invocations, and catches up when available. LastTaskResult was verified as 0; next run is 2026-10-09 07:10 Beijing time.

## Key decisions
- User reports daily inbox receipt. Logged `finished_at` means the application completed the send flow, not a recipient inbox delivery receipt.
- Workbench section 09 (`report["stock_radar"]`) is explicitly not exported. Its relationship to the existing workbench `stocks` block requires a rendering/data-contract decision.
- Keep the 07:30 late-send threshold. Do not hide delays by widening it or disabling alerts.
- Scheduled and manual send runs must serialize without cancelling active sends. Explicitly checkout the current branch after acquiring the workflow lock, rather than the triggering event's old SHA.
- Default `gh` authentication is expired. GCM holds an existing valid credential for the same account; temporary process-only GH_TOKEN use restores repository operations without new secrets or plaintext storage. `gh auth login --with-token` rejects this credential for missing `read:org`; do not repeat that login or broaden scopes unnecessarily.

## Important files and artifacts
- `README.md`: project scope, operation, and scheduling design.
- `src/main.py`: main pipeline and send/export integration.
- `src/brief_export.py:502`: workbench sections and the explicit section 09 gap.
- `data/run_logs.json`: synchronized 120-record cloud snapshot, latest date 2026-10-08.
- `data/preview_daily_email.html`: old saved preview, data timestamp 2026-08-27 11:00 Beijing time; it is not today's report.
- `.github/workflows/daily-ai-news.yml`, `.github/workflows/delivery-health-check.yml`.
- `scripts/backup_trigger.ps1`: Windows backup trigger installation and operation, including GCM fallback, fail-closed log/status reads, and `-CheckOnly`.
- `tests/test_backup_trigger.ps1`: 12 isolated offline scenarios with safe temporary-directory cleanup.
- `codex/recovery-before-20261008`: local safety branch preserving the old checkout at d33911e.

## Verification evidence
- 2026-10-07 cloud job started at 08:05:28 and completed at 08:08:30 Beijing time; the newsletter step ended at 08:08:26. Delay preceded application startup; generation and sending took about three minutes.
- Deadline checks for 07:29 / 07:30 / 08:08 and missing-send behavior pass locally. Alert wording now distinguishes a missing send from a late send and does not promise arrival before 07:15.
- All 12 backup-script scenarios passed under Windows PowerShell 5.1. Native `-CheckOnly` correctly reported today's successful send and did not dispatch.
- The actual Windows scheduled task completed with result 0 and logged that today's newsletter was already sent, so no backup dispatch occurred.
- Controlled cloud dispatch run 37724509883 succeeded in 20 seconds and printed `Newsletter already sent on 2026-10-08; skipping (backup run).` No new generation or duplicate email occurred. Workbench JSON was unchanged; the skip record was persisted and then synchronized locally.

## External status and verified time
- Checked on 2026-10-08, Asia/Shanghai, through authenticated GitHub REST/CLI using the existing GCM credential.
- Both cloud workflows are active. Successful 2026-10-07 send run: https://github.com/863370612aigc-dev/YYY_AI_Morning_Brief/actions/runs/37550096795 . Its late-send health check ran at 19:01 Beijing time, explaining the alert time in the user's screenshot.
- Today's successful send run: https://github.com/863370612aigc-dev/YYY_AI_Morning_Brief/actions/runs/37707488943 . Later scheduled runs correctly skipped sending.
- Recovery verification run: https://github.com/863370612aigc-dev/YYY_AI_Morning_Brief/actions/runs/37724509883 . Verified on 2026-10-08 at approximately 11:51 Asia/Shanghai.
- Workbench repository default branch is `master`. Its current `docs/brief.json` date is 2026-10-08, generatedAt 08:23:21 +08:00, with 11 sections. JSON publication is verified; browser rendering was not checked.

## Blockers / user-owned actions
- The local 07:10 trigger depends on the computer being on, the user being logged in, network access, and the existing GCM credential remaining valid.
- Actual on-time behavior after restoration must be checked on the next morning; task installation alone cannot establish that outcome.

## Next action
- On 2026-10-09, verify the actual backup-task result and first successful send time against the unchanged 07:30 deadline. The user needs the computer on and logged in before 07:10 for the local path to be available.
- Keep section 09 export and workbench rendering changes as a separate future phase.
