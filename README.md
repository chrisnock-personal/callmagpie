# CallMagpie

**A one-shot call record analyser. Give it one call, or a whole export from a phone system, and read what happened. Nothing is kept.**

![The CallMagpie start page: drop a call records file or paste rows](docs/images/01-start.png)

Phone systems can export their call records, but the files are hard to read. One call can be spread over several rows, the columns differ from system to system, and "answered" may only mean that a menu picked up. CallMagpie puts the rows back together into calls, says how each one ended, and shows its working.

## What it answers

| Question | What you get |
|---|---|
| **How did we do?** | Incoming calls answered, given up or rung out, typical time to answer and talk time, busy hours, who answered and top callers |
| **Where is the trouble?** | Results by number dialled, queue and trunk (the line the call came in on), where the export names them |
| **Who never got through?** | Callers who went unanswered and after that neither got through nor were phoned, with CSV export |
| **Did we miss calls while open?** | Missed incoming calls split into in and out of opening hours |
| **Is it getting better?** | Two periods side by side: missed calls, answer rate, waits and sound score |
| **What happened on this call?** | One call step by step, from the first ring to the hang-up |

- **Phone systems:** Asterisk, FreePBX, FreeSWITCH and Cisco Unified CM files are recognised from their contents. Any other CSV works once you match its columns.
- **Two ways to use it:** a web page on your own computer, or the command line.
- **Take it with you:** a printable report, JSON, or [Open CDR](https://github.com/chrisnock-personal/open-cdr-project) records.
- **Private:** no database, accounts or history, and no calls to other services.
- **Honest about gaps:** estimates are labelled and missing data is named. It does not guess a file's format.

**Status:** the web page and the command line work. More phone systems are next, see [PLAN.md](./PLAN.md).

## Screenshots

All names and numbers shown are made up.

**Match the columns** of an unknown file. The guesses to check are marked.

![Matching the columns of an unknown CSV](docs/images/02-match-columns.png)

**The report** for a whole export.

![The report: how calls ended, busy hours and missed calls in and out of hours](docs/images/03-report.png)

**One call**, step by step.

![One call where the caller gave up waiting](docs/images/04-call-step.png)

**Missed calls in and out of opening hours.**

![Missed calls split into in hours and out of hours](docs/images/05-opening-hours.png)

**Missed callers with no later call.**

![List of callers who were missed and never called back, with CSV export](docs/images/06-missed-callers.png)

**Two periods compared.**

![What changed between two periods: missed calls, answer rate, waits and sound score](docs/images/07-compare.png)

**On a phone.**

<img src="docs/images/08-report-phone.png" width="300" alt="The report on a phone">

**The dark theme.**

<img src="docs/images/09-report-dark.png" width="420" alt="The report in the dark theme"> <img src="docs/images/10-compare-dark.png" width="420" alt="Comparing two periods in the dark theme">

## Install

Python 3.10 or newer, nothing else.

```sh
git clone https://github.com/chrisnock-personal/callmagpie.git
cd callmagpie
python3 -m venv .venv && .venv/bin/pip install .
.venv/bin/callmagpie-web        # the web page, at http://localhost:8321
```

Without installing: `python3 -m callmagpie.web` or `python3 -m callmagpie FILE` from the project folder. On Windows, named zones such as `Europe/London` also need `pip install tzdata`; offsets such as `+01:00` do not.

## The web page

1. Add a file of up to 10 MB, or paste records.
2. Match the columns, if the format is not known. CallMagpie fills in its best guesses and marks the ones to check.
3. Confirm the first few calls, the time zone and the settings.
4. Read the result. Click a call to see it step by step.

**Compare two periods** (on the first screen): add two exports and see what changed in missed calls, answer rate, waits and sound score, with per-day figures when the periods differ in length. Up to 10 MB together. A figure a file cannot give reads "not known".

Give **opening hours** on the check step, such as `Mon-Fri 08:00-18:00; Sat 09:00-12:00`, and the result splits missed incoming calls in and out of hours, by day too. Days you do not name are closed, and an end before the start runs past midnight. The hours are read in the time zone of the report.

A **Zoom Meetings** export (the dashboard meetings list plus participants pages) opens a meetings summary, never a call result: meetings, total meeting time, people per meeting, recordings and video, so no meeting is counted as answered or missed. Zoom's dashboard API needs a Business plan or higher; each request covers one month, within the last six months. Both lists are paged with `next_page_token`, so add the remaining pages if a page says there are more; the summary covers the pages in the file and says when a page had more.

The result lists **missed callers never called back**: callers who went unanswered and after that neither got through nor were phoned (any outgoing call counts). Numbers are matched on their last 9 digits, so `+44 7700 900123` and `07700 900123` are one number. Calls after the end of the file are not seen. You can show the last 7 days of the file or all of it, and export the list as CSV.

You can download the report (one page that prints well), the Open CDR JSON and, for your own CSV, the column map to load next time.

In a container:

```sh
podman build -t callmagpie .
podman run --rm --read-only -p 127.0.0.1:8321:8321 callmagpie
```

- **There is no login**, so the page listens on this computer only. Keep the `127.0.0.1:` in the container command. Opened under another name, the page refuses to answer; `--allow-host NAME` adds one.
- **On another machine in your own network**, publish the port to the network and name the address you open it by, then open the port in that machine's firewall. Anyone who can reach it can use it, so only do this on a network you trust:

  ```sh
  podman run -d --read-only -p 8321:8321 callmagpie python -m callmagpie.web --host 0.0.0.0 --allow-host 192.0.2.10
  sudo firewall-cmd --permanent --add-port=8321/tcp && sudo firewall-cmd --reload   # Fedora
  ```
- **Nothing is kept on the server.** The browser holds the file and sends it again for each step. The server reads it in memory, and writes nothing to disk or to a log.
- **Text in a file is shown as text**, never run as page code.
- **Near the limit**, a step takes up to about 10 s and 0.7 GB of memory (76,000 rows). Files are read one at a time.

## The command line

```sh
callmagpie Master.csv --tz Europe/London                       # many calls: the report
callmagpie Master.csv --tz Europe/London --list                # the calls and their ids
callmagpie Master.csv --tz Europe/London --call 1784019900.11  # one call, step by step
callmagpie - --tz Europe/London                                # paste records, then Ctrl-D
callmagpie Master.csv --mask                                   # hide outside numbers
callmagpie november.csv --compare december.csv                 # what changed between two periods
callmagpie Master.csv --tz Europe/London --open-hours "Mon-Fri 09:00-17:30"   # missed calls in and out of hours
callmagpie Master.csv --json -o report.json                    # the report as JSON
callmagpie Master.csv --open-cdr calls.json                    # also write all calls as Open CDR
```

A file that holds one call opens the step-by-step view by itself. `callmagpie --help` lists every option.

Give `--tz` the phone system's own zone. Times without an offset are read in that zone, and hours are shown in it. Without it they are taken as UTC, with a warning.

## Files it knows

| Phone system | File | Recognised by itself |
|---|---|---|
| Asterisk | `Master.csv` (`cdr_csv`), with `--queue-log` for exact queue waits. Also files written with `newcdrcolumns=yes` (21 columns: the extra `peeraccount`, `linkedid` and `sequence`); rows with the same `linkedid` are one call | yes |
| FreePBX, or any Asterisk CDR table | the `cdr` table exported with its header row | yes |
| FreeSWITCH | `Master.csv` (`mod_cdr_csv`); `mod_cdr_sqlite` reads `account_code` as the account code | yes with the default fields, else add `--columns` |
| Cisco Unified CM | CDR file, with `--cmr` for call quality. An unanswered call to a hunt pilot (pattern usage 7, no `huntPilotDN`) takes the number called as its queue. Analog gateway ports (`AN` + hex) are phones, not trunks. Several CMR rows for one call leg (one per hold or resume) are combined: the worst MOS, loss, jitter and latency are kept, concealed seconds are added, and the higher concealment ratio is kept; this combining rule is a design choice | yes |
| Microsoft Teams | Call records from Microsoft Graph (`callRecords`, JSON) | yes; tested with made-up samples only. Caller and called are filled only where an endpoint carries a phone number in E.164 form (`+` and digits), read from the `phone` identity (`id` or `phone.id`) in `associatedIdentity` or `identity`; a user GUID is never taken as a number. Otherwise they stay blank. PSTN and Direct Routing logs are not read |
| Genesys Cloud CX | Conversation details from the analytics API (JSON: query response, jobs result, or one conversation) | yes; tested with made-up samples built to the documented field names only. Voice sessions are read; chat, email and messaging are skipped and counted. Calls take their state from talk segments only; a call is answered only when an `agent` or `user` participant has an interact segment, so a customer alone, or a voicemail interact, is not an answer. `disconnectType` is not interpreted |
| Webex Calling | Detailed call history from `/v1/cdr_feed` or `/v1/cdr_stream` (JSON `items`) | yes; tested with made-up samples built to the documented field names only. Records with the same Correlation ID count as one call. Answered only when an answer time is present; `Call outcome` is not read as the answer. A `Call type` of `SIP_ENTERPRISE` is read as internal: this comes from community reports, not an official definition, so check it on your own tenant. An answer by an `AutomatedAttendantVideo` user (an auto attendant) is a menu answer, not a person |
| Zoom Phone | Call history JSON: the list (`call_history` or `call_logs`), call detail with `call_path` or `call_elements`, or the per-user list (`call_elements`) | yes; tested with made-up samples only. A call seen only in the list gets one summary row and a warning that its legs are missing. Each per-user list element of a call is its own row |
| Zoom Meetings | Dashboard meetings list (`/metrics/meetings`, JSON `meetings`) and participants pages (JSON `participants` with `meeting_number`). Needs a Zoom Business plan or higher; one month per request, and the last six months only | yes, in the command line and the web page; tested with made-up samples only. Shown as a summary (meetings, total time, people per meeting, recordings, video), never as calls: no meeting is counted as answered or missed. Participants link to their meeting by its numeric id. Both lists are paged with `next_page_token`: add every page, as a missing page is named in the warnings |
| Avaya Aura Communication Manager | Call detail records, unformatted fixed-width layout (CM 4.0 and later) | yes for the unformatted layout only; tested with made-up records laid out by the documented columns. The records have no date: add a line `date YYYY-MM-DD` above them. No answer time in this layout, so no call is marked answered. Condition codes give the direction (`0` internal; `9` and `J` inbound; `A`, `B`, `K`, `M` and `7` outbound; `7` is inferred from the documentation, not stated in it); other codes are left blank, not guessed. A duration of `9999` marks a call in progress during a time change: its start is left blank and a warning is shown. Expanded and customized layouts are not read yet |
| Anything else | CSV with a header row | no: describe the columns with `--map` |

A file is recognised only when its contents fully match. If not, CallMagpie says what it saw and stops; it does not guess. `--format` sets the phone system by hand.

### FreeSWITCH queue fields

The default `example` template of `mod_cdr_csv` has no queue fields. Without them, a call that waited in a queue cannot say which agent answered it or why the queue let it go, so queue figures are missing. To get them, add these fields to the template after the 16 default fields, in this order, and pass the full list with `--columns`:

| Field | What it gives |
|---|---|
| `cc_queue` | the queue the call went through |
| `cc_agent` | the agent who answered (for example `1000@default`) |
| `cc_queue_joined_epoch` | when the call joined the queue |
| `cc_queue_answered_epoch` | when an agent answered |
| `cc_cancel_reason` | why the queue let go: `TIMEOUT`, `NO_AGENT_TIMEOUT`, `BREAK_OUT`, `EXIT_WITH_KEY` |
| `read_rate`, `write_rate` | the sample rates of the audio |

```sh
callmagpie Master.csv --columns caller_id_name,caller_id_number,destination_number,context,start_stamp,answer_stamp,end_stamp,duration,billsec,hangup_cause,uuid,bleg_uuid,accountcode,read_codec,write_codec,cc_queue,cc_agent,cc_queue_joined_epoch,cc_queue_answered_epoch,cc_cancel_reason,read_rate,write_rate --preview
```

The field names above come from CallMagpie's reader. The template line must write the same fields in the same order as `--columns`; check with `--preview` before trusting the figures.

### Another CSV

```sh
callmagpie examples/generic-export.csv --map examples/generic-map.json --tz -05:00 --preview
```

The map says which column holds which field; [`examples/generic-map.json`](./examples/generic-map.json) shows one. A map saved from the web page works too. Single fields also work: `--map start=Started --map caller=From`. `--preview` shows each match with sample values, how outcome words are read, the columns that are not used, and the first few calls. Check it before you rely on the figures.

## What to know about the result

- **Estimates are labelled**, and missing data is named. Where the export does not say when a person answered, the result says so.
- **Warnings** go to the error output, and into the JSON.
- **Masking** (`--mask`) hides all but the last 3 digits of outside numbers, and outside callers' names. Extensions and staff names stay visible. Numbers of 2 to 5 digits count as inside; change that with `--internal`. Open CDR output holds full numbers, so it cannot be combined with `--mask`.
- **Files** are written only where you name one with `-o` or `--open-cdr`, never over an input file. An existing output file is replaced.
- **Exit codes:** 0 result shown, 1 no calls found, 2 bad input or option.
- The whole file is read into memory. A 31 MB file with 218,100 calls took 24 s and 1.5 GB of memory. The command line has no size limit.

## Development

```sh
.venv/bin/pip install -e '.[dev]'
.venv/bin/playwright install chromium   # once, for the browser tests
.venv/bin/pytest
```

`tests/test_browser.py` opens the web page in Chromium. Without a browser it fails; it is not skipped.

The tests compare every sample with the answers of the Phone Call Records Analyser skill, stored in `tests/expected/`, and check the Open CDR output against `tests/schema/cdr-schema.yaml`, a copy of the schema from [open-cdr-project](https://github.com/chrisnock-personal/open-cdr-project) at commit `806565c`. `tools/compare_with_skill.py` runs the comparison against the skill itself. All names and numbers in the samples are made up.

## Licence

MIT, see [LICENSE](./LICENSE).
