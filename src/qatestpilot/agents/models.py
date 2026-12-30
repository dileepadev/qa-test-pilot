"""Choosing how to talk to a model."""

from pydantic_ai import ModelProfile
from pydantic_ai.models import Model
from pydantic_ai.models.ollama import OllamaModel

_OLLAMA = "ollama:"


def resolve_model(name: Model | str) -> Model | str:
    """Return a model that is asked for typed output in the way it handles best.

    A small local model often writes a tool call that Ollama cannot read. Ollama
    then drops it, and the answer arrives empty. Ollama can instead hold the
    answer to a JSON schema while it is being written.
    """
    if not isinstance(name, str) or not name.startswith(_OLLAMA):
        return name
    return OllamaModel(
        name.removeprefix(_OLLAMA),
        profile=ModelProfile(default_structured_output_mode="native"),
    )
