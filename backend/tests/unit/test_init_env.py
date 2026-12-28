"""`infra/scripts/init-env.sh` (`make env`): the .env a fresh clone starts from.

The script writes the file through a heredoc that the shell expands, for the secrets. Any backtick
in its text would run a command while the file is written: two comments once named `make obs` that
way, so creating a .env started the observability stack and wrote make's output into the file.
"""

import os
import re
import subprocess
from pathlib import Path
from typing import Final

REPOSITORY: Final = Path(__file__).resolve().parents[3]
SCRIPT: Final = REPOSITORY / "infra" / "scripts" / "init-env.sh"
SETTING: Final = re.compile(r"[A-Z][A-Z0-9_]*=[^\s`]*")
SECRETS: Final = ("JWT_SECRET", "BFF_SHARED_SECRET", "SESSION_SECRET", "GRAFANA_ADMIN_PASSWORD")


def run_script(tmp_path: Path, target: Path) -> tuple[subprocess.CompletedProcess[str], Path]:
    """Run the script with a `make` first on the PATH that only records that it was called."""
    tools = tmp_path / "tools"
    tools.mkdir(exist_ok=True)
    called = tmp_path / "make-was-called"
    fake_make = tools / "make"
    fake_make.write_text(f'#!/bin/sh\necho "$@" >> "{called}"\necho "MAKE_OUTPUT=1"\n')
    fake_make.chmod(0o755)
    env = {
        "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}",
        "HOME": str(tmp_path),
        "COMPOSE_PROJECT_NAME": "verve-test",
    }
    done = subprocess.run(  # noqa: S603 - a fixed script of the repository, with a list of arguments
        ["/bin/sh", str(SCRIPT), str(target)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        cwd=tmp_path,
    )
    return done, called


def test_a_new_env_file_runs_no_command_and_holds_only_comments_and_settings(
    tmp_path: Path,
) -> None:
    target = tmp_path / ".env"

    done, called = run_script(tmp_path, target)

    assert done.returncode == 0, done.stderr
    assert not called.exists(), called.read_text() if called.exists() else ""
    lines = [line for line in target.read_text().splitlines() if line.strip()]
    assert lines
    for line in lines:
        assert line.startswith("#") or SETTING.fullmatch(line), line
    assert "MAKE_OUTPUT" not in target.read_text()
    settings = dict(line.split("=", 1) for line in lines if not line.startswith("#"))
    assert all(len(settings[name]) >= 48 for name in SECRETS)
    assert settings["LLM_MODE"] == "fake"
    assert target.stat().st_mode & 0o077 == 0


def test_the_text_the_shell_expands_holds_no_backtick() -> None:
    script = SCRIPT.read_text()
    body = script.split("<<EOF\n", 1)[1].split("\nEOF\n", 1)[0]

    assert "`" not in body
