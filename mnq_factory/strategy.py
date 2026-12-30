from abc import ABC, abstractmethod
from collections.abc import Mapping
from importlib import import_module
from typing import ClassVar

import pandas as pd

from .backtest import BacktestResult, Costs


class Strategy(ABC):
    """Plugin contract: close-of-bar targets, computed without future bars."""

    name: ClassVar[str]
    default_params: ClassVar[Mapping[str, int | float]]
    primary_params: ClassVar[tuple[str, ...]]

    @abstractmethod
    def generate_signals(self, bars: pd.DataFrame, params: Mapping[str, int | float]) -> pd.Series:
        """Return an aligned series of target positions in {-1, 0, 1}."""


class ExecutionStrategy(Strategy):
    @abstractmethod
    def run_backtest(
        self, bars: pd.DataFrame, params: Mapping[str, int | float], costs: Costs,
    ) -> BacktestResult:
        """Execute a strategy with fills that cannot be represented as next-open targets."""


_registry: dict[str, type[Strategy]] = {}


def register_strategy(cls: type[Strategy]) -> type[Strategy]:
    if not isinstance(cls, type) or not issubclass(cls, Strategy):
        raise TypeError("registered strategy must subclass Strategy")
    if cls.name in _registry and _registry[cls.name] is not cls:
        raise ValueError(f"strategy already registered: {cls.name}")
    _registry[cls.name] = cls
    return cls


def get_strategy(name: str) -> Strategy:
    try:
        return _registry[name]()
    except KeyError as exc:
        raise ValueError(f"unknown strategy {name!r}; available: {', '.join(list_strategies())}") from exc


def list_strategies() -> tuple[str, ...]:
    return tuple(sorted(_registry))


def load_strategy(spec: str) -> Strategy:
    module_name, separator, class_name = spec.partition(":")
    if not separator or not module_name or not class_name:
        raise ValueError("strategy specification must be module:ClassName")
    cls = getattr(import_module(module_name), class_name)
    if not isinstance(cls, type) or not issubclass(cls, Strategy):
        raise TypeError("strategy specification must name a Strategy subclass")
    return cls()
