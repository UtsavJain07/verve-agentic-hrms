"""`AGENT_FAULTS`: the faults a test or a developer injects into the assistant's runs."""

import re

import pytest

from verve.core.agent_faults import (
    MAX_DELAY_SECONDS,
    NO_AGENT_FAULTS,
    AgentFault,
    AgentFaultKind,
    AgentFaults,
    SimulatedCrash,
    parse_agent_faults,
)


@pytest.mark.parametrize("text", [None, "", "  ", ";", " ; ;"])
def test_no_setting_means_no_fault(text: str | None) -> None:
    faults = parse_agent_faults(text)

    assert faults == NO_AGENT_FAULTS
    assert not faults
    assert not faults.crashes_after_commit("approve_leave")
    assert not faults.crashes_in("route")
    assert faults.delay_in("route") == 0.0


def test_every_kind_is_read_in_the_settings_order() -> None:
    faults = parse_agent_faults(
        " slow_node:specialist:1.5 ; crash_in_node:synthesize;crash_after_commit:approve_leave "
    )

    assert faults.items == (
        AgentFault(AgentFaultKind.SLOW_NODE, "specialist", 1.5),
        AgentFault(AgentFaultKind.CRASH_IN_NODE, "synthesize"),
        AgentFault(AgentFaultKind.CRASH_AFTER_COMMIT, "approve_leave"),
    )
    assert faults


def test_a_crash_after_commit_without_a_tool_hits_every_tool() -> None:
    every = parse_agent_faults("crash_after_commit")
    one = parse_agent_faults("crash_after_commit:approve_leave")

    assert every.crashes_after_commit("approve_leave")
    assert every.crashes_after_commit("reject_leave")
    assert one.crashes_after_commit("approve_leave")
    assert not one.crashes_after_commit("reject_leave")


def test_node_faults_hit_their_node_only() -> None:
    faults = parse_agent_faults("crash_in_node:plan;slow_node:route:2")

    assert faults.crashes_in("plan")
    assert not faults.crashes_in("route")
    assert faults.delay_in("route") == 2.0
    assert faults.delay_in("plan") == 0.0
    assert not faults.crashes_after_commit("approve_leave")


def test_the_longest_delay_is_allowed() -> None:
    faults = parse_agent_faults(f"slow_node:route:{MAX_DELAY_SECONDS:g}")

    assert faults.delay_in("route") == MAX_DELAY_SECONDS


@pytest.mark.parametrize(
    ("item", "message"),
    [
        ("crash", "is not crash_after_commit[:tool], crash_in_node:<node> or slow_node"),
        ("CRASH_IN_NODE:route", "is not crash_after_commit[:tool]"),
        ("crash_after_commit:approve_leave:now", "is not crash_after_commit[:tool]."),
        ("crash_in_node", "is not crash_in_node:<node>."),
        ("crash_in_node:route:plan", "is not crash_in_node:<node>."),
        ("slow_node:route", "is not slow_node:<node>:<seconds>."),
        ("slow_node:route:0", "needs a number of seconds above 0 and at most 600"),
        ("slow_node:route:-1", "needs a number of seconds above 0"),
        ("slow_node:route:601", "at most 600"),
        ("slow_node:route:soon", "needs a number of seconds"),
        ("slow_node:route:nan", "needs a number of seconds"),
        ("slow_node:route:inf", "needs a number of seconds"),
        ("crash_in_node:Route", "names 'Route', which is not a step or tool name"),
        ("crash_in_node:r", "names 'r', which is not a step or tool name"),
        ("crash_after_commit:approve-leave", "names 'approve-leave'"),
    ],
)
def test_items_outside_the_grammar_are_refused_quoting_the_item(item: str, message: str) -> None:
    with pytest.raises(ValueError, match=re.escape(message)) as excinfo:
        parse_agent_faults(f"crash_in_node:plan;{item}")

    assert repr(item) in str(excinfo.value)


@pytest.mark.parametrize(
    "text",
    [
        "crash_in_node:plan;crash_in_node:plan",
        "slow_node:route:1;slow_node:route:2",
        "crash_after_commit;crash_after_commit",
    ],
)
def test_a_fault_listed_twice_is_refused(text: str) -> None:
    with pytest.raises(ValueError, match="is listed twice"):
        parse_agent_faults(text)


def test_one_step_may_have_faults_of_different_kinds() -> None:
    faults = parse_agent_faults("slow_node:plan:1;crash_in_node:plan")

    assert faults.crashes_in("plan")
    assert faults.delay_in("plan") == 1.0


def test_faults_are_frozen_values() -> None:
    assert parse_agent_faults("crash_in_node:plan") == AgentFaults(
        (AgentFault(AgentFaultKind.CRASH_IN_NODE, "plan"),)
    )
    assert hash(parse_agent_faults("crash_in_node:plan")) == hash(
        parse_agent_faults(" crash_in_node:plan ")
    )


def test_a_simulated_crash_passes_every_exception_handler() -> None:
    # Like a killed process, the crash must not be recorded as an ordinary failure.
    assert issubclass(SimulatedCrash, BaseException)
    assert not issubclass(SimulatedCrash, Exception)
