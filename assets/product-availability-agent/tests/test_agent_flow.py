"""End-to-end flow: agent graph + analytics tool + mocked MCP tools, with a scripted (fake) LLM."""
from typing import Any

import pytest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, ToolMessage

pytestmark = pytest.mark.usefixtures("add_agent_to_path")


class ScriptedLLM(FakeMessagesListChatModel):
    """Fake chat model that supports tool binding and replays scripted messages."""

    def bind_tools(self, tools: Any, **kwargs: Any):  # noqa: ARG002 - tools are not needed by the fake
        return self


async def test_agent_answers_risk_question_with_analytics_tool():
    from agent import SampleAgent
    from analytics import get_analytics_tools
    from mcp_providers.agw import get_mcp_tools

    mcp = await get_mcp_tools()
    tools = [*mcp, *get_analytics_tools(mcp)]

    agent = SampleAgent()
    agent.llm = ScriptedLLM(responses=[
        AIMessage(content="", tool_calls=[{"name": "analyze_supply_demand_risk", "args": {"top_n": 5}, "id": "c1"}]),
        AIMessage(content="## P002 is critical\nOpen demand 5 AU with no stock or incoming supply."),
    ])

    result = await agent._invoke(tools, "system", "Which products are at risk of running out?", "ctx-1")
    msgs = result["messages"]
    tool_msgs = [m for m in msgs if isinstance(m, ToolMessage)]
    assert tool_msgs and '"critical: no stock or supply"' in tool_msgs[0].content
    assert msgs[-1].content.startswith("## P002 is critical")

    final = await agent.invoke("Which products are at risk?", "ctx-2", tools=tools)
    assert final.status in ("completed", "error")
