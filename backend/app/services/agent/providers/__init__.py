"""Agent model provider registry and configured adapter factory."""

from __future__ import annotations

from app.core.config import settings
from app.services.agent.contracts import AgentModelAdapter
from app.services.agent.providers.fake import FakeAgentModelAdapter
from app.services.agent.providers.openai_responses import OpenAIResponsesAdapter


def create_configured_adapter(provider: str | None = None) -> AgentModelAdapter:
    """Instantiate the agent model adapter selected by ``AGENT_PROVIDER``.

    Args:
        provider: Optional override for ``settings.AGENT_PROVIDER`` (``openai`` or ``fake``).

    Raises:
        RuntimeError: When ``AGENT_PROVIDER`` is ``disabled`` or unrecognized.
    """
    selected = (
        (provider if provider is not None else settings.AGENT_PROVIDER).strip().lower()
    )
    if selected == "openai":
        return OpenAIResponsesAdapter()
    if selected == "fake":
        return FakeAgentModelAdapter()
    if selected == "disabled":
        raise RuntimeError(
            "AGENT_PROVIDER is disabled; set AGENT_PROVIDER=openai or AGENT_PROVIDER=fake "
            "to execute lead agent runs."
        )
    raise RuntimeError(f"Unsupported AGENT_PROVIDER: {selected!r}")


__all__ = [
    "FakeAgentModelAdapter",
    "OpenAIResponsesAdapter",
    "create_configured_adapter",
]
