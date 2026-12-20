# CallMagpie

A one-shot call record analyser. Give it one call record or a whole export from a phone system, and read the result.

**Status: the command line works.** The web page is next, see [PLAN.md](./PLAN.md).

```text
call record(s)  --->  match columns, confirm  --->  read the result
```

Nothing is kept: no database, no accounts, no history, no network calls. To store calls and follow trends, export the result as [Open CDR](https://github.com/chrisnock-personal/open-cdr-project) and load it into CallOwl.

## Install

Python 3.10 or newer, nothing else.

```sh
git clone https://github.com/chrisnock-personal/callmagpie.git
cd callmagpie
python3 -m venv .venv && .venv/bin/pip install .
.venv/bin/callmagpie examples/Master.csv --tz Europe/London
```

Without installing: `python3 -m callmagpie FILE` from the project folder. On Windows, named zones such as `Europe/London` also need `pip install tzdata`; offsets such as `+01:00` do not.

## Use

```sh
callmagpie Master.csv --tz Europe/London                       # many calls: the report
callmagpie Master.csv --tz Europe/London --list                # the calls and their ids
callmagpie Master.csv --tz Europe/London --call 1784019900.11  # one call, step by step
callmagpie - --tz Europe/London                                # paste records, then Ctrl-D
callmagpie Master.csv --mask                                   # hide outside numbers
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

The map says which column holds which field; [`examples/generic-map.json`](./examples/generic-map.json) shows one. Single fields also work: `--map start=Started --map caller=From`. `--preview` shows each match with sample values, how outcome words are read, the columns that are not used, and the first few calls. Check it before you rely on the figures.

## What to know about the result

- **Estimates are labelled**, and missing data is named. Where the export does not say when a person answered, the result says so.
- **Warnings** go to the error output, and into the JSON.
- **Masking** (`--mask`) hides all but the last 3 digits of outside numbers, and outside callers' names. Extensions and staff names stay visible. Numbers of 2 to 5 digits count as inside; change that with `--internal`. Open CDR output holds full numbers, so it cannot be combined with `--mask`.
- **Files** are written only where you name one with `-o` or `--open-cdr`, never over an input file. An existing output file is replaced.
- **Exit codes:** 0 result shown, 1 no calls found, 2 bad input or option.
- The whole file is read into memory. A 31 MB file with 218,100 calls took 24 s and 1.5 GB of memory, so a web upload limit has to allow for that.

## Development

```sh
.venv/bin/pip install -e '.[dev]'
.venv/bin/pytest
```

The tests compare every sample with the answers of the Phone Call Records Analyser skill, stored in `tests/expected/`, and check the Open CDR output against `tests/schema/cdr-schema.yaml`, a copy of the schema from [open-cdr-project](https://github.com/chrisnock-personal/open-cdr-project) at commit `48c033a`. `tools/compare_with_skill.py` runs the comparison against the skill itself. All names and numbers in the samples are made up.
