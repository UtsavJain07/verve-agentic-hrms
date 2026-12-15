"""Faults injected into runs: crashes and slow steps, from `AGENT_FAULTS` (dev and test only).

The settings parse the variable at startup; the types live in `verve.core.agent_faults`, below
the tools that act out a crash after an action's commit, and are named here for the copilot.
"""

from verve.core.agent_faults import (
    NO_AGENT_FAULTS,
    AgentFault,
    AgentFaultKind,
    AgentFaults,
    SimulatedCrash,
    parse_agent_faults,
)

__all__ = [
    "NO_AGENT_FAULTS",
    "AgentFault",
    "AgentFaultKind",
    "AgentFaults",
    "SimulatedCrash",
    "parse_agent_faults",
]
