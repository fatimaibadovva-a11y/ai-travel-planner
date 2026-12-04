"""A scripted chat model for graph tests: no network, deterministic, records every prompt."""

from collections.abc import Sequence
from typing import Any

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable, RunnableLambda
from pydantic import BaseModel, Field


class ScriptedLLM(BaseChatModel):
    """``chat``: replies for plain/tool-calling calls, in order.
    ``structured``: per schema class name, the objects (or dicts) to return, in order.
    """

    chat: list[AIMessage] = Field(default_factory=list)
    structured: dict[str, list[Any]] = Field(default_factory=dict)
    seen: list[list[BaseMessage]] = Field(default_factory=list)
    bound_tools: list[list[str]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.seen.append(list(messages))
        if not self.chat:
            raise AssertionError("ScriptedLLM: no chat reply left")
        return ChatResult(generations=[ChatGeneration(message=self.chat.pop(0))])

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> "ScriptedLLM":
        self.bound_tools.append([getattr(tool, "name", str(tool)) for tool in tools])
        return self

    def with_structured_output(  # type: ignore[override]
        self, schema: type[BaseModel], include_raw: bool = False, **kwargs: Any
    ) -> Runnable:
        def respond(messages: list[BaseMessage]) -> Any:
            self.seen.append(list(messages))
            queue = self.structured.get(schema.__name__) or []
            if not queue:
                raise AssertionError(f"ScriptedLLM: no {schema.__name__} left")
            item = queue.pop(0)
            parsed = schema.model_validate(item) if isinstance(item, dict) else item
            if include_raw:
                return {"raw": AIMessage(""), "parsed": parsed, "parsing_error": None}
            return parsed

        return RunnableLambda(respond)


def tool_call(name: str, args: dict[str, Any], call_id: str) -> dict[str, Any]:
    return {"name": name, "args": args, "id": call_id, "type": "tool_call"}
