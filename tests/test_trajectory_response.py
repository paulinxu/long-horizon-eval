import json
import tempfile
import unittest
from pathlib import Path

from recorder.trajectory_response import response


class TestTrajectoryResponse(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def events(self, *events):
        path = self.folder / "events.jsonl"
        path.write_text("".join(json.dumps({"data": data}) + "\n" for data in events))
        return path

    def test_complete_stream_is_authoritative(self):
        final = {
            "output": [{"type": "reasoning", "encrypted_content": "opaque"}],
            "status": "completed",
            "usage": {"input_tokens": 300},
        }
        self.events(
            {"type": "response.output_item.done", "item": {"type": "message"}},
            {"type": "response.completed", "response": final},
            "[DONE]",
        )
        self.assertEqual(response(self.folder, {}), final)

    def test_truncated_completion_keeps_output_and_provider_error(self):
        call = {"type": "function_call", "call_id": "123", "name": "exec_command"}
        self.events(
            {"type": "response.in_progress", "response": {"status": "in_progress", "output": []}},
            {"type": "response.output_item.added", "output_index": 0, "item": call},
            {"type": "response.function_call_arguments.delta", "output_index": 0, "delta": "{"},
            {"type": "response.output_item.done", "output_index": 0, "item": dict(call, arguments="{}")},
            '{"type":"response.completed","resp\n{"error":{"message":"upstream stream truncated"}}',
        )
        result = response(self.folder, {})
        self.assertEqual(result["output"], [dict(call, arguments="{}")])
        self.assertEqual(result["error"]["message"], "upstream stream truncated")
        self.assertEqual(result["status"], "in_progress")
        self.assertNotIn("usage", result)

    def test_partial_stream_keeps_text_and_tool_fragments_once(self):
        path = self.events(
            {"type": "response.reasoning_summary_text.delta", "delta": "A"},
            {"type": "response.reasoning_summary_text.done", "text": "A summary"},
            {"type": "response.reasoning_text.done", "text": "Recorded text"},
            {"type": "response.output_text.delta", "output_index": 1, "delta": "One"},
            {"type": "response.output_text.delta", "output_index": 1, "delta": " two"},
            {"type": "response.custom_tool_call_input.delta", "output_index": 2, "delta": "diff"},
            {"type": "error", "message": "stopped"},
        )
        with path.open("ab") as stream:
            stream.write(b'{"da')
        result = response(self.folder, {"reasoning_summaries": ["A summary"]})
        reasoning, message, call = result["output"]
        self.assertEqual(reasoning["summary"], [{"type": "summary_text", "text": "A summary"}])
        self.assertEqual(reasoning["content"][0]["text"], "Recorded text")
        self.assertEqual(message["content"][0]["text"], "One two")
        self.assertEqual(call, {"type": "custom_tool_call", "input": "diff"})
        self.assertEqual(result["error"]["message"], "stopped")

    def test_missing_or_nonstream_response(self):
        self.assertEqual(
            response(self.folder, {"error": "BrokenPipeError"}),
            {"error": "BrokenPipeError", "output": []},
        )
        path = self.folder / "response.json"
        path.write_text('{"error":{"message":"Denied"}}')
        self.assertEqual(response(self.folder, {})["error"]["message"], "Denied")
        path.write_text('{"output":[{"type":"reasoning","encrypted_content":"opaque"}]}')
        result = response(self.folder, {"reasoning_summaries": ["Plan"]})
        self.assertEqual(
            result["output"],
            [{
                "type": "reasoning",
                "encrypted_content": "opaque",
                "summary": [{"type": "summary_text", "text": "Plan"}],
            }],
        )
