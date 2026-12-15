"""The steps of the assistant's graph, one module each.

Every node is `async def <node>(state, run, step) -> StateUpdate`: it reads the run's state,
records its model calls in `step` (a `StepRecord`), and returns only the fields it changes; the
runtime applies the update and checkpoints it.
"""
