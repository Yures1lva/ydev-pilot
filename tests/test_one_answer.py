"""One answer of the model clears the calculator and does the whole sum."""

import json
from typing import Any

import pytest

from calculator import calculator, display
from test_only_window import Remote, ask, start  # noqa: F401
from ydev_pilot import api
from ydev_pilot.interfaces import BrainReply

PLAN = ["C", "AC", *"15+25="]


class Planner(Remote):
    """Gives a whole plan in its first answer, and then says that it is done."""

    def step(self, messages: list[Any], tools: list[Any], **options: Any) -> BrainReply:
        self.sent.append((messages, tools))
        if len(self.sent) == 1:
            calls = [{"name": "click", "arguments": {"target": key}} for key in PLAN]
        else:
            calls = [{"name": "done", "arguments": {"summary": "40"}}]
        return BrainReply(tool_calls=[{"function": call} for call in calls])


@pytest.mark.parametrize("before", ["", "7", "15+20", "15+20="])
def test_clearing_and_the_sum_come_in_one_answer(start, before: str) -> None:  # noqa: F811
    brain = Planner()
    desk = start(brain, approve_all=False)
    pane = calculator()
    for key in before:
        next(c for c in pane.controls if c.name == key).act()
    desk.panes[:], desk.active = [pane], pane
    api._get_runtime().config["auto"] = True
    result: dict[str, Any]
    result, _ = ask("faça 15+25 na calculadora")
    assert result["ok"], result
    assert display(pane) == "40"
    # A key that does not react is looked for in the picture. That is no new plan.
    planned = [messages for messages, tools in brain.sent if tools]
    assert len(planned) == 2
    assert "Whatever the window shows is from before" in json.dumps(brain.sent[0][0])
