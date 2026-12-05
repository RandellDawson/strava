# Fitness analysis downloader

Run from the repository root:

    npm run cli -- fitness-download --from 2026-11-04 --through 2026-12-04
    npm run cli -- fitness-download --month 2026-11
    npm run cli -- fitness-download --days 31

Dates are inclusive; the default trailing window uses America/Denver for today.
Activity filtering uses Strava's recorded local date. All activity summaries
include an extra 28 days for training load. Run, TrailRun and VirtualRun
activities in the requested window receive details and streams.

Data is private under ~/strava-fitness-analysis/data, never in the repository.
The summaries, details, streams and ranges directories contain JSON files.
Range manifests are written after successful completion. Summary listings
are fetched again each run; existing details and streams are reused.
Use --refresh to fetch details and streams again after edits.
Run only one downloader at a time. If interrupted or rate limited, rerun the
same command after the limit resets. Completed files are reused unless
--refresh is specified. HTTP 5xx responses receive limited retries.
Other API errors stop the download rather than silently omitting activities.
Missing streams may be absent from successful Strava responses.
The shared OAuth credentials must have sufficient activity read scope.
No GPS stream is explicitly requested, but summaries and details can include
location information. Protect all files and backups. No activity is modified.

The analysis and reporting commands will be added separately.
