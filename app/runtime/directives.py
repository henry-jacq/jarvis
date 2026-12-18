"""
Parser for the text directives agents use to request tools and propose memories:

    TOOL: read_project_file({"file_path": "README.md"})
    TOOL: git_diff()
    MEMORY: {"scope": "project", "key": "db", "content": "Uses MySQL 8"}

Arguments are parsed with a real JSON decoder (so nested objects, parentheses and
braces inside strings work). Malformed directives are reported as errors instead of
being executed with empty arguments.
"""
import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List

MAX_TOOL_CALLS_PER_TURN = 10

_TOOL_RE = re.compile(r"TOOL:\s*([A-Za-z_][A-Za-z0-9_]*)\s*\(")
_MEMORY_RE = re.compile(r"MEMORY:\s*")
_DECODER = json.JSONDecoder()


@dataclass
class ToolCall:
    name: str
    args: Dict[str, Any]


@dataclass
class ParsedDirectives:
    tool_calls: List[ToolCall] = field(default_factory=list)
    memories: List[Dict[str, Any]] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)


def parse_directives(text: str) -> ParsedDirectives:
    parsed = ParsedDirectives()
    if not text:
        return parsed

    for m in _TOOL_RE.finditer(text):
        name = m.group(1)
        rest = text[m.end():].lstrip()
        if rest.startswith(")"):
            parsed.tool_calls.append(ToolCall(name, {}))
        else:
            try:
                obj, end = _DECODER.raw_decode(rest)
            except ValueError as e:
                parsed.errors.append(f"TOOL {name}: arguments are not valid JSON ({e.msg}).")
                continue
            if not isinstance(obj, dict):
                parsed.errors.append(f"TOOL {name}: arguments must be a JSON object.")
                continue
            if not rest[end:].lstrip().startswith(")"):
                parsed.errors.append(f"TOOL {name}: missing closing ')' after arguments.")
                continue
            parsed.tool_calls.append(ToolCall(name, obj))

        if len(parsed.tool_calls) >= MAX_TOOL_CALLS_PER_TURN:
            parsed.errors.append(f"More than {MAX_TOOL_CALLS_PER_TURN} tool calls in one turn; extra calls ignored.")
            break

    for m in _MEMORY_RE.finditer(text):
        rest = text[m.end():]
        try:
            obj, _ = _DECODER.raw_decode(rest)
        except ValueError as e:
            parsed.errors.append(f"MEMORY: proposal is not valid JSON ({e.msg}).")
            continue
        if not isinstance(obj, dict):
            parsed.errors.append("MEMORY: proposal must be a JSON object.")
            continue
        parsed.memories.append(obj)

    return parsed
