"""Expose the DocGuard application name to ADK Web for event inspection."""

from collections.abc import AsyncIterator

from google.adk.agents import BaseAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event
from google.genai import types


class DocGuardEventsAgent(BaseAgent):
    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncIterator[Event]:
        yield Event(
            author=self.name,
            content=types.Content(
                role="model",
                parts=[types.Part(text="请在 DocGuard 发起审核，并从对应任务打开 ADK Events。")],
            ),
        )


root_agent = DocGuardEventsAgent(name="docguard")
