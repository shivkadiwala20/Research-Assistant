"""The single LLM factory (design rule: only this file knows the model endpoint).

`get_llm(role)` returns a ChatOpenAI pointed at any OpenAI-compatible server
(Ollama, vLLM, a university server) or, in tests and the offline demo, a FakeLLM.
`call_structured` is how every agent talks to a model: structured output into a
Pydantic model, one retry with the validation error, then give up and log.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, ValidationError

from kyudo.config import Settings
from kyudo.prompts import extract_data

# Roles whose job is small (ranking, summarising) may use LLM_MODEL_SMALL.
SMALL_MODEL_ROLES = {"research", "evidence_checker"}


class FakeLLM:
    """Deterministic stand-in for a chat model, keyed by role.

    It reads the JSON inside the prompt's <data> block and passes it to a
    responder function that returns the "model answer" as a dict. No network,
    same answer every time, so tests can assert exact behaviour.
    """

    def __init__(self, role: str, responder: Callable[[Any], dict] | None = None):
        self.role = role
        if responder is None:
            from kyudo.fake_llm import FAKE_RESPONDERS  # local import avoids a cycle

            responder = FAKE_RESPONDERS[role]
        self.responder = responder

    def with_structured_output(self, schema: type[BaseModel], *, include_raw: bool = False, **_):
        return _FakeStructured(self.responder, schema, include_raw)


@dataclass
class _FakeStructured:
    responder: Callable[[Any], dict]
    schema: type[BaseModel]
    include_raw: bool

    async def ainvoke(self, messages: Sequence[Any]) -> Any:
        text = "\n".join(_message_text(m) for m in messages)
        answer = self.responder(extract_data(text))
        raw = AIMessage(content=json.dumps(answer, default=str))
        try:
            parsed, error = self.schema.model_validate(answer), None
        except ValidationError as exc:
            parsed, error = None, exc
        if self.include_raw:
            return {"raw": raw, "parsed": parsed, "parsing_error": error}
        if error:
            raise error
        return parsed


def _message_text(message: Any) -> str:
    if isinstance(message, BaseMessage):
        return str(message.content)
    if isinstance(message, tuple):
        return str(message[1])
    return str(message)


def get_llm(role: str, settings: Settings) -> ChatOpenAI | FakeLLM:
    """Return the chat model for an agent role. The only place the endpoint is read."""
    if settings.use_fake_llm:
        return FakeLLM(role)
    model = settings.llm_model
    if role in SMALL_MODEL_ROLES and settings.llm_model_small:
        model = settings.llm_model_small
    return ChatOpenAI(
        base_url=settings.llm_base_url,
        api_key=settings.llm_api_key,
        model=model,
        temperature=0,  # same input -> (nearly) same output; easier to debug
        timeout=120,
        max_retries=1,
    )


@dataclass
class StructuredResult:
    value: BaseModel | None
    calls: list[dict] = field(default_factory=list)  # one record per LLM request


async def call_structured(
    role: str,
    schema: type[BaseModel],
    messages: list,
    settings: Settings,
    llm: Any | None = None,
) -> StructuredResult:
    """Ask the model for `schema`. Retry once with the error; then return None.

    Each attempt is recorded (role, ok, duration, tokens if the server reports
    them) so a run can report how many LLM calls it made and what they cost.
    """
    llm = llm or get_llm(role, settings)
    # json_schema = constrained decoding (Ollama, vLLM, OpenAI). Measured in phase 7:
    # qwen2.5-7B with function_calling echoes its input as the tool arguments; with
    # json_schema it answers. function_calling stays available for servers without it.
    method = {} if isinstance(llm, FakeLLM) else {"method": settings.llm_structured_method}
    structured = llm.with_structured_output(schema, include_raw=True, **method)
    result = StructuredResult(value=None)
    attempt_messages = list(messages)

    for attempt in (1, 2):
        start = time.perf_counter()
        error: str | None = None
        out: dict = {}
        try:
            out = await structured.ainvoke(attempt_messages)
            if out.get("parsing_error") or out.get("parsed") is None:
                error = str(out.get("parsing_error") or "model returned no structured answer")
        except Exception as exc:  # network errors, server-side validation errors
            error = f"{type(exc).__name__}: {exc}"
        usage = getattr(out.get("raw"), "usage_metadata", None) or {}
        result.calls.append(
            {
                "role": role,
                "attempt": attempt,
                "ok": error is None,
                "duration_s": round(time.perf_counter() - start, 3),
                "input_tokens": usage.get("input_tokens"),
                "output_tokens": usage.get("output_tokens"),
                "error": error[:300] if error else None,
            }
        )
        if error is None:
            result.value = out["parsed"]
            return result
        # Retry once, telling the model exactly what was wrong.
        attempt_messages = [
            *messages,
            HumanMessage(
                content=f"Your previous answer was invalid: {error[:800]}\n"
                "Answer again with valid JSON that matches the schema exactly."
            ),
        ]
    return result
