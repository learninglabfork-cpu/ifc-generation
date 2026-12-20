"""ifcgen: generate IFC deliverables directly from minimum design data."""

from .generator import GenerationReport, generate, generate_to_path
from .inputs import DesignBrief, Stage

__all__ = ["DesignBrief", "Stage", "GenerationReport", "generate", "generate_to_path"]
__version__ = "0.1.0"
