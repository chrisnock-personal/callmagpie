# Plan

## What it is for

Every phone system writes call records differently. CallMagpie reads them, shows a person how it understood them, and produces one standard format: Open CDR.

It works on its own (file in, report out) and as the way into our other tools.

## Where it fits

| Tool | Job |
|---|---|
| Open CDR | The record format |
| **CallMagpie** | Gets records out of phone systems and converts them |
| CallOwl | Stores records; history, trends, dashboards, users |
| CallNest | Recordings, linked to their call records |
| Phone Call Records Analyser (Agensi skill) | The simple offline version: one file, one report |

**Rule: CallMagpie does not build a second CallOwl.** It keeps its settings, column maps and how far each source has been read. Long-term call history and dashboards stay in CallOwl.

## Phases

Each phase is usable by itself.

### 1. Files
- Upload an export: Asterisk, FreePBX, FreeSWITCH, Cisco UCM, or any CSV.
- Match the columns on screen, with sample values, and confirm before anything is converted. Save the map for next time.
- See the report; download the report or Open CDR JSON.
- Starts from the converters already written and tested for the skill.

**Done when:** every sample file gives the same figures as the skill, and the output passes the Open CDR schema.

### 2. CallOwl
- Send converted records to CallOwl's ingest API.
- Sending the same file twice must not create duplicates. Rejected records are listed with the reason.

**Done when:** a converted file shows the right calls and totals in a real CallOwl.

### 3. More exports
- Microsoft Teams, Zoom Phone and Genesys Cloud CX CSV exports, with ready-made maps.
- Avaya Aura: a reader for its fixed-width layouts, set per site.

**Done when:** each one is tested with a real or vendor-published sample. No sample, no claim of support.

### 4. Live connections
- Scheduled collection from the Zoom, Teams, Genesys Cloud and Avaya Infinity APIs, one connector at a time.
- Sign-in details are stored encrypted, and connections only ever read.

**Done when:** each connector has run against a real account, including a restart part-way with no gaps or duplicates.

## Proposed build

- Python, with the converters as a plain library and a small web page and command line on top.
- One container, SQLite for settings. A login from the first version.
- Made-up numbers only in tests and screenshots: call records are personal data.

## Needs finding out

- Exactly which fields each vendor export and API gives, read from the official documentation.
- Which vendor accounts or sample exports we can get. This decides the order of phases 3 and 4.
- Whether the converters' output already passes CallOwl's validation.

## Open decisions

1. Name: CallMagpie is a working name.
2. Licence, if it ever becomes public. The sibling apps use PolyForm Noncommercial 1.0.0.
3. Which system gets the first live connection.
