"""Loads config.toml and the secrets in .env."""

import os
import tomllib
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


class ConfigError(Exception):
    """A setting or key is missing."""


def load_config() -> dict:
    load_dotenv(ROOT / ".env")
    with open(ROOT / "config.toml", "rb") as file:
        return tomllib.load(file)


def secret(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ConfigError(f"{name} is missing. Add it to the .env file.")
    return value
