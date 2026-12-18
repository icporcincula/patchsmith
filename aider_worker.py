"""Use only Aider's prompt and parser. Never instantiate its agent or open model-supplied paths."""
from importlib.metadata import version
import json
import sys

from aider.coders.wholefile_coder import WholeFileCoder


class Reader(WholeFileCoder):
    def __init__(self, content, fence):
        self.fence = fence
        self.content = content

    def get_multi_response_content_in_progress(self):
        return self.content

    def get_inchat_relative_files(self):
        # Disable filename guessing, including stripping unknown directories.
        return []

    def abs_root_path(self, path):
        return path


def handle(request):
    fence = request["fence"]
    if "response" not in request:
        prompts = WholeFileCoder.gpt_prompts
        fields = dict(fence=fence, final_reminders="Only edit supplied files.")
        return prompts.main_system.format(**fields) + prompts.system_reminder.format(**fields)
    content = request["response"]
    markers = [line for line in content.splitlines() if line.startswith(fence[0])]
    if len(markers) % 2 or any(line.strip() != fence[1] for line in markers[1::2]):
        raise ValueError("Incomplete Aider file listing.")
    edits = Reader(content, fence).get_edits()
    if len(edits) * 2 != len(markers):
        raise ValueError("Ambiguous Aider file listing.")
    return [[path, "".join(lines)] for path, _, lines in edits]


if __name__ == "__main__":
    try:
        if version("aider-chat") != "0.86.2":
            raise ValueError("Install aider-chat==0.86.2 in PS_AIDER_PYTHON.")
        print(json.dumps({"result": handle(json.load(sys.stdin))}))
    except ValueError as exc:
        print(json.dumps({"error": str(exc)}))
