"""AHEADDB: local relational prediction and maintained views."""
from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .compiler import Compiler
    from .engine import Engine
    from .modeling import FittedModel, backtest, fit
    from .snapshot import Snapshot
    from .spec import Event, Outcome, Schema, Task

__all__ = ["Compiler", "Engine", "Event", "FittedModel", "Outcome", "Schema", "Snapshot", "Task", "backtest", "fit"]
__version__ = "0.3.1.dev1"

# The CLI and completion engines can inspect commands without loading model
# libraries. Preserve the package imports and class identities used by SDKs.
_MODULES = {
    "Compiler": "compiler", "Engine": "engine", "Snapshot": "snapshot",
    "FittedModel": "modeling", "backtest": "modeling", "fit": "modeling",
    "Event": "spec", "Outcome": "spec", "Schema": "spec", "Task": "spec",
}


def __getattr__(name: str):
    if name not in _MODULES:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(f".{_MODULES[name]}", __name__), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
