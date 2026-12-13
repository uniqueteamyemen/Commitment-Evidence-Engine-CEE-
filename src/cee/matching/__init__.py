"""Pure contract schema and deterministic matching engine exports.

Persistence-backed services are imported from their own module so the pure
matching contract and engine remain usable without SQLAlchemy installed.
"""

from .contracts import (
    MATCH_CONTRACT_SCHEMA,
    get_matching_templates,
    validate_contract_spec,
)
from .engine import MATCHING_ENGINE_VERSION, execute_matching

__all__ = [
    "MATCH_CONTRACT_SCHEMA",
    "MATCHING_ENGINE_VERSION",
    "execute_matching",
    "get_matching_templates",
    "validate_contract_spec",
]
