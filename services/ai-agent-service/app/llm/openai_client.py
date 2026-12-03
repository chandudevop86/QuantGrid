"""Compatibility entry point; local-only unless caller explicitly opts in."""
from models.gateway import Gateway


def ask_llm(prompt: str, model: str | None = None, *, allow_cloud=False):
    if model is not None:
        raise ValueError("configure models through server environment")
    return Gateway().analyze(prompt, allow_cloud=allow_cloud).answer
