from collections.abc import Iterable
from fcntl import LOCK_EX, flock
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np
import pandas as pd

from .metrics import deflated_sharpe


class TrialLedger:
    """Append-only count of strategy trials across waves, backed by a JSON file."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def _read(self) -> list[dict]:
        try:
            waves = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        return self._validate(waves)

    @staticmethod
    def _validate(waves):
        if not isinstance(waves, list) or any(
            not isinstance(wave, dict) or type(wave.get("trials")) is not int or wave["trials"] < 1
            for wave in waves
        ):
            raise ValueError("invalid trial ledger")
        return waves

    def _write(self, waves: list[dict]) -> None:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent, delete=False) as output:
            temporary = Path(output.name)
            try:
                json.dump(waves, output, indent=2, ensure_ascii=False)
                output.write("\n")
                output.flush()
                os.fsync(output.fileno())
                output.close()
                temporary.replace(self.path)
            finally:
                temporary.unlink(missing_ok=True)

    def seed_if_empty(self, entries: Iterable[dict]) -> None:
        waves = self._validate(list(entries))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_name(self.path.name + ".lock").open("a+b") as lock:
            flock(lock, LOCK_EX)
            if not self._read():
                self._write(waves)

    def record_wave(
        self, wave_id: str, strategy: str, trials: int, notes: str = "", *, wave_limit: int | None = None,
    ) -> dict:
        if type(trials) is not int or trials < 1:
            raise ValueError("trials must be a positive integer")
        entry = {"wave_id": wave_id, "strategy": strategy, "trials": trials, "notes": notes}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_name(self.path.name + ".lock").open("a+b") as lock:
            flock(lock, LOCK_EX)
            waves = self._read()
            if wave_limit is not None and self._wave_trials(waves, wave_id) + trials > wave_limit:
                raise ValueError(f"{wave_id} exceeds its {wave_limit}-trial limit")
            self._write([*waves, entry])
        return entry

    @staticmethod
    def _wave_trials(waves: list[dict], wave_id: str) -> int:
        return sum(wave["trials"] for wave in waves if wave.get("wave_id") == wave_id)

    def wave_trials(self, wave_id: str) -> int:
        return self._wave_trials(self._read(), wave_id)

    @property
    def total_trials(self) -> int:
        return sum(wave["trials"] for wave in self._read())

    @staticmethod
    def _effective_trials(total: int, returns_df: pd.DataFrame | None) -> float:
        if total <= 1 or returns_df is None or returns_df.shape[1] < 2:
            return float(total)
        correlations = returns_df.corr().to_numpy()
        pairs = correlations[np.triu_indices_from(correlations, k=1)]
        finite = pairs[np.isfinite(pairs)]
        if not len(finite):
            return float(total)
        mean_correlation = max(0.0, min(1.0, float(finite.mean())))
        return max(1.0, min(float(total), total / (1 + (total - 1) * mean_correlation)))

    def effective_trials(self, returns_df: pd.DataFrame | None = None) -> float:
        return self._effective_trials(self.total_trials, returns_df)

    def deflated_sharpe(self, returns: pd.Series, returns_df: pd.DataFrame | None = None) -> dict:
        total = self.total_trials
        effective = self._effective_trials(total, returns_df)
        return {
            "cumulative_trials": total,
            "effective_trials": effective,
            "dsr_cumulative": deflated_sharpe(returns, total),
            "dsr_effective": deflated_sharpe(returns, effective),
        }
