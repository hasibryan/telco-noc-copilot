"""Our tools as an MCP server, for Claude Code or any other MCP client.

    python server.py    # waits silently on stdin: a client starts it, not a person

stdout carries the protocol, so nothing here may print.
"""
import functools

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

import guardrails
import toolsmith
import tools as network
from agent import RULES, TOOLS

mcp = MCPServer("telco-noc", log_level="WARNING", instructions=f"""Find the root cause of faults in a (synthetic) LTE network.

1. Call start_investigation first, once per question.
2. {RULES}
3. Before you report a cause, call check_diagnosis. Never present a diagnosis that did not pass.""")

# What the tools returned in this investigation. The server keeps it, so a client cannot invent it.
# ponytail: one investigation per process. That suits stdio, where each client starts its own
# server. Serving many clients over HTTP needs one of these, and one clock, per session.
case = None


def expose(fn):
    """Publish one of our tools, recording what it returns as evidence."""
    @functools.wraps(fn)
    def recorded(**args):
        if case is None:
            raise ToolError("Call start_investigation first.")
        try:
            result = fn(**args)
        except ValueError as e:  # ToolError is the kind whose message the client gets to read
            raise ToolError(str(e)) from None
        case["runbooks" if fn.__name__ == "search_runbooks" else "network"] += result + "\n"
        return result

    mcp.add_tool(recorded, annotations=ToolAnnotations(read_only_hint=True), structured_output=False)


@mcp.tool(structured_output=False)
def start_investigation(time: str) -> str:
    """Start a new investigation and forget the previous one. time is the current moment in the
    question, YYYY-MM-DD HH:MM: no tool will show anything later than that."""
    global case
    network.NOW = None  # otherwise the old clock would limit the new one
    try:
        network.NOW = network._time(time)
    except ValueError as e:
        case = None
        raise ToolError(str(e)) from None
    case = {"network": "", "runbooks": "", "failures": 0}
    return f"Started. The clock stands at {network.NOW:{network.FMT}}."


@mcp.tool(structured_output=False)
def check_diagnosis(root_cause: str, location: str, evidence: str, runbook: str, next_step: str) -> str:
    """Check a diagnosis against what the tools returned, before you report it. evidence: the
    alarms, times and KPI values you saw. runbook: its number, for example RB-01, or none.
    A pass means the answer agrees with the evidence, not that it is proven."""
    if case is None:
        raise ToolError("Call start_investigation first.")
    fields = dict(zip(guardrails.FIELDS, (root_cause, location, evidence, runbook, next_step)))
    if case["failures"] < 2:  # the agent gets one correction, so a client does too
        found = guardrails.problems(fields, case["network"], case["runbooks"])
        if not found:
            return "PASSED"
        case["failures"] += 1
        if case["failures"] < 2:
            return "FAILED: " + "; ".join(found) + ". Correct it, using only what the tools returned."
    return "NEEDS HUMAN REVIEW: the diagnosis failed twice. Say so, and do not present it as the cause."


for tool in [*TOOLS, *toolsmith.load()]:
    expose(tool)

if __name__ == "__main__":
    mcp.run()
