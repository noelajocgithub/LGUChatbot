"""The Trace object (§4.5) — one object, three jobs.

It drives the admin inspector, it is persisted to `query_runs.trace`, and tests
assert on it directly instead of scraping logs. Every stage appends to it
unconditionally, in development and in production.

That single object is why troubleshooting this app does not require a debugger.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field, is_dataclass
from typing import Any

StageName = str


@dataclass
class StageTrace:
    stage: StageName  #: router | vector | keyword | catalog | fusion | rerank | assembly | generate
    took_ms: float = 0.0
    input_summary: dict[str, Any] = field(default_factory=dict)
    output: Any = None
    notes: list[str] = field(default_factory=list)

    def note(self, message: str) -> None:
        self.notes.append(message)


@dataclass
class Trace:
    """Correlation id plus an ordered list of stages."""

    query_id: str
    stages: list[StageTrace] = field(default_factory=list)
    #: Called with each stage as it completes. This is what lets the user
    #: surface report progress live without any stage knowing it is being
    #: watched — every stage already calls :meth:`add`, so the hook needs no
    #: new instrumentation anywhere in the pipeline.
    #:
    #: Stays pure: `core` may not perform I/O, so this is a plain callable the
    #: adapter layer supplies. A raising listener must never break a query, so
    #: it is called defensively.
    on_stage: Callable[[StageTrace], None] | None = None

    def stage(self, name: StageName) -> StageTrace | None:
        """The first stage with this name, or None. Used heavily by tests."""
        return next((s for s in self.stages if s.stage == name), None)

    def add(
        self,
        name: StageName,
        *,
        took_ms: float = 0.0,
        input_summary: dict[str, Any] | None = None,
        output: Any = None,
        notes: list[str] | None = None,
    ) -> StageTrace:
        stage = StageTrace(
            stage=name,
            took_ms=took_ms,
            input_summary=input_summary or {},
            output=output,
            notes=list(notes or []),
        )
        self.stages.append(stage)
        if self.on_stage is not None:
            try:
                self.on_stage(stage)
            except Exception:
                # A progress listener is a convenience. Losing an event is a
                # cosmetic failure; losing the answer is not.
                pass
        return stage

    @property
    def total_ms(self) -> float:
        return sum(stage.took_ms for stage in self.stages)

    @property
    def latency_ms(self) -> dict[str, float]:
        """Per-stage latency, for `query_runs.latency_ms`."""
        return {stage.stage: round(stage.took_ms, 2) for stage in self.stages}

    def to_dict(self) -> dict[str, Any]:
        """JSON-serialisable form, for `query_runs.trace` and the inspector.

        Dataclasses in `output` are converted recursively; anything else is
        stringified rather than raising, because a trace that fails to serialise
        would lose the very diagnostic needed to explain the failure.
        """
        return {
            "query_id": self.query_id,
            "total_ms": round(self.total_ms, 2),
            "stages": [
                {
                    "stage": stage.stage,
                    "took_ms": round(stage.took_ms, 2),
                    "input_summary": _plain(stage.input_summary),
                    "output": _plain(stage.output),
                    "notes": list(stage.notes),
                }
                for stage in self.stages
            ],
        }


def _plain(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if is_dataclass(value) and not isinstance(value, type):
        return _plain(asdict(value))
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_plain(v) for v in value]
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)
