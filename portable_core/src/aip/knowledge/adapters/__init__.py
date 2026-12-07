"""Synapse contract adapters (target + fixture)."""

from aip.knowledge.adapters.fixture import FixtureSynapseClient
from aip.knowledge.adapters.synapse_target import SynapseTargetClient

__all__ = ["FixtureSynapseClient", "SynapseTargetClient"]
