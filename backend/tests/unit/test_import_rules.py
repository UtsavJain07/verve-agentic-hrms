"""What the application may import: the graph runtime's core, and no agent kit, tracer or model SDK.

Every `verve` module's imports are read from its source. Third-party packages come from an
allow-list, so a model provider's SDK or another tracing package cannot slip in under a name this
test never thought of. LangGraph is used for its graph, its types and its checkpoints only: never
its prebuilt agents, and LangChain only for its base types, never a chat model or a tracer.

Inside the application, the model gateway (`verve.ai.llm`) sits below everything that calls a
model: it imports the core, the text helpers and three leaf modules its fake provider reads, and
loading a leaf never loads the gateway back.
"""

import ast
import importlib
import pkgutil
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import verve

SOURCE: Final = Path(verve.__file__).resolve().parent
# Every third-party package the application imports. A new one is a decision: add it here.
ALLOWED_PACKAGES: Final = frozenset(
    {
        "alembic",
        "dotenv",
        "faker",
        "fastapi",
        "httpx",
        "jwt",
        "langchain_core",
        "langgraph",
        "orjson",
        "pgvector",
        "procrastinate",
        "psycopg",
        "psycopg_pool",
        "pwdlib",
        "pydantic",
        "pydantic_core",
        "pydantic_settings",
        "pypdfium2",
        "redis",
        "sqlalchemy",
        "sqlglot",
        "sse_starlette",
        "starlette",
        "structlog",
        "typer",
        "uvicorn",
        "yaml",
    }
)
# The parts of LangGraph the runtime is built on; everything else of it stays out.
LANGGRAPH_MODULES: Final = ("langgraph.graph", "langgraph.types", "langgraph.checkpoint")
# Parts of LangChain's core that wrap models or trace runs.
LANGCHAIN_CORE_REFUSED: Final = ("langchain_core.language_models", "langchain_core.tracers")
GATEWAY: Final = "verve.ai.llm"
# The modules the fake provider reads besides the core and the text helpers: the resume layout,
# the data marks and the heuristics for instructions aimed at an AI.
LEAVES: Final = (
    "verve.ai.recruiting.layout",
    "verve.ai.guardrails.datamark",
    "verve.ai.guardrails.untrusted",
)
TEXT_HELPERS: Final = "verve.ai.text"
GATEWAY_MAY_IMPORT: Final = ("verve.core", TEXT_HELPERS, GATEWAY, *LEAVES)


@dataclass(frozen=True, slots=True)
class Imported:
    """One module a source file imports."""

    path: Path
    line: int
    module: str

    def __str__(self) -> str:
        return f"{self.path.relative_to(SOURCE.parent)}:{self.line}: {self.module}"


def within(module: str, packages: tuple[str, ...]) -> bool:
    return any(module == package or module.startswith(f"{package}.") for package in packages)


def imports_of(path: Path) -> Iterator[Imported]:
    """Every absolute module `path` imports, by statement or by `importlib.import_module`."""
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), str(path))):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield Imported(path, node.lineno, alias.name)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            yield Imported(path, node.lineno, node.module)
            for alias in node.names:
                # `from langgraph import prebuilt` names a module through its package.
                yield Imported(path, node.lineno, f"{node.module}.{alias.name}")
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "import_module"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            yield Imported(path, node.lineno, node.args[0].value)


def module_file(module: str) -> Path | None:
    """The file that defines a `verve` module or package, if `module` names one."""
    relative = Path(*module.split(".")[1:])
    for candidate in (SOURCE / relative / "__init__.py", (SOURCE / relative).with_suffix(".py")):
        if candidate.is_file():
            return candidate
    return None


def verve_modules(path: Path) -> set[str]:
    """The `verve` modules a file imports (not the names it takes from them)."""
    return {
        imported.module
        for imported in imports_of(path)
        if imported.module.split(".")[0] == "verve" and module_file(imported.module) is not None
    }


def loaded_by(module: str) -> set[str]:
    """Every `verve` module that importing `module` loads, its packages included."""
    seen: set[str] = set()
    waiting = [module]
    while waiting:
        parts = waiting.pop().split(".")
        for end in range(1, len(parts) + 1):
            current = ".".join(parts[:end])
            path = module_file(current)
            if current not in seen and path is not None:
                seen.add(current)
                waiting.extend(verve_modules(path))
    return seen


def application_imports() -> list[Imported]:
    return [imported for path in sorted(SOURCE.rglob("*.py")) for imported in imports_of(path)]


def third_party(imported: Imported) -> bool:
    top = imported.module.split(".")[0]
    return top != "verve" and top not in sys.stdlib_module_names


def test_the_source_is_found() -> None:
    assert (SOURCE / "main.py").is_file()
    assert any(imported.module == "langgraph.graph" for imported in application_imports())


def test_only_allowed_third_party_packages_are_imported() -> None:
    unknown = [
        str(imported)
        for imported in application_imports()
        if third_party(imported) and imported.module.split(".")[0] not in ALLOWED_PACKAGES
    ]

    assert unknown == []


def test_langgraph_is_used_for_its_graph_types_and_checkpoints_only() -> None:
    # `from langgraph.graph import StateGraph` reads as `langgraph.graph.StateGraph`, within;
    # `from langgraph import prebuilt` reads as `langgraph.prebuilt`, outside.
    outside = [
        str(imported)
        for imported in application_imports()
        if within(imported.module, ("langgraph",))
        and imported.module != "langgraph"
        and not within(imported.module, LANGGRAPH_MODULES)
    ]

    assert outside == []


def test_no_model_wrapper_tracer_or_prebuilt_agent_is_imported() -> None:
    refused = [
        str(imported)
        for imported in application_imports()
        if within(imported.module, LANGCHAIN_CORE_REFUSED)
        or within(imported.module, ("langgraph.prebuilt",))
    ]

    assert refused == []


def test_the_checks_catch_what_they_are_for(tmp_path: Path) -> None:
    sample = tmp_path / "sample.py"
    sample.write_text(
        "import importlib\n"
        "from langgraph import prebuilt\n"
        "from langgraph.prebuilt import create_react_agent\n"
        "from langchain_core.language_models import BaseChatModel\n"
        "import langsmith\n"
        "importlib.import_module('langchain_community')\n",
        encoding="utf-8",
    )
    modules = {imported.module for imported in imports_of(sample)}

    assert "langgraph.prebuilt" in modules
    assert "langgraph.prebuilt.create_react_agent" in modules
    assert "langchain_core.language_models.BaseChatModel" in modules
    assert {"langsmith", "langchain_community"} <= modules
    assert not {"langsmith", "langchain_community"} & ALLOWED_PACKAGES


def test_the_gateway_imports_only_the_core_the_text_helpers_and_the_leaves() -> None:
    gateway_files = sorted((SOURCE / "ai" / "llm").rglob("*.py"))
    imported = {module for path in gateway_files for module in verve_modules(path)}

    assert sorted(module for module in imported if not within(module, GATEWAY_MAY_IMPORT)) == []
    assert any(within(module, ("verve.core",)) for module in imported)
    assert any(within(module, (TEXT_HELPERS,)) for module in imported)


def test_the_leaves_import_only_the_text_helpers_and_each_other() -> None:
    present = [leaf for leaf in LEAVES if module_file(leaf) is not None]
    assert "verve.ai.recruiting.layout" in present

    for leaf in present:
        path = module_file(leaf)
        assert path is not None
        outside = verve_modules(path) - {leaf}
        assert sorted(m for m in outside if not within(m, (TEXT_HELPERS, *LEAVES))) == [], leaf
        loaded = loaded_by(leaf)
        assert {"verve", "verve.ai", leaf.rsplit(".", 1)[0]} <= loaded
        assert sorted(m for m in loaded if within(m, (GATEWAY, "verve.modules"))) == [], leaf


def test_loading_the_whole_application_loads_no_prebuilt_agent() -> None:
    for module in pkgutil.walk_packages(verve.__path__, "verve."):
        importlib.import_module(module.name)

    assert not [name for name in sys.modules if within(name, ("langgraph.prebuilt",))]
