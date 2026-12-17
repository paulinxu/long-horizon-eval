"""Read a recorded Responses API reply, including interrupted streams."""

import json
from collections import deque
from pathlib import Path


def _events(lines):
    for line in lines:
        try:
            row = json.loads(line)
            data = row.get("data") if isinstance(row, dict) else None
            if isinstance(data, str):
                # A truncated SSE payload can end with a separate JSON error.
                data = json.loads(data.rsplit("\n", 1)[-1])
        except ValueError:
            continue  # [DONE] or a partially written line
        if isinstance(data, dict):
            yield data


def _fragment(items, event):
    """Keep unfinished text and calls until a complete item supersedes them."""
    kind, _, stage = event["type"].removeprefix("response.").rpartition(".")
    if stage not in ("delta", "done") or (stage == "delta" and "delta" not in event):
        return
    index = event.get("output_index", 0)
    if kind in ("function_call_arguments", "custom_tool_call_input"):
        tool, field = kind.rsplit("_", 1)
        target = items.setdefault(index, {"type": tool})
    elif kind in ("output_text", "reasoning_text", "reasoning_summary_text"):
        summary = kind == "reasoning_summary_text"
        item = items.setdefault(index, {"type": "message" if kind == "output_text" else "reasoning"})
        parts = item.setdefault("summary" if summary else "content", [])
        position = event.get("summary_index" if summary else "content_index", 0)
        if position == len(parts):
            parts.append({"type": "summary_text" if summary else kind})
        if not 0 <= position < len(parts):
            return
        target, field = parts[position], "text"
    else:
        return
    if stage == "delta":
        target[field] = target.get(field, "") + event["delta"]
    elif field in event:
        target[field] = event[field]


def _recover(events):
    result, items = {}, {}
    for event in events:
        kind = event.get("type", "")
        if isinstance(event.get("response"), dict):
            result = event["response"]
        elif kind == "error" or event.get("error"):
            result["error"] = event.get("error") or event
        elif kind in ("response.output_item.added", "response.output_item.done") and event.get("item"):
            items[event.get("output_index", len(items))] = event["item"]
        elif kind.startswith("response."):
            _fragment(items, event)
    if not result.get("output"):
        result["output"] = [items[i] for i in sorted(items)]
    return result


def _stream(path):
    with path.open("rb") as stream:
        # The last event before an optional [DONE] usually has the whole reply.
        # Avoid decoding thousands of individual deltas in this common case.
        for event in _events(deque(stream, maxlen=2)):
            result = event.get("response")
            if event.get("type") == "response.completed" and isinstance(result, dict) and result.get("output"):
                return result
        stream.seek(0)
        return _recover(_events(stream))


def response(directory: Path, metadata: dict) -> dict:
    """Prefer the complete provider response. Never infer usage or decrypt items."""
    body = directory / "response.json"
    events = directory / "events.jsonl"
    if body.is_file() and not body.is_symlink():
        try:
            result = json.loads(body.read_bytes())
        except ValueError:
            result = {"error": "Unreadable response.json"}
        if not isinstance(result, dict):
            result = {"error": result}
    else:
        result = _stream(events) if events.is_file() and not events.is_symlink() else {}

    if not result.get("error") and metadata.get("error"):
        result["error"] = metadata["error"]
    if not isinstance(result.get("output"), list):
        result["output"] = []
    summaries = metadata.get("reasoning_summaries")
    if summaries:
        output = result["output"]
        reasoning = [item for item in output if item.get("type") == "reasoning"]
        if not reasoning:
            reasoning.append({"type": "reasoning"})
            output.insert(0, reasoning[0])
        if not any(item.get("summary") for item in reasoning):
            reasoning[0]["summary"] = [{"type": "summary_text", "text": text} for text in summaries]
    return result
