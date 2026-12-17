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
"""Run each drawer turn as an authenticated client of the mounted MCP endpoint."""

from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
import httpx2
from pydantic import BaseModel, Field

from idaes.studio.contracts.mcp_io import ChatDone, ChatError, ChatToolResult
from . import providers

_MAX_CALLS = 20


class _Line(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class _Turn(BaseModel):
    message: str = Field(min_length=1)
    messages: list[_Line] = []
    provider: Literal["anthropic", "openai", "local"] = "anthropic"
    model: str | None = None


def _client(request, actor):
    # ASGI still traverses StudioGuard, the /mcp mount and the MCP protocol.
    # Keep the bearer on this app even when a custom LLM endpoint is selected.
    def http_client(**kwargs):
        return httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=request.app), **kwargs
        )

    transport = StreamableHttpTransport(
        request.app.state.server_info["mcp_url"],
        headers={
            "Authorization": request.headers["authorization"],
            "X-Studio-Actor": f"chat:{actor}",
        },
        httpx_client_factory=http_client,
    )
    return Client(transport)


async def _events(request, body, provider_factory):
    count = 0
    messages = [line.model_dump() for line in body.messages]
    messages.append(dict(role="user", content=body.message))
    try:
        provider = provider_factory(body.provider, body.model)
        async with _client(request, provider.model) as client:
            tools = await client.list_tools()
            while True:
                text, calls, results = "", [], []
                async for item in provider.stream(messages, tools):
                    if item.type == "delta":
                        text += item.text
                        yield item
                    else:
                        calls.append(item)
                if not calls:
                    break
                for call in calls:
                    if count >= _MAX_CALLS:
                        raise providers.ProviderError(
                            "Reached the 20 tool calls per turn limit."
                        )
                    count += 1
                    yield call
                    response = await client.call_tool(
                        call.name, call.arguments, raise_on_error=False
                    )
                    result = response.structured_content
                    if result is None:
                        result = [
                            block.model_dump(mode="json") for block in response.content
                        ]
                    event = ChatToolResult(
                        type="tool_result", call_id=call.call_id, result=result
                    )
                    results.append(event)
                    yield event
                provider.append_results(messages, text, calls, results)
    except Exception as exc:
        # Provider responses, SDK exceptions and tracebacks may contain secrets.
        message = (
            str(exc)
            if isinstance(exc, providers.ProviderError)
            else "Chat failed. Check the provider and local MCP connection."
        )
        yield ChatError(
            type="error", error=dict(code="INTERNAL_ERROR", message=message)
        )
    yield ChatDone(type="done", tool_calls=count)


def create_router(service, *, provider_factory=None):
    from . import build

    router = APIRouter()
    router.include_router(build.create_router(service, provider_factory=provider_factory))

    @router.post("/api/chat")
    async def chat(body: _Turn, request: Request):
        async def stream():
            async for event in _events(
                request, body, provider_factory or providers.get_provider
            ):
                yield f"data: {event.model_dump_json()}\n\n"

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache"},
        )

    return router
