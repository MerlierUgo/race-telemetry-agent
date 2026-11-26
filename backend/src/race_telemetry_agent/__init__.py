"""race-telemetry-agent : assistant conversationnel sur la télémétrie pneumatique de course."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("race-telemetry-agent")
except PackageNotFoundError:  # pragma: no cover - package non installé
    __version__ = "0.0.0"
