# Evaluation reports

Each folder here holds one evaluation run, written by `verve-eval`: `summary.json`, `results.jsonl`
and `report.md`. `make verify-report` checks a run against the revision it names, and
`make verify-reports` checks every run in this folder.

The API image carries this folder, and the stack's migrate step loads each run into the Quality
pages (`verve evals load /app/evals/reports --if-changed`, which skips a run already loaded).
Files beside the run folders, such as this one, are not runs and are left alone.
