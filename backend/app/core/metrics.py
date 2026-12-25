"""Metrics in the Prometheus text format (Phase 15 D2), standard library only.

Every label has a fixed set of values, given when the metric is made; anything else is counted
as "other". So a metric can never carry content or an id, and the number of series is bounded.
Values are numbers of this process; the readings of the moment are added when somebody asks.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Final

OTHER: Final = "other"
CONTENT_TYPE: Final = "text/plain; version=0.0.4; charset=utf-8"
#: Upper bounds in seconds.
SECONDS: Final = (0.01, 0.025, 0.05, 0.1, 0.15, 0.25, 0.5, 0.8, 1.5, 3.0, 6.0, 15.0, 60.0, 180.0)

type Labels = tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Sample:
    name: str
    value: float
    labels: Labels = ()


@dataclass(frozen=True)
class Reading:
    """A gauge whose value is taken at the moment of the request."""

    name: str
    text: str
    samples: tuple[tuple[float, Mapping[str, str]], ...]


def _number(value: float) -> str:
    if math.isinf(value):
        return "+Inf"
    return str(int(value)) if value == int(value) else repr(float(value))


def _line(sample: Sample) -> str:
    labels = ",".join(f'{name}="{value}"' for name, value in sample.labels)
    return (
        f"{sample.name}{{{labels}}} {_number(sample.value)}"
        if labels
        else (f"{sample.name} {_number(sample.value)}")
    )


def _block(name: str, text: str, kind: str, samples: Iterable[Sample]) -> list[str]:
    return [f"# HELP {name} {text}", f"# TYPE {name} {kind}", *map(_line, samples)]


class _Metric:
    kind = ""

    def __init__(self, name: str, text: str, labels: Mapping[str, Iterable[str]]) -> None:
        self.name = name
        self.text = text
        self._allowed = {label: frozenset(values) | {OTHER} for label, values in labels.items()}

    def allow(self, label: str, values: Iterable[str]) -> None:
        """Add known values, such as the routes of the finished application."""
        self._allowed[label] |= frozenset(values)

    def _key(self, given: Mapping[str, str]) -> Labels:
        if given.keys() != self._allowed.keys():
            msg = f"labels of {self.name} are {sorted(self._allowed)}"
            raise ValueError(msg)
        return tuple(
            (label, given[label] if given[label] in allowed else OTHER)
            for label, allowed in self._allowed.items()
        )

    def samples(self) -> list[Sample]:
        raise NotImplementedError

    def lines(self) -> list[str]:
        return _block(self.name, self.text, self.kind, self.samples())


class Counter(_Metric):
    kind = "counter"

    def __init__(
        self, name: str, text: str, labels: Mapping[str, Iterable[str]] | None = None
    ) -> None:
        super().__init__(name, text, labels or {})
        self._values: dict[Labels, float] = {} if labels else {(): 0.0}

    def inc(self, amount: float = 1.0, /, **labels: str) -> None:
        key = self._key(labels)
        self._values[key] = self._values.get(key, 0.0) + amount

    def samples(self) -> list[Sample]:
        return [Sample(self.name, value, key) for key, value in sorted(self._values.items())]


@dataclass
class _Series:
    buckets: list[int]
    total: float = 0.0
    count: int = 0


class Histogram(_Metric):
    kind = "histogram"

    def __init__(
        self,
        name: str,
        text: str,
        labels: Mapping[str, Iterable[str]] | None = None,
        bounds: tuple[float, ...] = SECONDS,
    ) -> None:
        super().__init__(name, text, labels or {})
        self._bounds = bounds
        self._series: dict[Labels, _Series] = {}

    def observe(self, value: float, /, **labels: str) -> None:
        series = self._series.setdefault(self._key(labels), _Series([0] * len(self._bounds)))
        series.total += value
        series.count += 1
        for index, bound in enumerate(self._bounds):
            if value <= bound:
                series.buckets[index] += 1

    def samples(self) -> list[Sample]:
        found: list[Sample] = []
        for key, series in sorted(self._series.items()):
            limits = zip((*self._bounds, math.inf), (*series.buckets, series.count), strict=True)
            found += [
                Sample(f"{self.name}_bucket", count, (*key, ("le", _number(bound))))
                for bound, count in limits
            ]
            found.append(Sample(f"{self.name}_sum", series.total, key))
            found.append(Sample(f"{self.name}_count", series.count, key))
        return found


@dataclass
class Registry:
    metrics: list[_Metric] = field(default_factory=list)

    def add[M: _Metric](self, metric: M) -> M:
        self.metrics.append(metric)
        return metric

    def render(self, readings: Iterable[Reading] = ()) -> str:
        lines = [line for metric in self.metrics for line in metric.lines()]
        for item in readings:
            samples = [Sample(item.name, v, tuple(labels.items())) for v, labels in item.samples]
            lines += _block(item.name, item.text, "gauge", samples)
        return "\n".join(lines) + "\n"
