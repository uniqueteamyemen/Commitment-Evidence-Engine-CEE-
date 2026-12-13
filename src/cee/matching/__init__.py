"""Deterministic, versioned record matching contracts and execution."""

from .contracts import (
    MATCH_CONTRACT_SCHEMA,
    get_matching_templates,
    validate_contract_spec,
)
from .engine import MATCHING_ENGINE_VERSION, execute_matching
from .service import MatchingService

__all__ = [
    "MATCH_CONTRACT_SCHEMA",
    "MATCHING_ENGINE_VERSION",
    "MatchingService",
    "execute_matching",
    "get_matching_templates",
    "validate_contract_spec",
]
