# Plan

## What it is

A one-shot analysis tool: you give it call records, it shows you what they say, and you're done.

- **One call:** what happened, step by step. Who called, what rang, who answered, how long each part took, how it ended, how it sounded.
- **Many calls:** answered, missed and abandoned calls, busy hours, waiting times, talk time, top callers, worst-sounding calls.

## What it is not

- Not a store. Nothing is kept after the result is shown: no database, no accounts, no history.
- Not a collector. No scheduled jobs and no live connections to phone systems.
- Not a second CallOwl. Long-term history, trends and dashboards belong there.

## How it works

1. Upload a file or paste records.
2. CallMagpie recognises the format, or asks you to match the columns, with sample values next to each.
3. You confirm that the first few calls look right.
4. Read the result. Optionally download the report, the Open CDR JSON, or the column map to reuse next time.

## Phases

### 1. Analysis and command line
- Asterisk, FreePBX, FreeSWITCH, Cisco UCM and any CSV, from the converters already written for the Phone Call Records Analyser skill.
- The report for many calls, and the step-by-step view for one call.
- Open CDR JSON output that passes the published schema.

### 2. Web page
- The four steps above, on one page, in one container.

### 3. More formats
- Microsoft Teams, Zoom Phone and Genesys Cloud CX exports, Avaya Aura's fixed-width files, and JSON copied from a vendor API.
- Each is tested with a real or vendor-published sample before it is listed as supported.

## Ground rules

- Python standard library for the analysis. The web page may use one small framework.
- Uploads are processed in memory, never written to disk or logged, and never sent anywhere.
- The web page listens on this computer only by default, as it has no login.
- Estimates and missing data are always labelled.
- Made-up names and numbers only in tests, samples and screenshots.

## Open decisions

1. Name: CallMagpie is a working name.
2. Licence, if it ever becomes public.
