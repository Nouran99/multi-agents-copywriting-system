"""Turns Python functions into tools that a model can call."""

import inspect
import json
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Any, get_type_hints

from pydantic import BaseModel, ConfigDict, ValidationError, create_model


class ToolError(Exception):
    """A tool failed in a way the model should read and react to."""


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    arguments: type[BaseModel]
    run: Callable[..., Awaitable[Any]]


def tool(function: Callable[..., Awaitable[Any]]) -> Tool:
    """Build a tool from an async function's name, docstring and type hints.

    @tool
    async def search_news(query: Annotated[str, Field(description="What to look for")]) -> list[dict]:
        '''Find news from the last 7 days.'''
    """
    hints = get_type_hints(function, include_extras=True)
    fields = {}
    for name, parameter in inspect.signature(function).parameters.items():
        required = parameter.default is parameter.empty
        fields[name] = (hints[name], ... if required else parameter.default)
    arguments = create_model(function.__name__, __config__=ConfigDict(extra="forbid"), **fields)
    return Tool(function.__name__, inspect.getdoc(function) or "", arguments, function)


class Toolbox:
    """The tools one agent may use. It checks every call before running it."""

    def __init__(self, tools: Iterable[Tool]):
        self._tools: dict[str, Tool] = {}
        for item in tools:
            if item.name in self._tools:
                raise ValueError(f"Two tools are named {item.name}.")
            self._tools[item.name] = item

    def __contains__(self, name: str) -> bool:
        return name in self._tools

    def schemas(self) -> list[dict]:
        return [schema(item.name, item.description, item.arguments) for item in self._tools.values()]

    async def call(self, name: str, raw_arguments: str) -> str:
        """Run a tool. Expected failures become text the model can act on; bugs are raised."""
        try:
            if name not in self._tools:
                raise ToolError(f"There is no tool named {name}. Available: {', '.join(self._tools) or 'none'}.")
            chosen = self._tools[name]
            arguments = parse(chosen.arguments, raw_arguments)
            result = await chosen.run(**{field: getattr(arguments, field) for field in chosen.arguments.model_fields})
        except ToolError as error:
            return f"ERROR: {error}"
        return as_text(result)


def schema(name: str, description: str, arguments: type[BaseModel]) -> dict:
    """Describe a tool in the format of the Chat Completions API."""
    return {
        "type": "function",
        "function": {"name": name, "description": description, "parameters": arguments.model_json_schema()},
    }


def parse(model: type[BaseModel], raw: str) -> Any:
    """Read a model's JSON arguments, or explain what is wrong with them."""
    try:
        return model.model_validate_json(raw or "{}")
    except ValidationError as error:
        problems = [
            f"{'.'.join(map(str, item['loc'])) or 'arguments'}: {item['msg']}"
            for item in error.errors(include_url=False, include_input=False)
        ]
        raise ToolError("Invalid arguments. " + "; ".join(problems)) from error


def as_text(result: Any) -> str:
    if isinstance(result, str):
        return result
    if isinstance(result, BaseModel):
        return result.model_dump_json()
    return json.dumps(result, ensure_ascii=False)
