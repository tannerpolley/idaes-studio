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
"""Messages on the private Unix socket between Studio and its model worker."""

from socket import socket
from struct import Struct
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    TypeAdapter,
    model_validator,
)


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


JsonObject = dict[str, JsonValue]
Revision = Annotated[int, Field(ge=0)]


class ErrorDetail(Contract):
    code: Literal[
        "REV_CONFLICT",
        "JOB_RUNNING",
        "VALIDATION_ERROR",
        "BUILD_ERROR",
        "SOLVE_FAILED",
        "CANCELLED",
        "EXEC_DISABLED",
        "INTERNAL_ERROR",
    ]
    message: str
    details: JsonObject = {}


class WorkerHello(Contract):
    type: Literal["hello"]
    pid: int = Field(gt=0)
    generation: Revision
    version: str


class IpoptIterationRow(Contract):
    iter: Revision
    obj: float
    inf_pr: float
    inf_du: float
    lg_mu: float | None = None
    d_norm: float | None = None
    lg_rg: float | None = None
    alpha_du: float | None = None
    alpha_pr: float | None = None
    ls: Revision | None = None
    restoration: bool = False


class JobProgress(Contract):
    job_id: str
    stage: str
    message: str | None = None
    iterations: list[IpoptIterationRow] = []


class KernelRequest(Contract):
    type: Literal["request"]
    request_id: str
    method: str
    params: JsonObject = {}


class KernelResponse(Contract):
    type: Literal["response"]
    request_id: str
    ok: bool
    result: JsonValue = None
    error: ErrorDetail | None = None

    @model_validator(mode="after")
    def check_status(self):
        if self.ok == (self.error is not None):
            raise ValueError("Only failed responses require an error")
        return self


class KernelEvent(Contract):
    type: Literal["event"]
    event: str
    payload: JobProgress | JsonObject = Field(union_mode="left_to_right")
    request_id: str | None = None

    @model_validator(mode="after")
    def check_progress(self):
        if self.event == "progress" and not isinstance(self.payload, JobProgress):
            raise ValueError("Progress events require a JobProgress payload")
        return self


KernelMessage = Annotated[
    WorkerHello | KernelRequest | KernelResponse | KernelEvent,
    Field(discriminator="type"),
]
_MESSAGE = TypeAdapter(KernelMessage)
_LENGTH = Struct("!I")
MAX_FRAME_BYTES = 16 * 1024 * 1024


def encode_frame(message: KernelMessage) -> bytes:
    """Return one complete frame for socket.sendall."""
    data = _MESSAGE.dump_json(message, warnings="error")
    if len(data) > MAX_FRAME_BYTES:
        raise ValueError("Kernel frame exceeds 16 MiB")
    return _LENGTH.pack(len(data)) + data


def _receive(sock: socket, size: int) -> bytearray:
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise EOFError("Kernel socket closed while reading frame")
        data.extend(chunk)
    return data


def read_frame(sock: socket) -> KernelMessage:
    """Read exactly one frame, checking the limit before reading its payload."""
    (size,) = _LENGTH.unpack(_receive(sock, _LENGTH.size))
    if size > MAX_FRAME_BYTES:
        raise ValueError("Kernel frame exceeds 16 MiB")
    return _MESSAGE.validate_json(_receive(sock, size))
