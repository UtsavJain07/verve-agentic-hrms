"""Vera, the assistant: checked, cited answers, and changes proposed for the asker to approve.

A graph of steps answers with sentences that each pass their checks, and proposes changes that
the asker approves before anything is executed.

`state` is what a run knows, `graph` the steps, `runtime` what runs them, `runs` the queue and
the executor, `events` and `stream` what a page watches, `actions` the proposals and their
decisions, `threads` the conversations, `inspector` the record of a run, and `router` the routes.
"""
