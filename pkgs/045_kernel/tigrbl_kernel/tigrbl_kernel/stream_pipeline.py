"""Immutable plans compiled before stream allocation."""

from dataclasses import dataclass
from tigrbl_atoms.atoms.stream_pipeline import (
    PipelinePlan,
    link_pipeline as compile_steps,
)


@dataclass(frozen=True, slots=True)
class StreamPipelinePlan(PipelinePlan):
    stages: tuple


def link_pipeline(record, spec, **options):
    plan = compile_steps(record, spec, **options)
    return StreamPipelinePlan(
        plan.record, plan.encoders, plan.decoders, plan.new_buffer, spec.ordered
    )
