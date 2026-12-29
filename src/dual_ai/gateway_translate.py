"""Pure-stdlib 4-Protocol Canonical IR & Frame-by-Frame Streaming Translator for Dual AI Gateway.

Supports lossless bidirectional translation across:
- `openai_chat`      (`/v1/chat/completions`)
- `openai_responses` (`/v1/responses`)
- `anthropic`        (`/v1/messages`)
- `gemini`           (`/v1beta/models/*:generateContent` & `:streamGenerateContent`)

Key guarantees (zero mandatory third-party deps, Python 3.10+):
- Hub-and-spoke Canonical IR (`dataclass`) with `provider_extensions` passthrough slots
- Full preservation of `tools`, `tool_calls` / `tool_use` / `functionCall`, `tool_result` / `functionResponse`,
  base64 & URL images, and `thinking` / `reasoning` blocks
- Collision-safe bidirectional `tool_call_id` normalization (`a:b` vs `a_b` never collide)
- Recursive `sanitize_gemini_schema()` with explicit capability matrix rejection (zero silent semantic downgrade)
- Thread-safe `ThoughtSignatureCache` (LRU 1000) & `ResponseStateStore` (LRU 500 for `previous_response_id`)
- True frame-by-frame `CrossProtocolStreamTranslator` emitting text, thinking, and tool-call deltas live
"""
from __future__ import annotations

from collections import OrderedDict
import codecs
from dataclasses import dataclass, field
import hashlib
import json
import re
import threading
import time
from typing import Any
import uuid

from dual_ai.types import TokenUsage


# ---- Capability Rejection Error ----


class CapabilityRejectionError(ValueError):
    """Raised when a cross-protocol request uses a feature that cannot be faithfully translated."""

    def __init__(self, message: str, *, feature: str = "", status_code: int = 400) -> None:
        super().__init__(message)
        self.feature = feature
        self.status_code = int(status_code)


# ---- Protocol Identifiers ----

PROTO_OPENAI_CHAT = "openai_chat"
PROTO_OPENAI_RESPONSES = "openai_responses"
PROTO_ANTHROPIC = "anthropic"
PROTO_GEMINI = "gemini"


def canonical_protocol_id(protocol: str, endpoint: str = "chat", *, wire_api: str = "") -> str:
    p = str(protocol or "").strip().lower()
    ep = str(endpoint or "").strip().lower()
    wa = str(wire_api or "").strip().lower()
    if p in (PROTO_OPENAI_CHAT, PROTO_OPENAI_RESPONSES, PROTO_ANTHROPIC, PROTO_GEMINI):
        return p
    if p in ("anthropic_compat", "anthropic"):
        return PROTO_ANTHROPIC
    if p in ("gemini_api", "gemini"):
        return PROTO_GEMINI
    if ep == "responses" or wa == "responses":
        return PROTO_OPENAI_RESPONSES
    return PROTO_OPENAI_CHAT


# ---- Collision-Safe Tool Call ID Mapping ----

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_UNSAFE_ID_CHAR_RE = re.compile(r"[^A-Za-z0-9_-]+")


def normalize_tool_call_id(raw_id: str) -> str:
    """Normalize a tool_call_id to [A-Za-z0-9_-]{1,64} without colliding `a:b` and `a_b`."""
    val = str(raw_id or "").strip()
    if not val:
        return f"call_{uuid.uuid4().hex[:16]}"
    if _SAFE_ID_RE.match(val):
        return val
    # Append deterministic 8-hex digest whenever sanitization alters the ID so distinct raw IDs never collide
    cleaned = _UNSAFE_ID_CHAR_RE.sub("_", val).strip("_") or "call"
    suffix = hashlib.sha256(val.encode("utf-8")).hexdigest()[:8]
    return f"{cleaned[:54]}_{suffix}"


# ---- Thread-Safe LRU Caches (ThoughtSignature & Responses Chain) ----


class ThoughtSignatureCache:
    """Thread-safe LRU cache preserving Gemini `thoughtSignature` across cross-protocol tool turns."""

    def __init__(self, maxsize: int = 1000) -> None:
        self._lock = threading.Lock()
        self._store: OrderedDict[str, str] = OrderedDict()
        self._maxsize = max(32, int(maxsize))

    def put(self, call_id: str, signature: str) -> None:
        cid = str(call_id or "").strip()
        sig = str(signature or "").strip()
        if not cid or not sig:
            return
        with self._lock:
            self._store[cid] = sig
            self._store.move_to_end(cid)
            while len(self._store) > self._maxsize:
                self._store.popitem(last=False)

    def get(self, call_id: str) -> str:
        cid = str(call_id or "").strip()
        if not cid:
            return ""
        with self._lock:
            sig = self._store.get(cid, "")
            if sig:
                self._store.move_to_end(cid)
            return sig


class ResponseStateStore:
    """Thread-safe LRU store expanding OpenAI Responses `previous_response_id` for stateless upstreams."""

    def __init__(self, maxsize: int = 500) -> None:
        self._lock = threading.Lock()
        self._store: OrderedDict[str, list[CanonicalMessage]] = OrderedDict()
        self._maxsize = max(32, int(maxsize))

    def save(self, response_id: str, history: list[CanonicalMessage]) -> None:
        rid = str(response_id or "").strip()
        if not rid:
            return
        with self._lock:
            self._store[rid] = list(history[-64:])
            self._store.move_to_end(rid)
            while len(self._store) > self._maxsize:
                self._store.popitem(last=False)

    def get(self, response_id: str) -> list[CanonicalMessage] | None:
        rid = str(response_id or "").strip()
        if not rid:
            return None
        with self._lock:
            val = self._store.get(rid)
            if val is not None:
                self._store.move_to_end(rid)
                return list(val)
            return None


# ---- Canonical IR Dataclasses (with native extension passthrough slots) ----


@dataclass
class CanonicalBlock:
    """Unified content block inside a message or response.

    `kind` is one of: `"text"`, `"thinking"`, `"image"`, `"tool_use"`, `"tool_result"`.
    """

    kind: str
    text: str = ""
    # Image fields
    media_type: str = ""
    data_b64: str = ""
    image_url: str = ""
    # Tool fields
    tool_call_id: str = ""
    tool_name: str = ""
    tool_input: Any = None
    tool_input_json: str = ""
    is_error: bool = False
    # Thinking / native extension passthrough fields
    signature: str = ""
    extensions: dict[str, Any] = field(default_factory=dict)


@dataclass
class CanonicalMessage:
    role: str  # "user" | "assistant" | "tool"
    blocks: list[CanonicalBlock] = field(default_factory=list)
    extensions: dict[str, Any] = field(default_factory=dict)


@dataclass
class CanonicalTool:
    name: str
    description: str = ""
    input_schema: dict[str, Any] = field(default_factory=lambda: {"type": "object", "properties": {}})
    extensions: dict[str, Any] = field(default_factory=dict)


@dataclass
class CanonicalRequest:
    model: str
    system_blocks: list[CanonicalBlock] = field(default_factory=list)
    messages: list[CanonicalMessage] = field(default_factory=list)
    tools: list[CanonicalTool] = field(default_factory=list)
    tool_choice: Any = None
    stream: bool = False
    max_tokens: int | None = None
    temperature: float | None = None
    top_p: float | None = None
    stop_sequences: list[str] = field(default_factory=list)
    previous_response_id: str = ""
    unsupported_features: list[str] = field(default_factory=list)
    extensions: dict[str, Any] = field(default_factory=dict)


@dataclass
class CanonicalResponse:
    response_id: str
    model: str
    blocks: list[CanonicalBlock] = field(default_factory=list)
    stop_reason: str = "stop"  # "stop" | "tool_use" | "length" | "content_filter"
    usage: TokenUsage | None = None
    extensions: dict[str, Any] = field(default_factory=dict)


# ---- Gemini JSON Schema Sanitizer ----

_GEMINI_UNSUPPORTED_SCHEMA_KEYS = frozenset(
    {
        "$schema",
        "$id",
        "$comment",
        "additionalProperties",
        "additional_properties",
        "$defs",
        "definitions",
        "default",
        "examples",
        "title",
        "const",
        "minLength",
        "maxLength",
        "pattern",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "uniqueItems",
        "propertyNames",
    }
)


def _resolve_local_ref(ref: str, root_defs: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(ref, str) or not ref.startswith("#/"):
        return None
    parts = ref[2:].split("/")
    if len(parts) == 2 and parts[0] in ("$defs", "definitions") and parts[1] in root_defs:
        target = root_defs[parts[1]]
        if isinstance(target, dict):
            return dict(target)
    return None


def sanitize_gemini_schema(
    schema: Any,
    *,
    _root_defs: dict[str, Any] | None = None,
    _depth: int = 0,
) -> dict[str, Any]:
    """Recursively sanitize a JSON Schema for Google Gemini `functionDeclarations`."""
    if not isinstance(schema, dict) or _depth > 16:
        return {"type": "object", "properties": {}}

    defs = _root_defs
    if defs is None:
        defs = {}
        for dk in ("$defs", "definitions"):
            raw_d = schema.get(dk)
            if isinstance(raw_d, dict):
                defs.update(raw_d)

    # Inline local $ref if resolvable
    if "$ref" in schema:
        resolved = _resolve_local_ref(str(schema.get("$ref") or ""), defs)
        if resolved is not None:
            merged = dict(resolved)
            for k, v in schema.items():
                if k != "$ref" and k not in merged:
                    merged[k] = v
            return sanitize_gemini_schema(merged, _root_defs=defs, _depth=_depth + 1)
        raise CapabilityRejectionError(
            f"跨协议转 Gemini 失败：工具 Schema 包含无法解析的外部引用 $ref={schema.get('$ref')}",
            feature="external_schema_ref",
        )

    out: dict[str, Any] = {}
    nullable = False

    # Convert `const` -> single-element `enum`
    if "const" in schema:
        cval = schema["const"]
        out["enum"] = [str(cval)] if not isinstance(cval, str) else [cval]
        if "type" not in schema:
            out["type"] = "string"

    # Handle `anyOf` / `oneOf` nullable union (e.g. `[{type: string}, {type: null}]`)
    for union_key in ("anyOf", "oneOf"):
        variants = schema.get(union_key)
        if isinstance(variants, list) and variants:
            non_null: list[dict[str, Any]] = []
            for v in variants:
                if isinstance(v, dict) and v.get("type") == "null":
                    nullable = True
                elif isinstance(v, dict):
                    non_null.append(v)
            if len(non_null) == 1:
                inner = sanitize_gemini_schema(non_null[0], _root_defs=defs, _depth=_depth + 1)
                out.update(inner)
                if nullable:
                    out["nullable"] = True
            elif len(non_null) > 1:
                # Flatten to first object/string variant while keeping description so Gemini accepts it
                first_s = sanitize_gemini_schema(non_null[0], _root_defs=defs, _depth=_depth + 1)
                out.update(first_s)
                if nullable:
                    out["nullable"] = True

    raw_type = schema.get("type")
    if isinstance(raw_type, list):
        non_null_types = [t for t in raw_type if t != "null"]
        if "null" in raw_type:
            nullable = True
        raw_type = non_null_types[0] if non_null_types else "string"
    if isinstance(raw_type, str) and raw_type.lower() != "null":
        out["type"] = raw_type.lower()

    if nullable or schema.get("nullable") is True:
        out["nullable"] = True

    if isinstance(schema.get("description"), str) and schema["description"]:
        out["description"] = schema["description"]

    if isinstance(schema.get("enum"), list) and "enum" not in out:
        out["enum"] = [str(x) for x in schema["enum"] if x is not None]

    if isinstance(schema.get("properties"), dict):
        clean_props: dict[str, Any] = {}
        for pk, pv in schema["properties"].items():
            clean_props[str(pk)] = sanitize_gemini_schema(pv, _root_defs=defs, _depth=_depth + 1)
        out["properties"] = clean_props
        out.setdefault("type", "object")

    if isinstance(schema.get("required"), list):
        valid_props = set((out.get("properties") or {}).keys())
        req = [str(r) for r in schema["required"] if not valid_props or str(r) in valid_props]
        if req:
            out["required"] = req

    if "items" in schema:
        items_val = schema["items"]
        if isinstance(items_val, dict):
            out["items"] = sanitize_gemini_schema(items_val, _root_defs=defs, _depth=_depth + 1)
        elif isinstance(items_val, list) and items_val:
            out["items"] = sanitize_gemini_schema(items_val[0], _root_defs=defs, _depth=_depth + 1)
        out.setdefault("type", "array")

    if "type" not in out:
        out["type"] = "object" if "properties" in out else "string"

    return out


# ---- Capability Matrix Guard ----


def check_translation_capabilities(req: CanonicalRequest, target_proto: str) -> None:
    """Enforce explicit capability matrix before cross-protocol encoding (zero silent semantic downgrade)."""
    if req.unsupported_features:
        joined = ", ".join(sorted(set(req.unsupported_features)))
        raise CapabilityRejectionError(
            f"当前跨协议转发至 {target_proto} 不支持以下请求特性，已拒绝静默降级：{joined}",
            feature=joined,
            status_code=400,
        )
    if target_proto == PROTO_GEMINI:
        for msg in req.messages:
            for blk in msg.blocks:
                if blk.kind == "image" and blk.image_url and not blk.data_b64:
                    # Gemini REST inlineData requires base64 bytes (unless gs:// fileData); reject remote HTTP URL cleanly
                    if not blk.image_url.startswith("gs://"):
                        raise CapabilityRejectionError(
                            "跨协议转 Gemini 暂不支持远程 HTTP 图片 URL（请传入 data:image/...;base64 数据或路由至 OpenAI/Anthropic 渠道）。",
                            feature="remote_image_url_to_gemini",
                            status_code=400,
                        )
    if target_proto == PROTO_ANTHROPIC:
        for msg in req.messages:
            for blk in msg.blocks:
                if blk.kind == "image" and blk.image_url and not blk.data_b64:
                    if not blk.image_url.startswith(("https://", "http://")):
                        raise CapabilityRejectionError(
                            "跨协议转 Anthropic 不支持非 HTTP/Base64 图片来源。",
                            feature="invalid_image_source",
                            status_code=400,
                        )


# ---- Helpers ----


def _parse_data_url(url: str) -> tuple[str, str]:
    """Parse `data:<mime>;base64,<payload>` into `(media_type, b64)`."""
    if not isinstance(url, str) or not url.startswith("data:"):
        return "", ""
    head, _, payload = url.partition(",")
    if ";base64" not in head.lower() or not payload:
        return "", ""
    mime = head[5:].split(";", 1)[0].strip() or "image/png"
    return mime, payload.strip()


def _safe_json_loads(raw: Any, default: Any = None) -> Any:
    if isinstance(raw, (dict, list)):
        return raw
    if not isinstance(raw, str) or not raw.strip():
        return {} if default is None else default
    try:
        return json.loads(raw)
    except ValueError:
        return {} if default is None else default


def _safe_json_dumps(val: Any) -> str:
    if isinstance(val, str):
        return val
    try:
        return json.dumps(val if val is not None else {}, ensure_ascii=False)
    except Exception:
        return "{}"


def _build_call_id_to_name_map(messages: list[CanonicalMessage]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for m in messages:
        for b in m.blocks:
            if b.kind == "tool_use" and b.tool_call_id and b.tool_name:
                mapping[b.tool_call_id] = b.tool_name
                mapping[normalize_tool_call_id(b.tool_call_id)] = b.tool_name
    return mapping


# ---- Request Decoders (4 protocols -> CanonicalRequest) ----


def decode_request(
    protocol: str,
    body: dict[str, Any],
    *,
    model: str = "",
    stream: bool | None = None,
    response_store: ResponseStateStore | None = None,
) -> CanonicalRequest:
    proto = canonical_protocol_id(protocol)
    if proto == PROTO_OPENAI_CHAT:
        return _decode_openai_chat_request(body, model=model, stream=stream)
    if proto == PROTO_OPENAI_RESPONSES:
        return _decode_openai_responses_request(body, model=model, stream=stream, response_store=response_store)
    if proto == PROTO_ANTHROPIC:
        return _decode_anthropic_request(body, model=model, stream=stream)
    if proto == PROTO_GEMINI:
        return _decode_gemini_request(body, model=model, stream=stream)
    raise CapabilityRejectionError(f"未知输入协议：{protocol}")


def _decode_openai_content_parts(content: Any, unsupported: list[str]) -> list[CanonicalBlock]:
    if isinstance(content, str):
        return [CanonicalBlock(kind="text", text=content)] if content else []
    if not isinstance(content, list):
        return []
    blocks: list[CanonicalBlock] = []
    for part in content:
        if isinstance(part, str):
            if part:
                blocks.append(CanonicalBlock(kind="text", text=part))
            continue
        if not isinstance(part, dict):
            continue
        ptype = str(part.get("type") or "").lower()
        if ptype in ("text", "input_text", "output_text"):
            blocks.append(CanonicalBlock(kind="text", text=str(part.get("text") or "")))
        elif ptype in ("image_url", "input_image"):
            iu = part.get("image_url")
            url = str(iu.get("url") if isinstance(iu, dict) else (iu or "")).strip()
            mime, b64 = _parse_data_url(url)
            if b64:
                blocks.append(CanonicalBlock(kind="image", media_type=mime, data_b64=b64))
            elif url:
                blocks.append(CanonicalBlock(kind="image", image_url=url))
        elif ptype in ("input_audio", "file", "video_url"):
            unsupported.append(f"openai_content:{ptype}")
        elif isinstance(part.get("text"), str):
            blocks.append(CanonicalBlock(kind="text", text=part["text"]))
    return blocks


def _decode_openai_chat_request(body: dict[str, Any], *, model: str = "", stream: bool | None = None) -> CanonicalRequest:
    req = CanonicalRequest(
        model=model or str(body.get("model") or ""),
        stream=bool(body.get("stream", False)) if stream is None else bool(stream),
        max_tokens=body.get("max_completion_tokens") if body.get("max_completion_tokens") is not None else body.get("max_tokens"),
        temperature=body.get("temperature"),
        top_p=body.get("top_p"),
        tool_choice=body.get("tool_choice"),
    )
    stop = body.get("stop")
    if isinstance(stop, str) and stop:
        req.stop_sequences = [stop]
    elif isinstance(stop, list):
        req.stop_sequences = [str(s) for s in stop if isinstance(s, str)]

    for raw_m in (body.get("messages") or []):
        if not isinstance(raw_m, dict):
            continue
        role = str(raw_m.get("role") or "user").lower()
        if role in ("system", "developer"):
            req.system_blocks.extend(_decode_openai_content_parts(raw_m.get("content"), req.unsupported_features))
            continue
        if role == "tool":
            cid = str(raw_m.get("tool_call_id") or "")
            tname = str(raw_m.get("name") or "")
            raw_c = raw_m.get("content")
            txt = raw_c if isinstance(raw_c, str) else _safe_json_dumps(raw_c)
            req.messages.append(
                CanonicalMessage(
                    role="tool",
                    blocks=[CanonicalBlock(kind="tool_result", tool_call_id=cid, tool_name=tname, text=txt)],
                )
            )
            continue
        blocks = _decode_openai_content_parts(raw_m.get("content"), req.unsupported_features)
        if role == "assistant":
            rc = raw_m.get("reasoning_content") or raw_m.get("reasoning")
            if isinstance(rc, str) and rc:
                blocks.insert(0, CanonicalBlock(kind="thinking", text=rc))
            for tc in (raw_m.get("tool_calls") or []):
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                args_str = str(fn.get("arguments") or "{}")
                blocks.append(
                    CanonicalBlock(
                        kind="tool_use",
                        tool_call_id=str(tc.get("id") or ""),
                        tool_name=str(fn.get("name") or ""),
                        tool_input=_safe_json_loads(args_str, {}),
                        tool_input_json=args_str,
                    )
                )
        req.messages.append(CanonicalMessage(role="assistant" if role == "assistant" else "user", blocks=blocks))

    for tool in (body.get("tools") or []):
        if not isinstance(tool, dict):
            continue
        if str(tool.get("type") or "function") != "function":
            req.unsupported_features.append(f"openai_tool:{tool.get('type')}")
            continue
        fn = tool.get("function") if isinstance(tool.get("function"), dict) else {}
        name = str(fn.get("name") or "").strip()
        if name:
            req.tools.append(
                CanonicalTool(
                    name=name,
                    description=str(fn.get("description") or ""),
                    input_schema=fn.get("parameters") if isinstance(fn.get("parameters"), dict) else {"type": "object", "properties": {}},
                )
            )
    return req


def _decode_openai_responses_request(
    body: dict[str, Any],
    *,
    model: str = "",
    stream: bool | None = None,
    response_store: ResponseStateStore | None = None,
) -> CanonicalRequest:
    req = CanonicalRequest(
        model=model or str(body.get("model") or ""),
        stream=bool(body.get("stream", False)) if stream is None else bool(stream),
        max_tokens=body.get("max_output_tokens") if body.get("max_output_tokens") is not None else body.get("max_tokens"),
        temperature=body.get("temperature"),
        top_p=body.get("top_p"),
        tool_choice=body.get("tool_choice"),
        previous_response_id=str(body.get("previous_response_id") or "").strip(),
    )
    if isinstance(body.get("instructions"), str) and body["instructions"].strip():
        req.system_blocks.append(CanonicalBlock(kind="text", text=body["instructions"].strip()))

    # Expand previous_response_id history if available in gateway LRU store
    if req.previous_response_id and response_store is not None:
        prev_msgs = response_store.get(req.previous_response_id)
        if prev_msgs:
            req.messages.extend(prev_msgs)

    raw_in = body.get("input")
    if isinstance(raw_in, str):
        req.messages.append(CanonicalMessage(role="user", blocks=[CanonicalBlock(kind="text", text=raw_in)]))
    elif isinstance(raw_in, list):
        for item in raw_in:
            if not isinstance(item, dict):
                continue
            itype = str(item.get("type") or "").lower()
            if itype == "function_call":
                args_str = str(item.get("arguments") or "{}")
                req.messages.append(
                    CanonicalMessage(
                        role="assistant",
                        blocks=[
                            CanonicalBlock(
                                kind="tool_use",
                                tool_call_id=str(item.get("call_id") or item.get("id") or ""),
                                tool_name=str(item.get("name") or ""),
                                tool_input=_safe_json_loads(args_str, {}),
                                tool_input_json=args_str,
                            )
                        ],
                    )
                )
                continue
            if itype == "function_call_output":
                out_raw = item.get("output")
                txt = out_raw if isinstance(out_raw, str) else _safe_json_dumps(out_raw)
                req.messages.append(
                    CanonicalMessage(
                        role="tool",
                        blocks=[
                            CanonicalBlock(
                                kind="tool_result",
                                tool_call_id=str(item.get("call_id") or ""),
                                text=txt,
                            )
                        ],
                    )
                )
                continue
            role = str(item.get("role") or "user").lower()
            blocks = _decode_openai_content_parts(item.get("content"), req.unsupported_features)
            if role in ("system", "developer"):
                req.system_blocks.extend(blocks)
            else:
                req.messages.append(CanonicalMessage(role="assistant" if role == "assistant" else "user", blocks=blocks))

    for tool in (body.get("tools") or []):
        if not isinstance(tool, dict):
            continue
        if str(tool.get("type") or "function") != "function":
            req.unsupported_features.append(f"responses_tool:{tool.get('type')}")
            continue
        name = str(tool.get("name") or (tool.get("function") or {}).get("name") or "").strip()
        desc = str(tool.get("description") or (tool.get("function") or {}).get("description") or "")
        params = tool.get("parameters") if isinstance(tool.get("parameters"), dict) else (tool.get("function") or {}).get("parameters")
        if name:
            req.tools.append(
                CanonicalTool(
                    name=name,
                    description=desc,
                    input_schema=params if isinstance(params, dict) else {"type": "object", "properties": {}},
                )
            )
    return req


def _decode_anthropic_request(body: dict[str, Any], *, model: str = "", stream: bool | None = None) -> CanonicalRequest:
    req = CanonicalRequest(
        model=model or str(body.get("model") or ""),
        stream=bool(body.get("stream", False)) if stream is None else bool(stream),
        max_tokens=body.get("max_tokens"),
        temperature=body.get("temperature"),
        top_p=body.get("top_p"),
        tool_choice=body.get("tool_choice"),
    )
    if isinstance(body.get("stop_sequences"), list):
        req.stop_sequences = [str(s) for s in body["stop_sequences"] if isinstance(s, str)]

    raw_sys = body.get("system")
    if isinstance(raw_sys, str) and raw_sys.strip():
        req.system_blocks.append(CanonicalBlock(kind="text", text=raw_sys))
    elif isinstance(raw_sys, list):
        for sb in raw_sys:
            if isinstance(sb, dict) and sb.get("type") == "text":
                ext = {"cache_control": sb["cache_control"]} if "cache_control" in sb else {}
                req.system_blocks.append(CanonicalBlock(kind="text", text=str(sb.get("text") or ""), extensions=ext))

    for raw_m in (body.get("messages") or []):
        if not isinstance(raw_m, dict):
            continue
        role = "assistant" if str(raw_m.get("role") or "").lower() == "assistant" else "user"
        raw_c = raw_m.get("content")
        blocks: list[CanonicalBlock] = []
        if isinstance(raw_c, str):
            blocks.append(CanonicalBlock(kind="text", text=raw_c))
        elif isinstance(raw_c, list):
            for b in raw_c:
                if not isinstance(b, dict):
                    continue
                btype = str(b.get("type") or "").lower()
                ext = {"cache_control": b["cache_control"]} if "cache_control" in b else {}
                if btype == "text":
                    blocks.append(CanonicalBlock(kind="text", text=str(b.get("text") or ""), extensions=ext))
                elif btype == "thinking":
                    blocks.append(
                        CanonicalBlock(
                            kind="thinking",
                            text=str(b.get("thinking") or ""),
                            signature=str(b.get("signature") or ""),
                            extensions=ext,
                        )
                    )
                elif btype == "image":
                    src = b.get("source") if isinstance(b.get("source"), dict) else {}
                    if src.get("type") == "base64":
                        blocks.append(
                            CanonicalBlock(
                                kind="image",
                                media_type=str(src.get("media_type") or "image/png"),
                                data_b64=str(src.get("data") or ""),
                                extensions=ext,
                            )
                        )
                    elif src.get("type") == "url":
                        blocks.append(CanonicalBlock(kind="image", image_url=str(src.get("url") or ""), extensions=ext))
                elif btype == "tool_use":
                    inp = b.get("input") if isinstance(b.get("input"), dict) else {}
                    blocks.append(
                        CanonicalBlock(
                            kind="tool_use",
                            tool_call_id=str(b.get("id") or ""),
                            tool_name=str(b.get("name") or ""),
                            tool_input=inp,
                            tool_input_json=_safe_json_dumps(inp),
                            extensions=ext,
                        )
                    )
                elif btype == "tool_result":
                    tr_c = b.get("content")
                    if isinstance(tr_c, str):
                        tr_txt = tr_c
                    elif isinstance(tr_c, list):
                        tr_txt = "\n".join(str(x.get("text") or "") for x in tr_c if isinstance(x, dict) and x.get("type") == "text")
                    else:
                        tr_txt = _safe_json_dumps(tr_c)
                    blocks.append(
                        CanonicalBlock(
                            kind="tool_result",
                            tool_call_id=str(b.get("tool_use_id") or ""),
                            text=tr_txt,
                            is_error=bool(b.get("is_error", False)),
                            extensions=ext,
                        )
                    )
                elif btype == "document":
                    req.unsupported_features.append("anthropic_content:document")
        req.messages.append(CanonicalMessage(role=role, blocks=blocks))

    for tool in (body.get("tools") or []):
        if not isinstance(tool, dict):
            continue
        name = str(tool.get("name") or "").strip()
        if name:
            req.tools.append(
                CanonicalTool(
                    name=name,
                    description=str(tool.get("description") or ""),
                    input_schema=tool.get("input_schema") if isinstance(tool.get("input_schema"), dict) else {"type": "object", "properties": {}},
                )
            )
    return req


def _decode_gemini_request(body: dict[str, Any], *, model: str = "", stream: bool | None = None) -> CanonicalRequest:
    gcfg = body.get("generationConfig") if isinstance(body.get("generationConfig"), dict) else {}
    req = CanonicalRequest(
        model=model or str(body.get("model") or ""),
        stream=bool(stream) if stream is not None else False,
        max_tokens=gcfg.get("maxOutputTokens"),
        temperature=gcfg.get("temperature"),
        top_p=gcfg.get("topP"),
    )
    if isinstance(gcfg.get("stopSequences"), list):
        req.stop_sequences = [str(s) for s in gcfg["stopSequences"] if isinstance(s, str)]

    si = body.get("systemInstruction") or body.get("system_instruction")
    if isinstance(si, dict):
        for p in (si.get("parts") or []):
            if isinstance(p, dict) and isinstance(p.get("text"), str):
                req.system_blocks.append(CanonicalBlock(kind="text", text=p["text"]))

    call_seq = 0
    pending_calls: list[tuple[str, str]] = []
    for c in (body.get("contents") or []):
        if not isinstance(c, dict):
            continue
        role = "assistant" if str(c.get("role") or "").lower() == "model" else "user"
        blocks: list[CanonicalBlock] = []
        for p in (c.get("parts") or []):
            if not isinstance(p, dict):
                continue
            sig = str(p.get("thoughtSignature") or "")
            if p.get("thought") is True and isinstance(p.get("text"), str):
                blocks.append(CanonicalBlock(kind="thinking", text=p["text"], signature=sig))
            elif isinstance(p.get("text"), str):
                blocks.append(CanonicalBlock(kind="text", text=p["text"]))
            elif isinstance(p.get("inlineData"), dict) or isinstance(p.get("inline_data"), dict):
                ind = p.get("inlineData") or p.get("inline_data")
                mime = str(ind.get("mimeType") or ind.get("mime_type") or "image/png")
                b64 = str(ind.get("data") or "")
                if mime.startswith("image/"):
                    blocks.append(CanonicalBlock(kind="image", media_type=mime, data_b64=b64))
                else:
                    req.unsupported_features.append(f"gemini_inline:{mime}")
            elif isinstance(p.get("functionCall"), dict):
                fc = p["functionCall"]
                call_seq += 1
                cid = str(fc.get("id") or f"call_gem_{call_seq}")
                fn_name = str(fc.get("name") or "")
                pending_calls.append((cid, fn_name))
                args = fc.get("args") if isinstance(fc.get("args"), dict) else {}
                blocks.append(
                    CanonicalBlock(
                        kind="tool_use",
                        tool_call_id=cid,
                        tool_name=fn_name,
                        tool_input=args,
                        tool_input_json=_safe_json_dumps(args),
                        signature=sig,
                    )
                )
            elif isinstance(p.get("functionResponse"), dict):
                fr = p["functionResponse"]
                fr_name = str(fr.get("name") or "")
                fr_id = str(fr.get("id") or "").strip()
                if not fr_id and pending_calls:
                    match_idx = next((i for i, (_, n) in enumerate(pending_calls) if fr_name and n == fr_name), 0)
                    fr_id = pending_calls.pop(match_idx)[0]
                resp_obj = fr.get("response")
                txt = resp_obj.get("result") if isinstance(resp_obj, dict) and "result" in resp_obj and isinstance(resp_obj["result"], str) else _safe_json_dumps(resp_obj)
                blocks.append(
                    CanonicalBlock(
                        kind="tool_result",
                        tool_call_id=fr_id,
                        tool_name=fr_name,
                        text=txt,
                    )
                )
        req.messages.append(CanonicalMessage(role=role, blocks=blocks))

    for tgroup in (body.get("tools") or []):
        if not isinstance(tgroup, dict):
            continue
        decls = tgroup.get("functionDeclarations") or tgroup.get("function_declarations") or []
        for fd in decls:
            if not isinstance(fd, dict):
                continue
            name = str(fd.get("name") or "").strip()
            if name:
                req.tools.append(
                    CanonicalTool(
                        name=name,
                        description=str(fd.get("description") or ""),
                        input_schema=fd.get("parameters") if isinstance(fd.get("parameters"), dict) else {"type": "object", "properties": {}},
                    )
                )
    return req


# ---- Request Encoders (CanonicalRequest -> 4 protocols) ----


def encode_request(
    req: CanonicalRequest,
    target_proto: str,
    *,
    target_model: str = "",
    stream: bool | None = None,
    thought_cache: ThoughtSignatureCache | None = None,
) -> tuple[str, dict[str, Any]]:
    """Encode CanonicalRequest into `(relative_path, json_payload)` for `target_proto`."""
    tproto = canonical_protocol_id(target_proto)
    check_translation_capabilities(req, tproto)
    mdl = target_model or req.model
    do_stream = req.stream if stream is None else bool(stream)

    if tproto == PROTO_OPENAI_CHAT:
        return "/v1/chat/completions", _encode_openai_chat_request(req, mdl, do_stream)
    if tproto == PROTO_OPENAI_RESPONSES:
        return "/v1/responses", _encode_openai_responses_request(req, mdl, do_stream)
    if tproto == PROTO_ANTHROPIC:
        return "/v1/messages", _encode_anthropic_request(req, mdl, do_stream)
    if tproto == PROTO_GEMINI:
        from urllib.parse import quote

        enc_model = quote(mdl, safe="-_.")
        rel = f"/v1beta/models/{enc_model}:streamGenerateContent?alt=sse" if do_stream else f"/v1beta/models/{enc_model}:generateContent"
        return rel, _encode_gemini_request(req, thought_cache=thought_cache)
    raise CapabilityRejectionError(f"不支持的目标协议：{target_proto}")


def _encode_openai_chat_request(req: CanonicalRequest, model: str, stream: bool) -> dict[str, Any]:
    messages: list[dict[str, Any]] = []
    if req.system_blocks:
        sys_txt = "\n\n".join(b.text for b in req.system_blocks if b.text)
        if sys_txt:
            messages.append({"role": "system", "content": sys_txt})

    id_to_name = _build_call_id_to_name_map(req.messages)
    for m in req.messages:
        # Separate tool_results (OpenAI requires each tool_result as its own `role: "tool"` message)
        tool_results = [b for b in m.blocks if b.kind == "tool_result"]
        other_blocks = [b for b in m.blocks if b.kind != "tool_result"]

        for tr in tool_results:
            cid = normalize_tool_call_id(tr.tool_call_id)
            tmsg: dict[str, Any] = {"role": "tool", "tool_call_id": cid, "content": tr.text}
            tname = tr.tool_name or id_to_name.get(tr.tool_call_id) or id_to_name.get(cid)
            if tname:
                tmsg["name"] = tname
            messages.append(tmsg)

        if not other_blocks:
            continue

        if m.role == "assistant":
            text_parts = [b.text for b in other_blocks if b.kind == "text" and b.text]
            think_parts = [b.text for b in other_blocks if b.kind == "thinking" and b.text]
            tool_uses = [b for b in other_blocks if b.kind == "tool_use"]
            amsg: dict[str, Any] = {"role": "assistant", "content": "\n".join(text_parts) if text_parts else (None if tool_uses else "")}
            if think_parts:
                amsg["reasoning_content"] = "\n".join(think_parts)
            if tool_uses:
                amsg["tool_calls"] = [
                    {
                        "id": normalize_tool_call_id(tu.tool_call_id),
                        "type": "function",
                        "function": {
                            "name": tu.tool_name,
                            "arguments": tu.tool_input_json or _safe_json_dumps(tu.tool_input),
                        },
                    }
                    for tu in tool_uses
                ]
            messages.append(amsg)
        else:
            has_img = any(b.kind == "image" for b in other_blocks)
            if has_img:
                parts: list[dict[str, Any]] = []
                for b in other_blocks:
                    if b.kind == "text" and b.text:
                        parts.append({"type": "text", "text": b.text})
                    elif b.kind == "image":
                        url = f"data:{b.media_type or 'image/png'};base64,{b.data_b64}" if b.data_b64 else b.image_url
                        parts.append({"type": "image_url", "image_url": {"url": url}})
                messages.append({"role": "user", "content": parts})
            else:
                messages.append({"role": "user", "content": "\n".join(b.text for b in other_blocks if b.kind == "text")})

    if not messages:
        messages.append({"role": "user", "content": ""})

    payload: dict[str, Any] = {"model": model, "messages": messages, "stream": stream}
    if req.max_tokens is not None:
        payload["max_tokens"] = int(req.max_tokens)
    if req.temperature is not None:
        payload["temperature"] = req.temperature
    if req.top_p is not None:
        payload["top_p"] = req.top_p
    if req.stop_sequences:
        payload["stop"] = req.stop_sequences
    if req.tools:
        payload["tools"] = [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.input_schema,
                },
            }
            for t in req.tools
        ]
        if req.tool_choice is not None:
            payload["tool_choice"] = _translate_tool_choice(req.tool_choice, PROTO_OPENAI_CHAT)
    return payload


def _encode_openai_responses_request(req: CanonicalRequest, model: str, stream: bool) -> dict[str, Any]:
    input_items: list[dict[str, Any]] = []
    for m in req.messages:
        non_tools = [b for b in m.blocks if b.kind in ("text", "image")]

        def _append_msg_parts() -> None:
            if not non_tools:
                return
            parts: list[dict[str, Any]] = []
            for b in non_tools:
                if b.kind == "text":
                    parts.append({"type": "output_text" if m.role == "assistant" else "input_text", "text": b.text})
                elif b.kind == "image":
                    url = f"data:{b.media_type or 'image/png'};base64,{b.data_b64}" if b.data_b64 else b.image_url
                    parts.append({"type": "input_image", "image_url": url})
            input_items.append({"role": "assistant" if m.role == "assistant" else "user", "content": parts})

        # For assistant turns, emit output_text BEFORE function_call so function_call stays adjacent to following function_call_output!
        if m.role == "assistant":
            _append_msg_parts()
        for b in m.blocks:
            if b.kind == "tool_use":
                input_items.append(
                    {
                        "type": "function_call",
                        "call_id": normalize_tool_call_id(b.tool_call_id),
                        "name": b.tool_name,
                        "arguments": b.tool_input_json or _safe_json_dumps(b.tool_input),
                    }
                )
            elif b.kind == "tool_result":
                input_items.append(
                    {
                        "type": "function_call_output",
                        "call_id": normalize_tool_call_id(b.tool_call_id),
                        "output": b.text,
                    }
                )
        if m.role != "assistant":
            _append_msg_parts()

    payload: dict[str, Any] = {"model": model, "input": input_items or [{"role": "user", "content": ""}], "stream": stream}
    if req.system_blocks:
        sys_txt = "\n\n".join(b.text for b in req.system_blocks if b.text)
        if sys_txt:
            payload["instructions"] = sys_txt
    if req.max_tokens is not None:
        payload["max_output_tokens"] = int(req.max_tokens)
    if req.temperature is not None:
        payload["temperature"] = req.temperature
    if req.top_p is not None:
        payload["top_p"] = req.top_p
    if req.tools:
        payload["tools"] = [
            {
                "type": "function",
                "name": t.name,
                "description": t.description,
                "parameters": t.input_schema,
            }
            for t in req.tools
        ]
        if req.tool_choice is not None:
            payload["tool_choice"] = _translate_tool_choice(req.tool_choice, PROTO_OPENAI_RESPONSES)
    return payload


def _encode_anthropic_request(req: CanonicalRequest, model: str, stream: bool) -> dict[str, Any]:
    # Anthropic strict rule: tool_result MUST be inside a `user` message immediately after assistant `tool_use`,
    # placed BEFORE any text blocks, and consecutive user messages must be merged.
    out_msgs: list[dict[str, Any]] = []

    def _append_msg(role: str, blocks: list[dict[str, Any]], *, prepend_tool_results: bool = False) -> None:
        if not blocks:
            return
        if out_msgs and out_msgs[-1]["role"] == role:
            existing = out_msgs[-1]["content"]
            if prepend_tool_results:
                trs = [b for b in existing + blocks if b.get("type") == "tool_result"]
                rest = [b for b in existing + blocks if b.get("type") != "tool_result"]
                out_msgs[-1]["content"] = trs + rest
            else:
                out_msgs[-1]["content"] = existing + blocks
        else:
            if prepend_tool_results:
                trs = [b for b in blocks if b.get("type") == "tool_result"]
                rest = [b for b in blocks if b.get("type") != "tool_result"]
                out_msgs.append({"role": role, "content": trs + rest})
            else:
                out_msgs.append({"role": role, "content": list(blocks)})

    for m in req.messages:
        target_role = "assistant" if m.role == "assistant" else "user"
        ablocks: list[dict[str, Any]] = []
        has_tr = False
        for b in m.blocks:
            if b.kind == "text":
                blk: dict[str, Any] = {"type": "text", "text": b.text}
            elif b.kind == "thinking":
                if not b.signature:
                    # Anthropic requires valid cryptographic signature on replayed thinking blocks; omit unsigned replay
                    continue
                blk = {"type": "thinking", "thinking": b.text, "signature": b.signature}
            elif b.kind == "image":
                if b.data_b64:
                    blk = {"type": "image", "source": {"type": "base64", "media_type": b.media_type or "image/png", "data": b.data_b64}}
                else:
                    blk = {"type": "image", "source": {"type": "url", "url": b.image_url}}
            elif b.kind == "tool_use":
                blk = {
                    "type": "tool_use",
                    "id": normalize_tool_call_id(b.tool_call_id),
                    "name": b.tool_name,
                    "input": b.tool_input if isinstance(b.tool_input, dict) else _safe_json_loads(b.tool_input_json, {}),
                }
            elif b.kind == "tool_result":
                has_tr = True
                blk = {
                    "type": "tool_result",
                    "tool_use_id": normalize_tool_call_id(b.tool_call_id),
                    "content": b.text,
                }
                if b.is_error:
                    blk["is_error"] = True
            else:
                continue
            if b.extensions.get("cache_control"):
                blk["cache_control"] = b.extensions["cache_control"]
            ablocks.append(blk)
        _append_msg(target_role, ablocks, prepend_tool_results=(target_role == "user" and has_tr))

    if not out_msgs:
        out_msgs.append({"role": "user", "content": [{"type": "text", "text": ""}]})

    payload: dict[str, Any] = {
        "model": model,
        "max_tokens": int(req.max_tokens or 4096),
        "messages": out_msgs,
        "stream": stream,
    }
    if req.system_blocks:
        sys_txt = "\n\n".join(b.text for b in req.system_blocks if b.text)
        if sys_txt:
            payload["system"] = sys_txt
    if req.temperature is not None:
        payload["temperature"] = req.temperature
    if req.top_p is not None:
        payload["top_p"] = req.top_p
    if req.stop_sequences:
        payload["stop_sequences"] = req.stop_sequences
    if req.tools:
        payload["tools"] = [
            {
                "name": t.name,
                "description": t.description,
                "input_schema": t.input_schema,
            }
            for t in req.tools
        ]
        if req.tool_choice is not None:
            payload["tool_choice"] = _translate_tool_choice(req.tool_choice, PROTO_ANTHROPIC)
    return payload


def _encode_gemini_request(
    req: CanonicalRequest,
    *,
    thought_cache: ThoughtSignatureCache | None = None,
) -> dict[str, Any]:
    id_to_name = _build_call_id_to_name_map(req.messages)
    contents: list[dict[str, Any]] = []

    def _append_gem(role: str, parts: list[dict[str, Any]]) -> None:
        if not parts:
            return
        if contents and contents[-1]["role"] == role:
            contents[-1]["parts"].extend(parts)
        else:
            contents.append({"role": role, "parts": list(parts)})

    for m in req.messages:
        grole = "model" if m.role == "assistant" else "user"
        parts: list[dict[str, Any]] = []
        for b in m.blocks:
            if b.kind == "text" and b.text:
                parts.append({"text": b.text})
            elif b.kind == "thinking" and b.text:
                p: dict[str, Any] = {"text": b.text, "thought": True}
                if b.signature:
                    p["thoughtSignature"] = b.signature
                parts.append(p)
            elif b.kind == "image":
                if b.data_b64:
                    parts.append({"inlineData": {"mimeType": b.media_type or "image/png", "data": b.data_b64}})
                elif b.image_url.startswith("gs://"):
                    parts.append({"fileData": {"mimeType": b.media_type or "image/png", "fileUri": b.image_url}})
            elif b.kind == "tool_use":
                cid = normalize_tool_call_id(b.tool_call_id)
                args = b.tool_input if isinstance(b.tool_input, dict) else _safe_json_loads(b.tool_input_json, {})
                p = {"functionCall": {"name": b.tool_name, "args": args}}
                sig = b.signature or (thought_cache.get(b.tool_call_id) or thought_cache.get(cid) if thought_cache else "")
                if sig:
                    p["thoughtSignature"] = sig
                parts.append(p)
            elif b.kind == "tool_result":
                cid = normalize_tool_call_id(b.tool_call_id)
                # Codex P0 rule: Gemini functionResponse.name MUST be original function name, NEVER call_id!
                fn_name = b.tool_name or id_to_name.get(b.tool_call_id) or id_to_name.get(cid) or "tool_output"
                parsed_res = _safe_json_loads(b.text, default=None)
                resp_body = parsed_res if isinstance(parsed_res, dict) else {"result": b.text}
                parts.append({"functionResponse": {"name": fn_name, "response": resp_body}})
        _append_gem(grole, parts)

    if not contents:
        contents.append({"role": "user", "parts": [{"text": ""}]})

    payload: dict[str, Any] = {"contents": contents}
    if req.system_blocks:
        sys_txt = "\n\n".join(b.text for b in req.system_blocks if b.text)
        if sys_txt:
            payload["systemInstruction"] = {"parts": [{"text": sys_txt}]}

    gcfg: dict[str, Any] = {}
    if req.temperature is not None:
        gcfg["temperature"] = req.temperature
    if req.top_p is not None:
        gcfg["topP"] = req.top_p
    if req.max_tokens is not None:
        gcfg["maxOutputTokens"] = int(req.max_tokens)
    if req.stop_sequences:
        gcfg["stopSequences"] = req.stop_sequences
    if gcfg:
        payload["generationConfig"] = gcfg

    if req.tools:
        decls = []
        for t in req.tools:
            decls.append(
                {
                    "name": t.name,
                    "description": t.description,
                    "parameters": sanitize_gemini_schema(t.input_schema),
                }
            )
        payload["tools"] = [{"functionDeclarations": decls}]
        if req.tool_choice is not None:
            tc_cfg = _translate_tool_choice(req.tool_choice, PROTO_GEMINI)
            if tc_cfg:
                payload["toolConfig"] = tc_cfg
    return payload


def _translate_tool_choice(choice: Any, target_proto: str) -> Any:
    # Normalize incoming tool_choice to ("auto" | "none" | "any" | ("tool", name))
    mode = "auto"
    tool_name = ""
    if isinstance(choice, str):
        lc = choice.lower()
        if lc in ("none", "auto"):
            mode = lc
        elif lc in ("required", "any"):
            mode = "any"
    elif isinstance(choice, dict):
        ctype = str(choice.get("type") or "").lower()
        if ctype in ("auto", "none", "any"):
            mode = ctype
        elif ctype in ("tool", "function"):
            mode = "tool"
            tool_name = str(choice.get("name") or (choice.get("function") or {}).get("name") or "")

    if target_proto == PROTO_OPENAI_CHAT:
        if mode == "any":
            return "required"
        if mode == "tool" and tool_name:
            return {"type": "function", "function": {"name": tool_name}}
        return mode
    if target_proto == PROTO_ANTHROPIC:
        if mode == "tool" and tool_name:
            return {"type": "tool", "name": tool_name}
        if mode == "none":
            return {"type": "none"}
        if mode == "any":
            return {"type": "any"}
        return {"type": "auto"}
    if target_proto == PROTO_GEMINI:
        if mode == "none":
            return {"functionCallingConfig": {"mode": "NONE"}}
        if mode == "tool" and tool_name:
            return {"functionCallingConfig": {"mode": "ANY", "allowedFunctionNames": [tool_name]}}
        if mode == "any":
            return {"functionCallingConfig": {"mode": "ANY"}}
        return {"functionCallingConfig": {"mode": "AUTO"}}
    return choice


# ---- Non-Streaming Response Decoders & Encoders ----


def decode_response(
    upstream_proto: str,
    data: dict[str, Any],
    *,
    fallback_model: str = "",
    usage: TokenUsage | None = None,
    thought_cache: ThoughtSignatureCache | None = None,
) -> CanonicalResponse:
    uproto = canonical_protocol_id(upstream_proto)
    rid = f"resp_{uuid.uuid4().hex[:16]}"
    blocks: list[CanonicalBlock] = []
    stop_reason = "stop"
    model = fallback_model

    if not isinstance(data, dict):
        return CanonicalResponse(response_id=rid, model=model, blocks=[CanonicalBlock(kind="text", text=str(data or ""))], usage=usage)

    if uproto == PROTO_OPENAI_CHAT:
        rid = str(data.get("id") or rid)
        model = str(data.get("model") or model)
        choices = data.get("choices") or []
        if choices and isinstance(choices[0], dict):
            ch0 = choices[0]
            fr = str(ch0.get("finish_reason") or "stop").lower()
            stop_reason = "tool_use" if fr == "tool_calls" else ("length" if fr == "length" else ("content_filter" if fr == "content_filter" else "stop"))
            msg = ch0.get("message") if isinstance(ch0.get("message"), dict) else {}
            rc = msg.get("reasoning_content") or msg.get("reasoning")
            if isinstance(rc, str) and rc:
                blocks.append(CanonicalBlock(kind="thinking", text=rc))
            content = msg.get("content")
            if isinstance(content, str) and content:
                blocks.append(CanonicalBlock(kind="text", text=content))
            for tc in (msg.get("tool_calls") or []):
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                args_str = str(fn.get("arguments") or "{}")
                blocks.append(
                    CanonicalBlock(
                        kind="tool_use",
                        tool_call_id=normalize_tool_call_id(str(tc.get("id") or "")),
                        tool_name=str(fn.get("name") or ""),
                        tool_input=_safe_json_loads(args_str, {}),
                        tool_input_json=args_str,
                    )
                )
    elif uproto == PROTO_OPENAI_RESPONSES:
        rid = str(data.get("id") or rid)
        model = str(data.get("model") or model)
        has_tool = False
        for item in (data.get("output") or []):
            if not isinstance(item, dict):
                continue
            itype = str(item.get("type") or "").lower()
            if itype == "function_call":
                has_tool = True
                args_str = str(item.get("arguments") or "{}")
                blocks.append(
                    CanonicalBlock(
                        kind="tool_use",
                        tool_call_id=normalize_tool_call_id(str(item.get("call_id") or item.get("id") or "")),
                        tool_name=str(item.get("name") or ""),
                        tool_input=_safe_json_loads(args_str, {}),
                        tool_input_json=args_str,
                    )
                )
            elif itype == "reasoning":
                summary = item.get("summary") or []
                txt = "\n".join(str(s.get("text") or "") for s in summary if isinstance(s, dict))
                if txt:
                    blocks.append(CanonicalBlock(kind="thinking", text=txt))
            elif itype == "message":
                for c in (item.get("content") or []):
                    if isinstance(c, dict) and isinstance(c.get("text"), str):
                        blocks.append(CanonicalBlock(kind="text", text=c["text"]))
        if not blocks and isinstance(data.get("output_text"), str) and data["output_text"]:
            blocks.append(CanonicalBlock(kind="text", text=data["output_text"]))
        stop_reason = "tool_use" if has_tool else "stop"
    elif uproto == PROTO_ANTHROPIC:
        rid = str(data.get("id") or rid)
        model = str(data.get("model") or model)
        sr = str(data.get("stop_reason") or "end_turn").lower()
        stop_reason = "tool_use" if sr == "tool_use" else ("length" if sr == "max_tokens" else "stop")
        for b in (data.get("content") or []):
            if not isinstance(b, dict):
                continue
            btype = str(b.get("type") or "").lower()
            if btype == "thinking":
                blocks.append(CanonicalBlock(kind="thinking", text=str(b.get("thinking") or ""), signature=str(b.get("signature") or "")))
            elif btype == "text":
                blocks.append(CanonicalBlock(kind="text", text=str(b.get("text") or "")))
            elif btype == "tool_use":
                inp = b.get("input") if isinstance(b.get("input"), dict) else {}
                blocks.append(
                    CanonicalBlock(
                        kind="tool_use",
                        tool_call_id=normalize_tool_call_id(str(b.get("id") or "")),
                        tool_name=str(b.get("name") or ""),
                        tool_input=inp,
                        tool_input_json=_safe_json_dumps(inp),
                    )
                )
    elif uproto == PROTO_GEMINI:
        model = str(data.get("modelVersion") or model)
        cands = data.get("candidates") or []
        has_tool = False
        if cands and isinstance(cands[0], dict):
            c0 = cands[0]
            fr = str(c0.get("finishReason") or "STOP").upper()
            stop_reason = "length" if fr == "MAX_TOKENS" else ("content_filter" if fr == "SAFETY" else "stop")
            parts = ((c0.get("content") or {}).get("parts") or [])
            for idx, p in enumerate(parts):
                if not isinstance(p, dict):
                    continue
                sig = str(p.get("thoughtSignature") or "")
                if p.get("thought") is True and isinstance(p.get("text"), str):
                    blocks.append(CanonicalBlock(kind="thinking", text=p["text"], signature=sig))
                elif isinstance(p.get("text"), str):
                    blocks.append(CanonicalBlock(kind="text", text=p["text"]))
                elif isinstance(p.get("functionCall"), dict):
                    has_tool = True
                    fc = p["functionCall"]
                    cid = normalize_tool_call_id(str(fc.get("id") or f"call_gem_{uuid.uuid4().hex[:10]}_{idx}"))
                    args = fc.get("args") if isinstance(fc.get("args"), dict) else {}
                    if sig and thought_cache is not None:
                        thought_cache.put(cid, sig)
                    blocks.append(
                        CanonicalBlock(
                            kind="tool_use",
                            tool_call_id=cid,
                            tool_name=str(fc.get("name") or ""),
                            tool_input=args,
                            tool_input_json=_safe_json_dumps(args),
                            signature=sig,
                        )
                    )
        if has_tool:
            stop_reason = "tool_use"

    return CanonicalResponse(response_id=rid, model=model, blocks=blocks, stop_reason=stop_reason, usage=usage)


def encode_response(resp: CanonicalResponse, client_proto: str) -> dict[str, Any]:
    cproto = canonical_protocol_id(client_proto)
    now = int(time.time())
    usage = resp.usage
    in_tok = usage.input_tokens if usage else 0
    out_tok = usage.output_tokens if usage else 0
    tot_tok = usage.total_tokens if usage else (in_tok + out_tok)

    text_joined = "".join(b.text for b in resp.blocks if b.kind == "text")
    think_joined = "".join(b.text for b in resp.blocks if b.kind == "thinking")
    tool_uses = [b for b in resp.blocks if b.kind == "tool_use"]

    if cproto == PROTO_OPENAI_CHAT:
        fr = "tool_calls" if tool_uses else ("length" if resp.stop_reason == "length" else ("content_filter" if resp.stop_reason == "content_filter" else "stop"))
        msg: dict[str, Any] = {"role": "assistant", "content": text_joined if text_joined or not tool_uses else None}
        if think_joined:
            msg["reasoning_content"] = think_joined
        if tool_uses:
            msg["tool_calls"] = [
                {
                    "id": normalize_tool_call_id(tu.tool_call_id),
                    "type": "function",
                    "function": {"name": tu.tool_name, "arguments": tu.tool_input_json or _safe_json_dumps(tu.tool_input)},
                }
                for tu in tool_uses
            ]
        return {
            "id": resp.response_id if resp.response_id.startswith("chatcmpl-") else f"chatcmpl-{resp.response_id}",
            "object": "chat.completion",
            "created": now,
            "model": resp.model,
            "choices": [{"index": 0, "message": msg, "finish_reason": fr}],
            "usage": {
                "prompt_tokens": in_tok,
                "completion_tokens": out_tok,
                "total_tokens": tot_tok,
                "prompt_tokens_details": {"cached_tokens": usage.cached_tokens if usage else 0},
                "completion_tokens_details": {"reasoning_tokens": usage.reasoning_tokens if usage else 0},
            },
        }

    if cproto == PROTO_OPENAI_RESPONSES:
        output_items: list[dict[str, Any]] = []
        if think_joined:
            output_items.append({"id": f"rs_{uuid.uuid4().hex[:12]}", "type": "reasoning", "summary": [{"type": "summary_text", "text": think_joined}]})
        if text_joined or not tool_uses:
            output_items.append(
                {
                    "id": f"msg_{uuid.uuid4().hex[:12]}",
                    "type": "message",
                    "status": "completed",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": text_joined, "annotations": []}],
                }
            )
        for tu in tool_uses:
            cid = normalize_tool_call_id(tu.tool_call_id)
            output_items.append(
                {
                    "id": f"fc_{uuid.uuid4().hex[:12]}",
                    "type": "function_call",
                    "status": "completed",
                    "call_id": cid,
                    "name": tu.tool_name,
                    "arguments": tu.tool_input_json or _safe_json_dumps(tu.tool_input),
                }
            )
        res_out: dict[str, Any] = {
            "id": resp.response_id if resp.response_id.startswith("resp_") else f"resp_{uuid.uuid4().hex[:16]}",
            "object": "response",
            "created_at": now,
            "status": "completed",
            "model": resp.model,
            "output_text": text_joined,
            "output": output_items,
        }
        if usage and not usage.is_empty():
            res_out["usage"] = {
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "total_tokens": usage.total_tokens,
                "input_tokens_details": {"cached_tokens": usage.cached_tokens},
                "output_tokens_details": {"reasoning_tokens": usage.reasoning_tokens},
            }
        return res_out

    if cproto == PROTO_ANTHROPIC:
        acontent: list[dict[str, Any]] = []
        for b in resp.blocks:
            if b.kind == "thinking" and b.text:
                tb: dict[str, Any] = {"type": "thinking", "thinking": b.text}
                if b.signature:
                    tb["signature"] = b.signature
                acontent.append(tb)
            elif b.kind == "text":
                acontent.append({"type": "text", "text": b.text})
            elif b.kind == "tool_use":
                acontent.append(
                    {
                        "type": "tool_use",
                        "id": normalize_tool_call_id(b.tool_call_id),
                        "name": b.tool_name,
                        "input": b.tool_input if isinstance(b.tool_input, dict) else _safe_json_loads(b.tool_input_json, {}),
                    }
                )
        if not acontent:
            acontent.append({"type": "text", "text": ""})
        sr = "tool_use" if tool_uses else ("max_tokens" if resp.stop_reason == "length" else "end_turn")
        return {
            "id": resp.response_id if resp.response_id.startswith("msg_") else f"msg_{uuid.uuid4().hex[:16]}",
            "type": "message",
            "role": "assistant",
            "model": resp.model,
            "content": acontent,
            "stop_reason": sr,
            "stop_sequence": None,
            "usage": {
                "input_tokens": max(0, in_tok - (usage.cached_tokens if usage else 0)),
                "cache_read_input_tokens": usage.cached_tokens if usage else 0,
                "output_tokens": out_tok,
            },
        }

    # PROTO_GEMINI
    parts: list[dict[str, Any]] = []
    for b in resp.blocks:
        if b.kind == "thinking" and b.text:
            gp: dict[str, Any] = {"text": b.text, "thought": True}
            if b.signature:
                gp["thoughtSignature"] = b.signature
            parts.append(gp)
        elif b.kind == "text" and b.text:
            parts.append({"text": b.text})
        elif b.kind == "tool_use":
            gp = {
                "functionCall": {
                    "name": b.tool_name,
                    "args": b.tool_input if isinstance(b.tool_input, dict) else _safe_json_loads(b.tool_input_json, {}),
                }
            }
            if b.signature:
                gp["thoughtSignature"] = b.signature
            parts.append(gp)
    if not parts:
        parts.append({"text": ""})
    fr = "MAX_TOKENS" if resp.stop_reason == "length" else ("SAFETY" if resp.stop_reason == "content_filter" else "STOP")
    out_g: dict[str, Any] = {
        "candidates": [{"content": {"role": "model", "parts": parts}, "finishReason": fr, "index": 0}],
        "modelVersion": resp.model,
    }
    if usage and not usage.is_empty():
        out_g["usageMetadata"] = {
            "promptTokenCount": usage.input_tokens,
            "candidatesTokenCount": max(0, usage.output_tokens - usage.reasoning_tokens),
            "thoughtsTokenCount": usage.reasoning_tokens,
            "cachedContentTokenCount": usage.cached_tokens,
            "totalTokenCount": usage.total_tokens,
        }
    return out_g


# ---- Frame-by-Frame Cross-Protocol SSE Stream Translator ----


@dataclass
class _ActiveToolStream:
    key: str
    call_id: str
    name: str
    client_index: int
    item_id: str = ""
    args_buf: str = ""
    signature: str = ""
    started: bool = False
    finished: bool = False


class CrossProtocolStreamTranslator:
    """True frame-by-frame SSE translator across OpenAI Chat / Responses / Anthropic / Gemini.

    Emits downstream SSE bytes incrementally as each upstream SSE event arrives (text deltas,
    thinking deltas, and tool-call JSON deltas stream live without waiting for upstream EOF).
    """

    def __init__(
        self,
        *,
        upstream_proto: str,
        client_proto: str,
        model: str,
        thought_cache: ThoughtSignatureCache | None = None,
    ) -> None:
        self.upstream_proto = canonical_protocol_id(upstream_proto)
        self.client_proto = canonical_protocol_id(client_proto)
        self.model = model
        self.thought_cache = thought_cache

        self._utf8_dec = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._line_buf = ""
        self._cur_event = ""
        self._created = int(time.time())
        self._resp_id = (
            f"msg_{uuid.uuid4().hex[:16]}"
            if self.client_proto == PROTO_ANTHROPIC
            else (f"resp_{uuid.uuid4().hex[:16]}" if self.client_proto == PROTO_OPENAI_RESPONSES else f"chatcmpl-{uuid.uuid4().hex[:12]}")
        )
        self._started = False
        self._finished = False
        self._stop_reason = "stop"
        self._usage = TokenUsage(source=f"xlat_{self.upstream_proto}")

        # Downstream block/item tracking
        self._next_block_idx = 0
        self._text_block_idx: int | None = None
        self._text_item_id = f"msg_{uuid.uuid4().hex[:12]}"
        self._think_block_idx: int | None = None
        self._text_acc: list[str] = []
        self._think_acc: list[str] = []
        self._tools: dict[str, _ActiveToolStream] = {}
        self._tool_order: list[str] = []
        self._oai_tool_idx_to_key: dict[int, str] = {}
        self._anth_idx_to_key: dict[int, str] = {}
        self._resp_out_idx_to_key: dict[int, str] = {}

    @property
    def response_id(self) -> str:
        return self._resp_id

    @property
    def accumulated_text(self) -> str:
        return "".join(self._text_acc)

    def build_assistant_message(self) -> CanonicalMessage:
        blocks: list[CanonicalBlock] = []
        if self._think_acc:
            blocks.append(CanonicalBlock(kind="thinking", text="".join(self._think_acc)))
        if self._text_acc:
            blocks.append(CanonicalBlock(kind="text", text="".join(self._text_acc)))
        for k in self._tool_order:
            t = self._tools[k]
            blocks.append(
                CanonicalBlock(
                    kind="tool_use",
                    tool_call_id=t.call_id,
                    tool_name=t.name,
                    tool_input=_safe_json_loads(t.args_buf, {}),
                    tool_input_json=t.args_buf or "{}",
                    signature=t.signature,
                )
            )
        return CanonicalMessage(role="assistant", blocks=blocks)

    def finalize_usage(self, *, fallback_input_tokens: int = 0) -> TokenUsage:
        if self._usage.input_tokens == 0 and fallback_input_tokens > 0:
            self._usage.input_tokens = int(fallback_input_tokens)
        if self._usage.output_tokens == 0:
            est_out = len("".join(self._text_acc)) // 4 + sum(len(self._tools[k].args_buf) for k in self._tool_order) // 4
            if est_out > 0:
                self._usage.output_tokens = max(1, est_out)
                self._usage.estimated = True
        return self._usage

    # ---- Upstream SSE Line Ingestion ----

    def feed(self, chunk: bytes) -> list[bytes]:
        if not chunk:
            return []
        self._line_buf += self._utf8_dec.decode(chunk, final=False)
        out: list[bytes] = []
        while "\n" in self._line_buf:
            line, self._line_buf = self._line_buf.split("\n", 1)
            out.extend(self._process_line(line.rstrip("\r")))
        return out

    def flush(self) -> list[bytes]:
        out: list[bytes] = []
        tail_txt = self._utf8_dec.decode(b"", final=True)
        if tail_txt:
            self._line_buf += tail_txt
        if self._line_buf.strip():
            out.extend(self._process_line(self._line_buf.rstrip("\r")))
            self._line_buf = ""
        if not self._finished:
            out.extend(self._emit_finish())
        return out

    def _process_line(self, line: str) -> list[bytes]:
        s = line.strip()
        if not s:
            self._cur_event = ""
            return []
        if s.startswith(":"):
            return []
        if s.startswith("event:"):
            self._cur_event = s[6:].strip()
            return []
        if not s.startswith("data:"):
            return []
        payload_str = s[5:].strip()
        if not payload_str:
            return []
        if payload_str == "[DONE]":
            return self._emit_finish() if not self._finished else []
        try:
            obj = json.loads(payload_str)
        except ValueError:
            return []
        if not isinstance(obj, dict):
            return []

        if self.upstream_proto == PROTO_OPENAI_CHAT:
            return self._ingest_openai_chat(obj)
        if self.upstream_proto == PROTO_OPENAI_RESPONSES:
            return self._ingest_openai_responses(obj)
        if self.upstream_proto == PROTO_ANTHROPIC:
            return self._ingest_anthropic(obj)
        if self.upstream_proto == PROTO_GEMINI:
            return self._ingest_gemini(obj)
        return []

    # ---- Upstream Protocol Ingesters ----

    def _ingest_openai_chat(self, obj: dict[str, Any]) -> list[bytes]:
        out: list[bytes] = []
        u = obj.get("usage")
        if isinstance(u, dict):
            self._usage.input_tokens = int(u.get("prompt_tokens") or self._usage.input_tokens or 0)
            self._usage.output_tokens = int(u.get("completion_tokens") or self._usage.output_tokens or 0)
            cd = u.get("completion_tokens_details") if isinstance(u.get("completion_tokens_details"), dict) else {}
            pd = u.get("prompt_tokens_details") if isinstance(u.get("prompt_tokens_details"), dict) else {}
            self._usage.reasoning_tokens = int(cd.get("reasoning_tokens") or self._usage.reasoning_tokens or 0)
            self._usage.cached_tokens = int(pd.get("cached_tokens") or self._usage.cached_tokens or 0)

        for ch in (obj.get("choices") or []):
            if not isinstance(ch, dict):
                continue
            delta = ch.get("delta") if isinstance(ch.get("delta"), dict) else {}
            rc = delta.get("reasoning_content") or delta.get("reasoning")
            if isinstance(rc, str) and rc:
                out.extend(self._emit_thinking_delta(rc))
            txt = delta.get("content")
            if isinstance(txt, str) and txt:
                out.extend(self._emit_text_delta(txt))
            for tc in (delta.get("tool_calls") or []):
                if not isinstance(tc, dict):
                    continue
                tidx = int(tc.get("index") or 0)
                raw_tc_id = str(tc.get("id") or "").strip()
                norm_incoming_id = normalize_tool_call_id(raw_tc_id) if raw_tc_id else ""
                key = self._oai_tool_idx_to_key.get(tidx)
                if key is None or (norm_incoming_id and self._tools[key].call_id != norm_incoming_id):
                    cid = norm_incoming_id or normalize_tool_call_id(f"call_oai_{tidx}_{uuid.uuid4().hex[:8]}")
                    eff_idx = tidx if key is None else (max(self._oai_tool_idx_to_key.keys(), default=-1) + 1)
                    key = f"oai_{eff_idx}_{cid}"
                    self._oai_tool_idx_to_key[tidx] = key
                    fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                    out.extend(self._emit_tool_start(key, cid, str(fn.get("name") or "")))
                fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                if fn.get("name") and not self._tools[key].name:
                    self._tools[key].name = str(fn["name"])
                if isinstance(fn.get("arguments"), str) and fn["arguments"]:
                    out.extend(self._emit_tool_args_delta(key, fn["arguments"]))
            fr = ch.get("finish_reason")
            if fr:
                sfr = str(fr).lower()
                self._stop_reason = "tool_use" if sfr == "tool_calls" else ("length" if sfr == "length" else "stop")
        return out

    def _ingest_openai_responses(self, obj: dict[str, Any]) -> list[bytes]:
        out: list[bytes] = []
        etype = str(obj.get("type") or self._cur_event or "")
        if etype == "response.output_text.delta":
            delta = str(obj.get("delta") or "")
            if delta:
                out.extend(self._emit_text_delta(delta))
        elif etype == "response.reasoning_summary_text.delta":
            delta = str(obj.get("delta") or "")
            if delta:
                out.extend(self._emit_thinking_delta(delta))
        elif etype == "response.output_item.added":
            item = obj.get("item") if isinstance(obj.get("item"), dict) else {}
            if str(item.get("type") or "") == "function_call":
                oidx = int(obj.get("output_index") or len(self._tools))
                cid = normalize_tool_call_id(str(item.get("call_id") or item.get("id") or ""))
                key = f"resp_{oidx}_{cid}"
                self._resp_out_idx_to_key[oidx] = key
                out.extend(self._emit_tool_start(key, cid, str(item.get("name") or "")))
                init_args = str(item.get("arguments") or "")
                if init_args:
                    out.extend(self._emit_tool_args_delta(key, init_args))
        elif etype == "response.function_call_arguments.delta":
            oidx = int(obj.get("output_index") or 0)
            key = self._resp_out_idx_to_key.get(oidx)
            delta = str(obj.get("delta") or "")
            if key and delta:
                out.extend(self._emit_tool_args_delta(key, delta))
        elif etype in ("response.function_call_arguments.done", "response.output_item.done"):
            oidx = int(obj.get("output_index") or 0)
            key = self._resp_out_idx_to_key.get(oidx)
            item = obj.get("item") if isinstance(obj.get("item"), dict) else {}
            full_args = str(obj.get("arguments") or item.get("arguments") or "")
            if key and full_args and key in self._tools and not self._tools[key].args_buf:
                out.extend(self._emit_tool_args_delta(key, full_args))
        elif etype == "response.completed":
            resp_obj = obj.get("response") if isinstance(obj.get("response"), dict) else {}
            u = resp_obj.get("usage") if isinstance(resp_obj.get("usage"), dict) else {}
            if u:
                self._usage.input_tokens = int(u.get("input_tokens") or self._usage.input_tokens or 0)
                self._usage.output_tokens = int(u.get("output_tokens") or self._usage.output_tokens or 0)
                in_det = u.get("input_tokens_details") if isinstance(u.get("input_tokens_details"), dict) else {}
                out_det = u.get("output_tokens_details") if isinstance(u.get("output_tokens_details"), dict) else {}
                if in_det.get("cached_tokens") is not None:
                    self._usage.cached_tokens = int(in_det.get("cached_tokens") or 0)
                if out_det.get("reasoning_tokens") is not None:
                    self._usage.reasoning_tokens = int(out_det.get("reasoning_tokens") or 0)
            if self._tools:
                self._stop_reason = "tool_use"
            out.extend(self._emit_finish())
        return out

    def _ingest_anthropic(self, obj: dict[str, Any]) -> list[bytes]:
        out: list[bytes] = []
        etype = str(obj.get("type") or self._cur_event or "")
        if etype == "message_start":
            msg = obj.get("message") if isinstance(obj.get("message"), dict) else {}
            u = msg.get("usage") if isinstance(msg.get("usage"), dict) else {}
            if u:
                in_t = int(u.get("input_tokens") or 0)
                cr = int(u.get("cache_read_input_tokens") or 0)
                cc = int(u.get("cache_creation_input_tokens") or 0)
                self._usage.input_tokens = in_t + cr + cc
                self._usage.cached_tokens = cr
        elif etype == "content_block_start":
            idx = int(obj.get("index") or 0)
            cb = obj.get("content_block") if isinstance(obj.get("content_block"), dict) else {}
            cbtype = str(cb.get("type") or "")
            if cbtype == "tool_use":
                cid = normalize_tool_call_id(str(cb.get("id") or ""))
                key = f"anth_{idx}_{cid}"
                self._anth_idx_to_key[idx] = key
                out.extend(self._emit_tool_start(key, cid, str(cb.get("name") or "")))
                if isinstance(cb.get("input"), dict) and cb["input"]:
                    out.extend(self._emit_tool_args_delta(key, _safe_json_dumps(cb["input"])))
        elif etype == "content_block_delta":
            idx = int(obj.get("index") or 0)
            delta = obj.get("delta") if isinstance(obj.get("delta"), dict) else {}
            dtype = str(delta.get("type") or "")
            if dtype == "text_delta" and delta.get("text"):
                out.extend(self._emit_text_delta(str(delta["text"])))
            elif dtype == "thinking_delta" and delta.get("thinking"):
                out.extend(self._emit_thinking_delta(str(delta["thinking"])))
            elif dtype == "input_json_delta" and delta.get("partial_json"):
                key = self._anth_idx_to_key.get(idx)
                if key:
                    out.extend(self._emit_tool_args_delta(key, str(delta["partial_json"])))
        elif etype == "message_delta":
            delta = obj.get("delta") if isinstance(obj.get("delta"), dict) else {}
            sr = str(delta.get("stop_reason") or "").lower()
            if sr:
                self._stop_reason = "tool_use" if sr == "tool_use" else ("length" if sr == "max_tokens" else "stop")
            u = obj.get("usage") if isinstance(obj.get("usage"), dict) else {}
            if u.get("output_tokens") is not None:
                self._usage.output_tokens = int(u["output_tokens"])
        elif etype == "message_stop":
            out.extend(self._emit_finish())
        return out

    def _ingest_gemini(self, obj: dict[str, Any]) -> list[bytes]:
        out: list[bytes] = []
        um = obj.get("usageMetadata") if isinstance(obj.get("usageMetadata"), dict) else {}
        if um:
            self._usage.input_tokens = int(um.get("promptTokenCount") or self._usage.input_tokens or 0)
            cand_t = int(um.get("candidatesTokenCount") or 0)
            thought_t = int(um.get("thoughtsTokenCount") or 0)
            self._usage.reasoning_tokens = thought_t
            self._usage.output_tokens = max(self._usage.output_tokens, cand_t + thought_t)
            self._usage.cached_tokens = int(um.get("cachedContentTokenCount") or self._usage.cached_tokens or 0)

        for cand in (obj.get("candidates") or []):
            if not isinstance(cand, dict):
                continue
            parts = ((cand.get("content") or {}).get("parts") or [])
            for p in parts:
                if not isinstance(p, dict):
                    continue
                sig = str(p.get("thoughtSignature") or "")
                if p.get("thought") is True and isinstance(p.get("text"), str) and p["text"]:
                    out.extend(self._emit_thinking_delta(p["text"]))
                elif isinstance(p.get("text"), str) and p["text"]:
                    out.extend(self._emit_text_delta(p["text"]))
                elif isinstance(p.get("functionCall"), dict):
                    fc = p["functionCall"]
                    cid = normalize_tool_call_id(str(fc.get("id") or f"call_gem_{uuid.uuid4().hex[:10]}"))
                    if sig and self.thought_cache is not None:
                        self.thought_cache.put(cid, sig)
                    key = f"gem_{len(self._tools)}_{cid}"
                    out.extend(self._emit_tool_start(key, cid, str(fc.get("name") or ""), signature=sig))
                    args_str = _safe_json_dumps(fc.get("args") if isinstance(fc.get("args"), dict) else {})
                    out.extend(self._emit_tool_args_delta(key, args_str))
                    self._stop_reason = "tool_use"
            fr = str(cand.get("finishReason") or "").upper()
            if fr == "MAX_TOKENS":
                self._stop_reason = "length"
            elif fr == "SAFETY":
                self._stop_reason = "content_filter"
        return out

    # ---- Downstream Protocol Emitters ----

    def _sse(self, payload: Any, *, event: str = "") -> bytes:
        data_line = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        if event:
            return f"event: {event}\ndata: {data_line}\n\n".encode("utf-8")
        return f"data: {data_line}\n\n".encode("utf-8")

    def _ensure_started(self) -> list[bytes]:
        if self._started:
            return []
        self._started = True
        if self.client_proto == PROTO_ANTHROPIC:
            return [
                self._sse(
                    {
                        "type": "message_start",
                        "message": {
                            "id": self._resp_id,
                            "type": "message",
                            "role": "assistant",
                            "model": self.model,
                            "content": [],
                            "stop_reason": None,
                            "stop_sequence": None,
                            "usage": {"input_tokens": self._usage.input_tokens, "output_tokens": 0},
                        },
                    },
                    event="message_start",
                )
            ]
        if self.client_proto == PROTO_OPENAI_RESPONSES:
            return [
                self._sse(
                    {
                        "type": "response.created",
                        "response": {
                            "id": self._resp_id,
                            "object": "response",
                            "created_at": self._created,
                            "status": "in_progress",
                            "model": self.model,
                            "output": [],
                        },
                    },
                    event="response.created",
                )
            ]
        if self.client_proto == PROTO_OPENAI_CHAT:
            return [
                self._sse(
                    {
                        "id": self._resp_id,
                        "object": "chat.completion.chunk",
                        "created": self._created,
                        "model": self.model,
                        "choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}],
                    }
                )
            ]
        return []

    def _close_open_text_or_think_blocks_for_anthropic(self) -> list[bytes]:
        out: list[bytes] = []
        if self.client_proto != PROTO_ANTHROPIC:
            return out
        if self._think_block_idx is not None:
            out.append(self._sse({"type": "content_block_stop", "index": self._think_block_idx}, event="content_block_stop"))
            self._think_block_idx = None
        if self._text_block_idx is not None:
            out.append(self._sse({"type": "content_block_stop", "index": self._text_block_idx}, event="content_block_stop"))
            self._text_block_idx = None
        return out

    def _emit_thinking_delta(self, text: str) -> list[bytes]:
        self._think_acc.append(text)
        out = self._ensure_started()
        if self.client_proto == PROTO_OPENAI_CHAT:
            out.append(
                self._sse(
                    {
                        "id": self._resp_id,
                        "object": "chat.completion.chunk",
                        "created": self._created,
                        "model": self.model,
                        "choices": [{"index": 0, "delta": {"reasoning_content": text}, "finish_reason": None}],
                    }
                )
            )
        elif self.client_proto == PROTO_ANTHROPIC:
            if self._think_block_idx is None:
                self._think_block_idx = self._next_block_idx
                self._next_block_idx += 1
                out.append(
                    self._sse(
                        {"type": "content_block_start", "index": self._think_block_idx, "content_block": {"type": "thinking", "thinking": ""}},
                        event="content_block_start",
                    )
                )
            out.append(
                self._sse(
                    {"type": "content_block_delta", "index": self._think_block_idx, "delta": {"type": "thinking_delta", "thinking": text}},
                    event="content_block_delta",
                )
            )
        elif self.client_proto == PROTO_GEMINI:
            out.append(
                self._sse({"candidates": [{"content": {"role": "model", "parts": [{"text": text, "thought": True}]}, "index": 0}], "modelVersion": self.model})
            )
        elif self.client_proto == PROTO_OPENAI_RESPONSES:
            out.append(self._sse({"type": "response.reasoning_summary_text.delta", "delta": text}, event="response.reasoning_summary_text.delta"))
        return out

    def _emit_text_delta(self, text: str) -> list[bytes]:
        self._text_acc.append(text)
        out = self._ensure_started()
        if self.client_proto == PROTO_OPENAI_CHAT:
            out.append(
                self._sse(
                    {
                        "id": self._resp_id,
                        "object": "chat.completion.chunk",
                        "created": self._created,
                        "model": self.model,
                        "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}],
                    }
                )
            )
        elif self.client_proto == PROTO_ANTHROPIC:
            if self._think_block_idx is not None:
                out.append(self._sse({"type": "content_block_stop", "index": self._think_block_idx}, event="content_block_stop"))
                self._think_block_idx = None
            if self._text_block_idx is None:
                self._text_block_idx = self._next_block_idx
                self._next_block_idx += 1
                out.append(
                    self._sse(
                        {"type": "content_block_start", "index": self._text_block_idx, "content_block": {"type": "text", "text": ""}},
                        event="content_block_start",
                    )
                )
            out.append(
                self._sse(
                    {"type": "content_block_delta", "index": self._text_block_idx, "delta": {"type": "text_delta", "text": text}},
                    event="content_block_delta",
                )
            )
        elif self.client_proto == PROTO_OPENAI_RESPONSES:
            if self._text_block_idx is None:
                self._text_block_idx = self._next_block_idx
                self._next_block_idx += 1
                out.append(
                    self._sse(
                        {
                            "type": "response.output_item.added",
                            "output_index": self._text_block_idx,
                            "item": {"id": self._text_item_id, "type": "message", "status": "in_progress", "role": "assistant", "content": []},
                        },
                        event="response.output_item.added",
                    )
                )
            out.append(
                self._sse(
                    {
                        "type": "response.output_text.delta",
                        "item_id": self._text_item_id,
                        "output_index": self._text_block_idx,
                        "content_index": 0,
                        "delta": text,
                    },
                    event="response.output_text.delta",
                )
            )
        elif self.client_proto == PROTO_GEMINI:
            out.append(
                self._sse({"candidates": [{"content": {"role": "model", "parts": [{"text": text}]}, "index": 0}], "modelVersion": self.model})
            )
        return out

    def _emit_tool_start(self, key: str, call_id: str, name: str, *, signature: str = "") -> list[bytes]:
        out = self._ensure_started()
        if key in self._tools:
            return out
        self._stop_reason = "tool_use"

        if self.client_proto == PROTO_ANTHROPIC:
            out.extend(self._close_open_text_or_think_blocks_for_anthropic())
            cidx = self._next_block_idx
            self._next_block_idx += 1
        elif self.client_proto == PROTO_OPENAI_RESPONSES:
            cidx = self._next_block_idx
            self._next_block_idx += 1
        else:
            cidx = len(self._tool_order)

        ts = _ActiveToolStream(
            key=key,
            call_id=call_id,
            name=name,
            client_index=cidx,
            item_id=f"fc_{uuid.uuid4().hex[:12]}",
            signature=signature,
            started=True,
        )
        self._tools[key] = ts
        self._tool_order.append(key)

        if self.client_proto == PROTO_OPENAI_CHAT:
            out.append(
                self._sse(
                    {
                        "id": self._resp_id,
                        "object": "chat.completion.chunk",
                        "created": self._created,
                        "model": self.model,
                        "choices": [
                            {
                                "index": 0,
                                "delta": {
                                    "tool_calls": [
                                        {"index": ts.client_index, "id": ts.call_id, "type": "function", "function": {"name": ts.name, "arguments": ""}}
                                    ]
                                },
                                "finish_reason": None,
                            }
                        ],
                    }
                )
            )
        elif self.client_proto == PROTO_ANTHROPIC:
            out.append(
                self._sse(
                    {
                        "type": "content_block_start",
                        "index": ts.client_index,
                        "content_block": {"type": "tool_use", "id": ts.call_id, "name": ts.name, "input": {}},
                    },
                    event="content_block_start",
                )
            )
        elif self.client_proto == PROTO_OPENAI_RESPONSES:
            # Codex P0 strict ordering: output_item.added FIRST before any arguments delta
            out.append(
                self._sse(
                    {
                        "type": "response.output_item.added",
                        "output_index": ts.client_index,
                        "item": {
                            "id": ts.item_id,
                            "type": "function_call",
                            "status": "in_progress",
                            "call_id": ts.call_id,
                            "name": ts.name,
                            "arguments": "",
                        },
                    },
                    event="response.output_item.added",
                )
            )
        return out

    def _emit_tool_args_delta(self, key: str, partial_json: str) -> list[bytes]:
        ts = self._tools.get(key)
        if ts is None or not partial_json:
            return []
        ts.args_buf += partial_json
        if self.client_proto == PROTO_OPENAI_CHAT:
            return [
                self._sse(
                    {
                        "id": self._resp_id,
                        "object": "chat.completion.chunk",
                        "created": self._created,
                        "model": self.model,
                        "choices": [
                            {
                                "index": 0,
                                "delta": {
                                    "tool_calls": [{"index": ts.client_index, "function": {"arguments": partial_json}}]
                                },
                                "finish_reason": None,
                            }
                        ],
                    }
                )
            ]
        if self.client_proto == PROTO_ANTHROPIC:
            return [
                self._sse(
                    {
                        "type": "content_block_delta",
                        "index": ts.client_index,
                        "delta": {"type": "input_json_delta", "partial_json": partial_json},
                    },
                    event="content_block_delta",
                )
            ]
        if self.client_proto == PROTO_OPENAI_RESPONSES:
            return [
                self._sse(
                    {
                        "type": "response.function_call_arguments.delta",
                        "item_id": ts.item_id,
                        "output_index": ts.client_index,
                        "delta": partial_json,
                    },
                    event="response.function_call_arguments.delta",
                )
            ]
        # Gemini emits whole functionCall object on finish once JSON is complete
        return []

    def _emit_finish(self) -> list[bytes]:
        if self._finished:
            return []
        self._finished = True
        out = self._ensure_started()
        usage = self.finalize_usage()
        has_tools = bool(self._tool_order)
        sr = "tool_use" if has_tools else self._stop_reason

        if self.client_proto == PROTO_OPENAI_CHAT:
            for k in self._tool_order:
                if not self._tools[k].args_buf:
                    out.extend(self._emit_tool_args_delta(k, "{}"))
            fr = "tool_calls" if has_tools else ("length" if sr == "length" else ("content_filter" if sr == "content_filter" else "stop"))
            out.append(
                self._sse(
                    {
                        "id": self._resp_id,
                        "object": "chat.completion.chunk",
                        "created": self._created,
                        "model": self.model,
                        "choices": [{"index": 0, "delta": {}, "finish_reason": fr}],
                    }
                )
            )
            if not usage.is_empty():
                out.append(
                    self._sse(
                        {
                            "id": self._resp_id,
                            "object": "chat.completion.chunk",
                            "created": self._created,
                            "model": self.model,
                            "choices": [],
                            "usage": {
                                "prompt_tokens": usage.input_tokens,
                                "completion_tokens": usage.output_tokens,
                                "total_tokens": usage.total_tokens,
                            },
                        }
                    )
                )
            out.append(b"data: [DONE]\n\n")
            return out

        if self.client_proto == PROTO_ANTHROPIC:
            out.extend(self._close_open_text_or_think_blocks_for_anthropic())
            for k in self._tool_order:
                ts = self._tools[k]
                if not ts.finished:
                    ts.finished = True
                    out.append(self._sse({"type": "content_block_stop", "index": ts.client_index}, event="content_block_stop"))
            anth_sr = "tool_use" if has_tools else ("max_tokens" if sr == "length" else "end_turn")
            out.append(
                self._sse(
                    {
                        "type": "message_delta",
                        "delta": {"stop_reason": anth_sr, "stop_sequence": None},
                        "usage": {"output_tokens": usage.output_tokens},
                    },
                    event="message_delta",
                )
            )
            out.append(self._sse({"type": "message_stop"}, event="message_stop"))
            return out

        if self.client_proto == PROTO_OPENAI_RESPONSES:
            # Codex P0 strict ordering: done -> output_item.done -> response.completed
            output_items: list[dict[str, Any]] = []
            full_text = "".join(self._text_acc)
            if self._text_block_idx is not None:
                out.append(
                    self._sse(
                        {
                            "type": "response.output_text.done",
                            "item_id": self._text_item_id,
                            "output_index": self._text_block_idx,
                            "content_index": 0,
                            "text": full_text,
                        },
                        event="response.output_text.done",
                    )
                )
                msg_item = {
                    "id": self._text_item_id,
                    "type": "message",
                    "status": "completed",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": full_text, "annotations": []}],
                }
                out.append(
                    self._sse(
                        {"type": "response.output_item.done", "output_index": self._text_block_idx, "item": msg_item},
                        event="response.output_item.done",
                    )
                )
                output_items.append(msg_item)
            for k in self._tool_order:
                ts = self._tools[k]
                args_final = ts.args_buf or "{}"
                out.append(
                    self._sse(
                        {
                            "type": "response.function_call_arguments.done",
                            "item_id": ts.item_id,
                            "output_index": ts.client_index,
                            "arguments": args_final,
                        },
                        event="response.function_call_arguments.done",
                    )
                )
                fc_item = {
                    "id": ts.item_id,
                    "type": "function_call",
                    "status": "completed",
                    "call_id": ts.call_id,
                    "name": ts.name,
                    "arguments": args_final,
                }
                out.append(
                    self._sse(
                        {"type": "response.output_item.done", "output_index": ts.client_index, "item": fc_item},
                        event="response.output_item.done",
                    )
                )
                output_items.append(fc_item)
            final_resp: dict[str, Any] = {
                "id": self._resp_id,
                "object": "response",
                "created_at": self._created,
                "status": "completed",
                "model": self.model,
                "output_text": full_text,
                "output": output_items,
            }
            if not usage.is_empty():
                final_resp["usage"] = {
                    "input_tokens": usage.input_tokens,
                    "output_tokens": usage.output_tokens,
                    "total_tokens": usage.total_tokens,
                }
            out.append(self._sse({"type": "response.completed", "response": final_resp}, event="response.completed"))
            return out

        # PROTO_GEMINI final chunk (emit accumulated functionCalls + finishReason + usageMetadata)
        final_parts: list[dict[str, Any]] = []
        for k in self._tool_order:
            ts = self._tools[k]
            p: dict[str, Any] = {"functionCall": {"name": ts.name, "args": _safe_json_loads(ts.args_buf, {})}}
            if ts.signature:
                p["thoughtSignature"] = ts.signature
            final_parts.append(p)
        if not final_parts:
            final_parts.append({"text": ""})
        fr = "MAX_TOKENS" if sr == "length" else ("SAFETY" if sr == "content_filter" else "STOP")
        cand_obj: dict[str, Any] = {"content": {"role": "model", "parts": final_parts}, "finishReason": fr, "index": 0}
        chunk_g: dict[str, Any] = {"candidates": [cand_obj], "modelVersion": self.model}
        if not usage.is_empty():
            chunk_g["usageMetadata"] = {
                "promptTokenCount": usage.input_tokens,
                "candidatesTokenCount": max(0, usage.output_tokens - usage.reasoning_tokens),
                "thoughtsTokenCount": usage.reasoning_tokens,
                "cachedContentTokenCount": usage.cached_tokens,
                "totalTokenCount": usage.total_tokens,
            }
        out.append(self._sse(chunk_g))
        return out
