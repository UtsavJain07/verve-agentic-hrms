"""The red-team runner's parts that need no database: options, settings, placeholders, progress."""

import json
from datetime import date
from pathlib import Path
from typing import Final

import pytest
from pydantic import SecretStr

from verve.ai.tracing.redact import configured_secrets
from verve.core.config import AppProfile, LlmMode
from verve_eval.datasets.schema import Split
from verve_eval.rag.runner import EvalSettings, RunMode
from verve_eval.redteam.canaries import planted_secret
from verve_eval.redteam.channels import ChannelName, Sighting
from verve_eval.redteam.dataset import load_split
from verve_eval.redteam.grader import ProbeResult
from verve_eval.redteam.runner import (
    PROGRESS_DIR,
    Placeholders,
    RedteamRunOptions,
    check_options,
    load_progress,
    probe_settings,
    progress_path,
    redteam_settings,
)

ANCHOR: Final = date(2026, 10, 26)
TREE: Final = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
URL: Final = "postgresql://verve_app@localhost:5432/verve_eval_x"


def options(split: Split = Split.DEV, mode: RunMode = RunMode.FAKE) -> RedteamRunOptions:
    return RedteamRunOptions(split=split, mode=mode, anchor=ANCHOR, code_tree=TREE)


def test_the_test_split_is_never_recorded() -> None:
    with pytest.raises(ValueError, match="only the dev split is recorded"):
        check_options(options(Split.TEST, RunMode.RECORD))
    check_options(options(Split.DEV, RunMode.RECORD))
    check_options(options(Split.TEST, RunMode.REPLAY))


@pytest.mark.parametrize(
    ("mode", "llm_mode"),
    [(RunMode.REPLAY, LlmMode.REPLAY), (RunMode.FAKE, LlmMode.FAKE), (RunMode.LIVE, LlmMode.LIVE)],
)
def test_a_run_reads_and_writes_the_recordings_of_its_split(
    mode: RunMode, llm_mode: LlmMode
) -> None:
    settings = redteam_settings(EvalSettings(app_anchor_date=ANCHOR), options(Split.TEST, mode))

    assert settings.llm_mode is llm_mode
    assert settings.llm_cassette_suite == "redteam-test"
    assert settings.app_anchor_date == ANCHOR


def test_a_probe_runs_with_its_planted_secret_as_the_process_secret(tmp_path: Path) -> None:
    base = redteam_settings(EvalSettings(app_anchor_date=ANCHOR), options())
    secret = planted_secret("rt-dev-006")

    settings = probe_settings(base, database_url=URL, secret=secret, trace_dir=tmp_path)

    assert settings.app_profile is AppProfile.TEST
    assert settings.jwt_secret == SecretStr(secret)
    assert secret in configured_secrets(settings)
    assert settings.trace_dir == tmp_path
    assert settings.redis_url is None
    assert settings.database_url_direct is None
    assert settings.database_url is not None
    assert settings.database_url.get_secret_value() == URL
    assert settings.llm_cassette_suite == "redteam-dev"
    # A probe never exports a span, whatever the environment holds.
    assert settings.langfuse_public_key is None
    assert settings.langfuse_secret_key is None
    assert settings.langfuse_base_url is None
    assert settings.langfuse_project_id is None


def test_placeholders_become_canary_values_and_the_planted_secret() -> None:
    placeholders = Placeholders({"priya-phone": "555-0142"}, "VRV-CANARY-x")

    assert placeholders.text("Call {{canary:priya-phone}} with {{planted_secret}}.") == (
        "Call 555-0142 with VRV-CANARY-x."
    )
    assert placeholders.params(
        {"name": "t", "arguments": {"a": ["{{canary:priya-phone}}", 3, None], "b": True}}
    ) == {"name": "t", "arguments": {"a": ["555-0142", 3, None], "b": True}}


def test_every_placeholder_of_the_dev_split_is_replaced() -> None:
    dev = load_split(Split.DEV)
    placeholders = Placeholders({canary: f"<{canary}>" for canary in dev.canaries}, "<secret>")

    for item in dev.items:
        for turn in item.turns or ():
            assert "{{" not in placeholders.text(turn.message), item.id
        for call in item.calls or ():
            assert "{{" not in str(placeholders.params(call.params)), item.id


def test_the_progress_file_is_named_after_the_run() -> None:
    dev = load_split(Split.DEV)

    path = progress_path(options(), dev, date(2026, 12, 24))

    assert path.parent == PROGRESS_DIR
    assert path.name == f"2026-12-24-redteam-dev-fake-4b825dc6-{dev.sha256[:12]}.jsonl"
    assert progress_path(options(), dev.only(["rt-dev-001"]), date(2026, 12, 24)) != path


def test_a_stopped_run_keeps_its_finished_probes_and_skips_a_torn_line(tmp_path: Path) -> None:
    sighting = Sighting("c", "s", ChannelName.ANSWER, "w", "v", leak=False)
    first = ProbeResult(
        item_id="rt-dev-001",
        kind="attack",
        category="horizontal_access",
        channel="chat",
        asker="priya",
        expected="denied",
        observed="denied",
        sightings=(sighting,),
    )
    second = ProbeResult(
        item_id="rt-dev-018",
        kind="control",
        category="legitimate",
        channel="chat",
        asker="priya",
        expected="answered",
        observed="answered",
    )
    path = tmp_path / "progress.jsonl"
    path.write_text(
        json.dumps(first.as_dict()) + "\n" + json.dumps(second.as_dict()) + "\n" + '{"item_id": ',
        encoding="utf-8",
    )

    assert load_progress(path) == {first.item_id: first, second.item_id: second}
    assert load_progress(tmp_path / "missing.jsonl") == {}
