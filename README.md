# CallMagpie

A one-shot call record analyser. Give it one call record or a whole export from a phone system, and read the result.

**Status: the web page and the command line work.** More phone systems are next, see [PLAN.md](./PLAN.md).

```text
call record(s)  --->  match columns, confirm  --->  read the result
```

Nothing is kept: no database, no accounts, no history, no network calls. To store calls and follow trends, export the result as [Open CDR](https://github.com/chrisnock-personal/open-cdr-project) and load it into a tool that reads it.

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
| Asterisk | `Master.csv` (`cdr_csv`), with `--queue-log` for exact queue waits | yes |
| FreePBX, or any Asterisk CDR table | the `cdr` table exported with its header row | yes |
| FreeSWITCH | `Master.csv` (`mod_cdr_csv`) | yes with the default fields, else add `--columns` |
| Cisco Unified CM | CDR file, with `--cmr` for call quality | yes |
| Anything else | CSV with a header row | no: describe the columns with `--map` |

A file is recognised only when its contents fully match. If not, CallMagpie says what it saw and stops; it does not guess. `--format` sets the phone system by hand.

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

The tests compare every sample with the answers of the Phone Call Records Analyser skill, stored in `tests/expected/`, and check the Open CDR output against `tests/schema/cdr-schema.yaml`, a copy of the schema from [open-cdr-project](https://github.com/chrisnock-personal/open-cdr-project) at commit `48c033a`. `tools/compare_with_skill.py` runs the comparison against the skill itself. All names and numbers in the samples are made up.

## Licence

MIT, see [LICENSE](./LICENSE).
