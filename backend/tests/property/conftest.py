"""Hypothesis profiles: the quick default, and `gate`, a thousand examples per property.

Choose one with `HYPOTHESIS_PROFILE`, as the release gate does:
`HYPOTHESIS_PROFILE=gate uv run pytest backend/tests/property/test_ledger_properties.py`.
"""

import os

from hypothesis import settings

# No deadline: a thousand stateful runs on a busy machine are slow, not wrong.
settings.register_profile("gate", max_examples=1000, deadline=None)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "default"))
