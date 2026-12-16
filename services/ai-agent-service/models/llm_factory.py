"""Legacy audit factory backed by the local-first gateway."""
from models.gateway import Gateway


def get_llm():
    return Gateway()
