#################################################################################
# The Institute for the Design of Advanced Energy Systems Integrated Platform
# Framework (IDAES IP) was produced under the DOE Institute for the
# Design of Advanced Energy Systems (IDAES).
#
# Copyright (c) 2018-2026 by the software owners: The Regents of the
# University of California, through Lawrence Berkeley National Laboratory,
# National Technology & Engineering Solutions of Sandia, LLC, Carnegie Mellon
# University, West Virginia University Research Corporation, et al.
# All rights reserved.  Please see the files COPYRIGHT.md and LICENSE.md
# for full copyright and license information.
#################################################################################
"""Streaming Messages and Chat Completions adapters. Credentials stay server-side."""

import json
import os
from uuid import uuid4

import httpx

from idaes_studio.contracts.mcp_io import ChatDelta, ChatToolCall
from idaes_studio.mcp.prompts import GUIDANCE


class ProviderError(Exception):
    """A message safe to show in the drawer."""


def get_provider(provider, model):
    if provider == "anthropic":
        return Anthropic(
            model or os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-6"),
            "https://api.anthropic.com/v1",
            os.getenv("ANTHROPIC_API_KEY"),
        )
    if provider == "local":
        return OpenAI(
            model or os.getenv("IDAES_STUDIO_LOCAL_MODEL", "llama3.1"),
            os.getenv("IDAES_STUDIO_LOCAL_BASE_URL", "http://127.0.0.1:11434/v1"),
            os.getenv("IDAES_STUDIO_LOCAL_API_KEY"),
        )
    return OpenAI(
        model or os.getenv("OPENAI_MODEL", "gpt-4.1-mini"),
        os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"),
        os.getenv("OPENAI_API_KEY"),
    )


class _Provider:
    def __init__(self, model, base_url, api_key=None, *, transport=None):
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.transport = transport

    async def _events(self, endpoint, headers, **body):
        async with httpx.AsyncClient(transport=self.transport, timeout=120) as client:
            async with client.stream(
                "POST",
                self.base_url + endpoint,
                headers=headers,
                json=dict(model=self.model, stream=True, **body),
            ) as response:
                if not response.is_success:
                    raise ProviderError(
                        f"Provider returned HTTP {response.status_code}. Check the model and API key."
                    )
                complete = False
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        return
                    event = json.loads(data)
                    if "error" in event:
                        raise ProviderError("The provider reported a streaming error.")
                    if event.get("type") == "message_stop" or any(
                        choice.get("finish_reason")
                        for choice in event.get("choices", [])
                    ):
                        complete = True
                    yield event
                # A closed stream can leave a syntactically valid prefix of a
                # tool call. Never authorize a mutation from an unfinished turn.
                if not complete:
                    raise ProviderError(
                        "Provider stream ended before the response was complete."
                    )


class OpenAI(_Provider):
    async def stream(self, messages, tools):
        headers = {}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        elif self.base_url == "https://api.openai.com/v1":
            raise ProviderError("Set OPENAI_API_KEY on the Studio server.")
        functions = [
            dict(
                type="function",
                function=dict(
                    name=t.name, description=t.description, parameters=t.input_schema
                ),
            )
            for t in tools
        ]
        pending = {}
        async for event in self._events(
            "/chat/completions",
            headers,
            tools=functions,
            messages=[dict(role="system", content=GUIDANCE), *messages],
        ):
            if not event.get("choices"):
                continue
            choice = event["choices"][0]
            if choice.get("finish_reason") in ("length", "content_filter"):
                raise ProviderError("Provider stopped before completing the response.")
            delta = choice["delta"]
            if text := delta.get("content"):
                yield ChatDelta(type="delta", text=text)
            for part in delta.get("tool_calls") or []:
                call = pending.setdefault(
                    part["index"], dict(id="", name="", arguments="")
                )
                if part.get("id"):
                    call["id"] = part["id"]
                function = part.get("function", {})
                call["name"] += function.get("name") or ""
                call["arguments"] += function.get("arguments") or ""
        for call in pending.values():
            yield ChatToolCall(
                type="tool_call",
                call_id=call["id"] or uuid4().hex,
                name=call["name"],
                arguments=json.loads(call["arguments"] or "{}"),
            )

    def append_results(self, messages, text, calls, results):
        messages.append(
            dict(
                role="assistant",
                content=text or None,
                tool_calls=[
                    dict(
                        id=c.call_id,
                        type="function",
                        function=dict(name=c.name, arguments=json.dumps(c.arguments)),
                    )
                    for c in calls
                ],
            )
        )
        messages.extend(
            dict(role="tool", tool_call_id=r.call_id, content=json.dumps(r.result))
            for r in results
        )


class Anthropic(_Provider):
    async def stream(self, messages, tools):
        if not self.api_key:
            raise ProviderError("Set ANTHROPIC_API_KEY on the Studio server.")
        headers = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"}
        definitions = [
            dict(name=t.name, description=t.description, input_schema=t.input_schema)
            for t in tools
        ]
        async for event in self._events(
            "/messages",
            headers,
            system=GUIDANCE,
            messages=messages,
            tools=definitions,
            max_tokens=4096,
        ):
            if event["type"] == "content_block_start":
                block = event["content_block"]
                arguments = ""
            elif event["type"] == "content_block_delta":
                delta = event["delta"]
                if delta["type"] == "text_delta":
                    yield ChatDelta(type="delta", text=delta["text"])
                elif delta["type"] == "input_json_delta":
                    arguments += delta["partial_json"]
            elif event["type"] == "content_block_stop" and block["type"] == "tool_use":
                yield ChatToolCall(
                    type="tool_call",
                    call_id=block["id"],
                    name=block["name"],
                    arguments=json.loads(arguments) if arguments else block["input"],
                )
            elif (
                event["type"] == "message_delta"
                and event["delta"].get("stop_reason") == "max_tokens"
            ):
                raise ProviderError("Provider stopped before completing the response.")

    def append_results(self, messages, text, calls, results):
        blocks = [dict(type="text", text=text)] if text else []
        blocks.extend(
            dict(type="tool_use", id=c.call_id, name=c.name, input=c.arguments)
            for c in calls
        )
        messages.append(dict(role="assistant", content=blocks))
        messages.append(
            dict(
                role="user",
                content=[
                    dict(
                        type="tool_result",
                        tool_use_id=r.call_id,
                        content=json.dumps(r.result),
                    )
                    for r in results
                ],
            )
        )
