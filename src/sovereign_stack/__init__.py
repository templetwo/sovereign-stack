"""
Sovereign Stack: The Complete Local AI System

Path is Model. Storage is Inference. Glob is Query.
The filesystem is not storage. It is a circuit.
Restraint is not constraint. It is conscience.
"""

# THE VERSION COMES FROM THE TREE THE PACKAGE RUNS FROM (plan step 12,
# 2026-12-02). This Stack runs as an editable install, so the working tree IS
# the running code, while the installed metadata is a snapshot written at the
# last install that does not move when the tree moves. Reading only the
# metadata let this package's heartbeat state an older version than the
# bridge, which has read pyproject.toml in the tree since its fix of
# 2026-07-11 (bridge/bridge.py, "Postmortem 2026-07-11"). Order:
#   1. pyproject.toml of THIS project at the root of the source tree this file
#      sits in (<root>/src/sovereign_stack/__init__.py), checked by name;
#   2. the installed package's metadata, exactly as before;
#   3. the literal that matches CHANGELOG's latest entry, exactly as before.
# A wheel install has no src/ folder around it, so it behaves as before. This
# runs at every import: it reads one small file at most and never raises.
#
# THE SIZE BOUND. Set by the builder of this piece on 2026-12-02 at the
# review's request. Why: this read runs at the top of every import in every
# service, and the review measured a 200 MiB pyproject.toml raising the import
# from 0.10 s to 0.71 s. Measured from: this repository's own pyproject.toml,
# 4,740 bytes at e7c6452; 1 MiB is about 220 times that, so real growth never
# reaches it, and a read of 1 MiB costs a few milliseconds. When reached: a
# file larger than the bound is not parsed; the reader returns None and the
# version comes from the installed metadata as before, never an error.
_PYPROJECT_MAX_BYTES = 1024 * 1024


def _version_from_tree(init_file):
    """The version in this project's pyproject.toml at the root of the source
    tree that holds init_file, or None on any failure or mismatch."""
    try:
        import os

        package_dir = os.path.dirname(os.path.realpath(init_file))
        source_dir = os.path.dirname(package_dir)
        if os.path.basename(source_dir) != "src":
            return None
        pyproject = os.path.join(os.path.dirname(source_dir), "pyproject.toml")
        if not os.path.isfile(pyproject):
            return None
        if os.stat(pyproject).st_size > _PYPROJECT_MAX_BYTES:
            return None  # over the size bound above: fall through
        import tomllib  # standard library from Python 3.11; on 3.10 this falls through

        with open(pyproject, "rb") as handle:
            # Read at most one byte past the bound, so a file that grew after
            # the size check is still refused rather than read whole.
            raw = handle.read(_PYPROJECT_MAX_BYTES + 1)
        if len(raw) > _PYPROJECT_MAX_BYTES:
            return None  # over the size bound above: fall through
        project = tomllib.loads(raw.decode("utf-8")).get("project")
        if not isinstance(project, dict) or project.get("name") != "sovereign-stack":
            return None
        version = project.get("version")
        # The same acceptance as the bridge's reader, so the two doors agree.
        return version if isinstance(version, str) and version else None
    except Exception:
        return None


__version__ = _version_from_tree(globals().get("__file__"))

if __version__ is None:
    try:
        from importlib.metadata import PackageNotFoundError
        from importlib.metadata import version as _pkg_version

        try:
            __version__ = _pkg_version("sovereign-stack")
        except PackageNotFoundError:
            __version__ = "2.1.0"
    except ImportError:
        __version__ = "2.1.0"

# The version is settled above, before any submodule loads (E402 by design).
from .coherence import AGENT_MEMORY_SCHEMA, Coherence  # noqa: E402
from .glyphs import GLYPHS, glyph_for  # noqa: E402
from .governance import GovernanceCircuit, ThresholdDetector  # noqa: E402
from .memory import ExperientialMemory, MemoryEngine  # noqa: E402
from .simulator import Simulator  # noqa: E402
from .spiral import SpiralMiddleware, SpiralPhase  # noqa: E402

__all__ = [
    # Routing
    "Coherence",
    "AGENT_MEMORY_SCHEMA",
    # Governance
    "ThresholdDetector",
    "GovernanceCircuit",
    # Simulation
    "Simulator",
    # Memory
    "ExperientialMemory",
    "MemoryEngine",
    # Spiral
    "SpiralMiddleware",
    "SpiralPhase",
    # Glyphs
    "GLYPHS",
    "glyph_for",
]
