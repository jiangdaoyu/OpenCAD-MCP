"""Version 1 bridge wire format. Plans and generated artifacts are the only file transfer types."""

import base64
import hashlib
import ipaddress
import json
import os
import re
import ssl
from typing import Annotated, Literal
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_REQUEST = 1 << 20
CHUNK = 384 << 10
MAX_FILE = 128 << 20
OPS = (
    "box",
    "cylinder",
    "translate",
    "instance",
    "assembly",
    "cut",
    "fuse",
    "intersect",
    "sketch",
    "extrude",
    "revolve",
)
FORMATS = ("step", "sldprt", "sldasm", "slddrw", "bmp")
Opaque = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
Name = Annotated[str, Field(pattern=r"^[a-zA-Z_][a-zA-Z0-9_]{0,47}$")]


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Options(Message):
    """Explicit format override replaces plan.exports. The native part is always retained."""

    formats: list[Literal["step", "sldprt", "sldasm", "slddrw", "bmp"]] | None = Field(
        None, min_length=1, max_length=5
    )
    configuration: Name | None = None
    rgb: list[Annotated[float, Field(ge=0, le=1)]] | None = Field(None, min_length=3, max_length=3)
    feature: Literal["solid", "sheet_base", "weldment", "surface"] = "solid"
    view: Literal["front", "top", "right", "isometric"] = "isometric"


class Session(Message):
    session: Opaque


class Submit(Session):
    plan: dict
    options: Options = Field(default_factory=Options)
    request_id: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")] | None = None


FeatureName = Annotated[str, Field(pattern=r"^oc_[0-9]{1,3}_[a-zA-Z][a-zA-Z0-9_]{0,47}$")]
Length = Annotated[float, Field(gt=0, le=1e6)]


class RevisionCheck(Message):
    metric: Literal["x", "y", "z", "area", "volume", "mass"]
    target: float = Field(gt=0)
    tolerance: float = Field(ge=0)


class Revise(Session):
    """Fork a generated part. Feature keys must come from the source job's feature manifest."""

    source_job: Opaque
    source_sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    part: int = Field(0, ge=0, le=31)
    depths_mm: dict[FeatureName, Length] = Field(default_factory=dict, max_length=32)
    radii_mm: dict[FeatureName, Length] = Field(default_factory=dict, max_length=32)
    new_configuration: Name | None = None
    activate_configuration: Name | None = None
    checks: list[RevisionCheck] = Field(min_length=1, max_length=32)
    request_id: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")] | None = None

    @model_validator(mode="after")
    def coherent(self):
        if self.new_configuration and self.activate_configuration:
            raise ValueError("Choose one configuration operation")
        if not (
            self.new_configuration or self.activate_configuration or self.depths_mm or self.radii_mm
        ):
            raise ValueError("No revision requested")
        return self


class Query(Session):
    job: Opaque


class Download(Query):
    name: Annotated[
        str, Field(pattern=r"^(part[0-9]+|assembly|drawing|view)\.(SLDPRT|SLDASM|SLDDRW|bmp|step)$")
    ]
    offset: int = Field(0, ge=0, le=MAX_FILE)


MESSAGES = {
    "capabilities": Message,
    "open": Message,
    "submit": Submit,
    "revise": Revise,
    "status": Query,
    "cancel": Query,
    "download": Download,
    "close": Session,
}


def capabilities() -> dict:
    return {
        "engine": "solidworks-com",
        "protocol": 1,
        "status": "experimental; no certified SOLIDWORKS version",
        "configured": bool(os.getenv("OPENCAD_BRIDGE_TOKEN")),
        "operations": list(OPS),
        "formats": list(FORMATS),
        "limits": {
            "profiles": "XY lines, three-point arcs, polygons, ellipses, circles and rectangles; positive extrusions",
            "arc_extrusion": "single counterclockwise loop or explicit direction [0,0,1]",
            "revolve": "solid only, closed section on one side of directed axis, placed on XY at Z=0, 0 < abs(angle) <= 360 degrees",
            "booleans": "single-solid result per output",
            "assembly": "fixed placement only; flat tree, translation-only instances, no mates",
            "parameters": "resolved values, no live CAD-IR equation links",
            "revisions": "same-session generated solid parts only; extrusion depth, single-circle radius, configuration",
            "licensed_extensions": [],
            "chunk_bytes": CHUNK,
            "request_bytes": MAX_REQUEST,
            "file_bytes": MAX_FILE,
        },
        "actions": {key: model.model_json_schema() for key, model in MESSAGES.items()},
    }


def credentials() -> str:
    token = os.environ.get("OPENCAD_BRIDGE_TOKEN", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{43,128}", token):
        raise ValueError("Set OPENCAD_BRIDGE_TOKEN to a random 32-byte base64url secret without padding")
    return token


def validate_host(host: str, tls: bool) -> None:
    # Literal addresses only. Exclude public, unspecified, link-local and multicast addresses.
    addr = ipaddress.IPv4Address(host)
    if addr.is_loopback:
        return
    networks = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
    if not tls or not any(addr in ipaddress.ip_network(n) for n in networks):
        raise ValueError("Use loopback, or an RFC1918 IPv4 address with TLS")


def request(action: str, data: dict | None = None) -> dict:
    """One authenticated RPC, without ambient HTTP proxies, code, file paths or endpoint overrides."""
    if action not in MESSAGES:
        raise ValueError("Unsupported bridge action")
    payload = MESSAGES[action].model_validate({} if data is None else data).model_dump_json().encode()
    if len(payload) > MAX_REQUEST:
        raise ValueError("Bridge request too large")
    url = urlsplit(os.environ.get("OPENCAD_BRIDGE_URL", "http://127.0.0.1:8765"))
    if (
        url.scheme not in ("http", "https")
        or url.username is not None
        or url.query
        or url.fragment
        or url.path not in ("", "/")
        or not url.hostname
        or not url.port
    ):
        raise ValueError("Set OPENCAD_BRIDGE_URL to scheme://IPv4:port")
    validate_host(url.hostname, url.scheme == "https")
    verify = ssl.create_default_context(cafile=os.getenv("OPENCAD_BRIDGE_CA"))
    headers = {"Authorization": f"Bearer {credentials()}", "Content-Type": "application/json"}
    target = f"{url.scheme}://{url.hostname}:{url.port}/v1/{action}"
    with (
        httpx.Client(verify=verify, trust_env=False, follow_redirects=False, timeout=15) as client,
        client.stream("POST", target, content=payload, headers=headers) as response,
    ):
        buf = bytearray()
        for chunk in response.iter_bytes():
            buf.extend(chunk)
            if len(buf) > 2 * MAX_REQUEST:
                raise ValueError("Oversized bridge response")
        if response.status_code != 200:
            reason = json.loads(buf).get("error", "request rejected")
            raise ValueError(f"Bridge HTTP {response.status_code}: {reason}")
    result = json.loads(buf)
    if not isinstance(result, dict):
        raise TypeError("Invalid bridge response")
    if action == "download":
        block = base64.b64decode(result["base64"], validate=True)
        if hashlib.sha256(block).hexdigest() != result["chunk_sha256"]:
            raise ValueError("Invalid artifact chunk digest")
    return result


def read_artifact(session: str, job: str, name: str) -> bytes:
    """Fetch one bounded artifact in memory and verify the complete download against the job manifest."""
    query = {"session": session, "job": job}
    report = request("status", query)
    manifest = report.get("files", {}).get(name)
    if report["state"] != "done" or not manifest or not 0 < manifest["bytes"] <= MAX_FILE:
        raise ValueError("Unavailable or oversized artifact")
    data = bytearray()
    while len(data) < manifest["bytes"]:
        reply = request("download", {**query, "name": name, "offset": len(data)})
        block = base64.b64decode(reply["base64"], validate=True)
        if reply["offset"] != len(data) or not 0 < len(block) <= CHUNK:
            raise ValueError("Unexpected artifact chunk")
        data.extend(block)
    if len(data) != manifest["bytes"] or hashlib.sha256(data).hexdigest() != manifest["sha256"]:
        raise ValueError("Invalid artifact digest")
    return bytes(data)
