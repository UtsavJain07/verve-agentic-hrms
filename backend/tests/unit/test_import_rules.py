"""What the application may import: the graph runtime's core, and no agent kit, tracer or model SDK.

Every `verve` module's imports are read from its source. Third-party packages come from an
allow-list, so a model provider's SDK or another tracing package cannot slip in under a name this
test never thought of. LangGraph is used for its graph, its types and its checkpoints only: never
its prebuilt agents, and LangChain only for its base types, never a chat model or a tracer.

Inside the application, the model gateway (`verve.ai.llm`) sits below everything that calls a
model: it imports the core, the text helpers, the tracing API, the metrics package and three leaf
modules its fake provider reads, and loading a leaf never loads the gateway back. Tracing
(`verve.ai.tracing`) imports only the core and OpenTelemetry, whose SDK no module imports when it
is loaded, and `httpx` only from its exporter and only when export is on. The MCP server
(`verve.mcp`) is imported only by the application, the memory probe and the jobs.

The metrics package (`verve.metrics`) imports only the core, and its submodules load only while
metrics are on: no file outside the package imports one when it is loaded. The quality pages
(`verve.ai.quality`) import the core, the recruiting module and the guardrails, and only the
application and the report loader import them. The planted regressions (`verve.core.planted`)
import the settings alone.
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
        # The tracing API, and its SDK, which `verve.ai.tracing` imports only when tracing is on.
        "opentelemetry",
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
TRACING: Final = "verve.ai.tracing"
METRICS: Final = "verve.metrics"
GATEWAY_MAY_IMPORT: Final = ("verve.core", TEXT_HELPERS, GATEWAY, TRACING, METRICS, *LEAVES)
MCP: Final = "verve.mcp"
# The files outside the MCP server that may import it: the application mounts it, the memory
# probe drives a session through it, and the jobs expire its actions and prune its log.
MCP_IMPORTERS: Final = frozenset({"main.py", "ops/memory_probe.py", "jobs/schedules.py"})
# What loading a module must never import: the tracing SDK, loaded only when tracing is on.
LAZY_ONLY: Final = ("opentelemetry.sdk",)
# The one tracing file that may import `httpx`, and only when export is on.
TRACING_HTTP_FILE: Final = "ai/tracing/otlp.py"
QUALITY: Final = "verve.ai.quality"
QUALITY_MAY_IMPORT: Final = (
    "verve.core",
    "verve.modules.recruiting",
    "verve.ai.guardrails",
    QUALITY,
)
# The files outside the quality pages that may import them: the application mounts their routes
# and the report loader validates reports against their schema.
QUALITY_IMPORTERS: Final = frozenset({"main.py", "ops/evals.py"})
PLANTED: Final = "verve.core.planted"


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


def type_checking(test: ast.expr) -> bool:
    """Whether an `if` tests `TYPE_CHECKING`, whose imports only the type checker reads."""
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
    )


def eager_imports(path: Path, *, names: bool = False) -> Iterator[Imported]:
    """The modules `path` imports when it is loaded: not inside a function, nor for type checks.

    With `names`, `from package import name` also reads as `package.name`, so a submodule taken
    from its package is found.
    """

    def visit(nodes: Iterator[ast.AST]) -> Iterator[Imported]:
        for node in nodes:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                continue
            if isinstance(node, ast.If) and type_checking(node.test):
                yield from visit(iter(node.orelse))
                continue
            if isinstance(node, ast.Import):
                yield from (Imported(path, node.lineno, alias.name) for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                yield Imported(path, node.lineno, node.module)
                if names:
                    for alias in node.names:
                        yield Imported(path, node.lineno, f"{node.module}.{alias.name}")
            yield from visit(ast.iter_child_nodes(node))

    tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
    yield from visit(iter(tree.body))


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


def test_only_the_application_the_probe_and_the_jobs_import_the_mcp_server() -> None:
    importers = {
        path.relative_to(SOURCE).as_posix()
        for path in sorted(SOURCE.rglob("*.py"))
        if not path.is_relative_to(SOURCE / "mcp")
        and any(within(module, (MCP,)) for module in verve_modules(path))
    }

    assert "main.py" in importers
    assert sorted(importers - MCP_IMPORTERS) == []


def test_tracing_imports_only_the_core_and_opentelemetry() -> None:
    tracing_files = sorted((SOURCE / "ai" / "tracing").rglob("*.py"))
    assert tracing_files
    imported = {module for path in tracing_files for module in verve_modules(path)}
    # The metrics package itself (not its modules): the exporter counts its spans through it.
    allowed = {"verve", METRICS}
    outside = [m for m in imported if m not in allowed and not within(m, ("verve.core", TRACING))]
    packages = {
        found.module.split(".")[0]
        for path in tracing_files
        for found in imports_of(path)
        if third_party(found)
    }

    assert sorted(outside) == []
    assert packages <= {"opentelemetry", "httpx", "structlog"}
    assert sorted(m for m in loaded_by(TRACING) if within(m, (GATEWAY, "verve.modules", MCP))) == []


def test_tracing_imports_httpx_only_from_its_exporter_and_only_when_export_is_on() -> None:
    tracing_files = sorted((SOURCE / "ai" / "tracing").rglob("*.py"))
    anywhere = [
        str(found)
        for path in tracing_files
        if path.relative_to(SOURCE).as_posix() != TRACING_HTTP_FILE
        for found in imports_of(path)
        if within(found.module, ("httpx",))
    ]
    eager = [
        str(found)
        for path in tracing_files
        for found in eager_imports(path)
        if within(found.module, ("httpx",))
    ]

    assert anywhere == []
    assert eager == []


def test_metrics_imports_only_the_core_and_opentelemetry() -> None:
    metrics_files = sorted((SOURCE / "metrics").rglob("*.py"))
    assert SOURCE / "metrics" / "__init__.py" in metrics_files
    imported = {module for path in metrics_files for module in verve_modules(path)}
    outside = [m for m in imported if m != "verve" and not within(m, ("verve.core", METRICS))]
    packages = {
        found.module.split(".")[0]
        for path in metrics_files
        for found in imports_of(path)
        if third_party(found)
    }

    assert sorted(outside) == []
    assert packages <= {"opentelemetry", "fastapi", "starlette", "structlog"}


def test_no_file_outside_the_metrics_package_loads_one_of_its_modules_when_it_is_loaded() -> None:
    # `from verve.metrics import worker` names a submodule through its package.
    eager = [
        str(found)
        for path in sorted(SOURCE.rglob("*.py"))
        if not path.is_relative_to(SOURCE / "metrics")
        for found in eager_imports(path, names=True)
        if within(found.module, (METRICS,))
        and found.module != METRICS
        and module_file(found.module) is not None
    ]

    assert eager == []


def test_the_metrics_package_loads_no_module_of_its_own() -> None:
    package = SOURCE / "metrics" / "__init__.py"
    eager = {found.module for found in eager_imports(package, names=True)}

    assert sorted(m for m in eager if within(m, (METRICS,)) and module_file(m)) == []


def test_the_quality_pages_import_only_the_core_recruiting_and_the_guardrails() -> None:
    quality_files = sorted((SOURCE / "ai" / "quality").rglob("*.py"))
    assert quality_files
    imported = {module for path in quality_files for module in verve_modules(path)}

    assert sorted(m for m in imported if m != "verve" and not within(m, QUALITY_MAY_IMPORT)) == []


def test_only_the_application_and_the_report_loader_import_the_quality_pages() -> None:
    importers = {
        path.relative_to(SOURCE).as_posix()
        for path in sorted(SOURCE.rglob("*.py"))
        if not path.is_relative_to(SOURCE / "ai" / "quality")
        and any(within(module, (QUALITY,)) for module in verve_modules(path))
    }

    assert "main.py" in importers
    assert sorted(importers - QUALITY_IMPORTERS) == []


def test_the_planted_regressions_import_the_settings_alone() -> None:
    path = module_file(PLANTED)
    assert path is not None

    assert verve_modules(path) == {"verve.core.config"}


def test_no_module_imports_the_tracing_sdk_when_it_is_loaded() -> None:
    # The metrics package's own modules build on the SDK's reader and provider; they load only
    # while metrics are on, which the metrics tests below prove.
    eager = [
        str(found)
        for path in sorted(SOURCE.rglob("*.py"))
        if not (path.is_relative_to(SOURCE / "metrics") and path.name != "__init__.py")
        for found in eager_imports(path)
        if within(found.module, LAZY_ONLY)
    ]

    assert eager == []


def test_the_eager_import_check_skips_functions_and_type_checks(tmp_path: Path) -> None:
    sample = tmp_path / "sample.py"
    sample.write_text(
        "from typing import TYPE_CHECKING\n"
        "import opentelemetry.sdk.resources\n"
        "if TYPE_CHECKING:\n"
        "    from opentelemetry.sdk.trace import ReadableSpan\n"
        "class Exporter:\n"
        "    from opentelemetry.sdk.trace.export import SpanExporter\n"
        "    def export(self) -> None:\n"
        "        from opentelemetry.sdk.trace.export import SpanExportResult\n",
        encoding="utf-8",
    )

    assert sorted(found.module for found in eager_imports(sample)) == [
        "opentelemetry.sdk.resources",
        "opentelemetry.sdk.trace.export",
        "typing",
    ]
    assert "typing.TYPE_CHECKING" in {found.module for found in eager_imports(sample, names=True)}
