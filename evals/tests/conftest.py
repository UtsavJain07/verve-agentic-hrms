"""Keeps eval tests off local configuration, as the backend tests are.

A developer's `.env` can point at real services, so for the whole session no settings class reads
an env file, the settings variables are removed from the environment, and the working directory
is an empty temporary folder.
"""

from collections.abc import Iterator
from typing import Final

import pytest

from verve.core.config import (
    AdminSettings,
    ClockSettings,
    CommonSettings,
    LlmSettings,
    MaintenanceSettings,
    OwnerSettings,
    Settings,
)
from verve_eval.rag.runner import EvalSettings

SETTINGS_CLASSES: Final = (
    CommonSettings,
    ClockSettings,
    LlmSettings,
    EvalSettings,
    Settings,
    OwnerSettings,
    MaintenanceSettings,
    AdminSettings,
)


@pytest.fixture(scope="session", autouse=True)
def _no_local_configuration(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    with pytest.MonkeyPatch.context() as patch:
        for settings_class in SETTINGS_CLASSES:
            patch.setitem(settings_class.model_config, "env_file", None)
            for field in settings_class.model_fields:
                patch.delenv(field.upper(), raising=False)
        patch.chdir(tmp_path_factory.mktemp("cwd"))
        yield
