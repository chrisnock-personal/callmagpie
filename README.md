# CallMagpie

Collects call records from any phone system, turns them into [Open CDR](https://github.com/chrisnock-personal/open-cdr-project), and reports on them or passes them to CallOwl.

**Status: planning.** There is no code yet. See [PLAN.md](./PLAN.md).

```text
Phone systems                  CallMagpie                        Results
CSV and log files      --->    read, match columns,     --->     report (works on its own)
vendor APIs            --->    confirm, convert, check  --->     Open CDR JSON
                                                        --->     CallOwl (history, dashboards)
```
