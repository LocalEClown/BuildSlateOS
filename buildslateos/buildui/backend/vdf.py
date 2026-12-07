"""Text VDF and binary shortcuts.vdf parsers (ported cleanly from v0.5.8)."""

from __future__ import annotations

import re
import struct
from typing import Any, Dict, List, Optional


_VDF_TOKEN_RE = re.compile(r'"((?:\\.|[^"\\])*)"|([{}])')


def parse_text_vdf(text: str) -> Dict[str, Any]:
    """Parse Steam KeyValues text VDF (`libraryfolders.vdf`, `appmanifest_*.acf`, `localconfig.vdf`)."""
    root: Dict[str, Any] = {}
    stack: List[Dict[str, Any]] = [root]
    pending_key: Optional[str] = None

    for m in _VDF_TOKEN_RE.finditer(text or ""):
        quoted, brace = m.group(1), m.group(2)
        if quoted is not None:
            val = (
                quoted.replace(r"\\", "\\")
                .replace(r'\"', '"')
                .replace(r"\n", "\n")
                .replace(r"\t", "\t")
            )
            if pending_key is None:
                pending_key = val
            else:
                stack[-1][pending_key] = val
                pending_key = None
        elif brace == "{":
            child: Dict[str, Any] = {}
            if pending_key is not None:
                stack[-1][pending_key] = child
                pending_key = None
            stack.append(child)
        elif brace == "}":
            if len(stack) > 1:
                stack.pop()
            pending_key = None
    return root


def walk_vdf_ci(obj: Any, *keys: str) -> Any:
    """Case-insensitive nested lookup inside a parsed VDF dictionary."""
    cur = obj
    for key in keys:
        if not isinstance(cur, dict):
            return None
        target = key.lower()
        found = None
        for k, v in cur.items():
            if str(k).lower() == target:
                found = v
                break
        if found is None:
            return None
        cur = found
    return cur


def parse_binary_vdf(data: bytes) -> Dict[str, Any]:
    """Parse Steam binary VDF (`userdata/<id>/config/shortcuts.vdf`)."""
    pos = 0
    n = len(data)

    def read_cstr() -> str:
        nonlocal pos
        end = data.find(b"\x00", pos)
        if end == -1:
            end = n
        s = data[pos:end].decode("utf-8", errors="replace")
        pos = min(n, end + 1)
        return s

    def read_map() -> Dict[str, Any]:
        nonlocal pos
        out: Dict[str, Any] = {}
        while pos < n:
            t = data[pos]
            pos += 1
            if t == 0x08:  # End of map
                break
            key = read_cstr()
            if t == 0x00:  # Sub-map
                out[key] = read_map()
            elif t == 0x01:  # String
                out[key] = read_cstr()
            elif t == 0x02:  # Int32
                if pos + 4 <= n:
                    out[key] = struct.unpack_from("<i", data, pos)[0]
                    pos += 4
                else:
                    out[key] = 0
            elif t == 0x03:  # Float32
                if pos + 4 <= n:
                    out[key] = struct.unpack_from("<f", data, pos)[0]
                    pos += 4
                else:
                    out[key] = 0.0
            elif t == 0x07:  # Uint64
                if pos + 8 <= n:
                    out[key] = struct.unpack_from("<Q", data, pos)[0]
                    pos += 8
                else:
                    out[key] = 0
            else:
                break
        return out

    return read_map()
