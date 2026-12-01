# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import datetime
import hashlib
import json
import os
import threading
from typing import Any, Dict, Optional, Tuple

_cache_lock = threading.Lock()
_index_lock = threading.Lock()

_cache_dir: Optional[str] = None
_read_enabled: bool = False
_write_enabled: bool = False
_seq_counts: Dict[str, int] = {}


def configure_llm_cache(
    cache_dir: Optional[str],
    enable_read: bool = False,
    enable_write: bool = True,
    reset_seq: bool = True,
) -> None:
    """Configures per-run call-level LLM/image cache directory and read/write flags."""
    global _cache_dir, _read_enabled, _write_enabled
    with _cache_lock:
        _cache_dir = cache_dir
        _read_enabled = bool(enable_read and cache_dir)
        _write_enabled = bool(enable_write and cache_dir)
        if reset_seq:
            _seq_counts.clear()
    if cache_dir and enable_write:
        os.makedirs(cache_dir, exist_ok=True)


def disable_llm_cache() -> None:
    """Disables call-level LLM/image caching and resets sequence counters."""
    global _cache_dir, _read_enabled, _write_enabled
    with _cache_lock:
        _cache_dir = None
        _read_enabled = False
        _write_enabled = False
        _seq_counts.clear()


def extract_prompt_preview(content: Any, max_chars: int = 300) -> str:
    """Extracts a compact human-readable preview without dumping base64 payloads."""
    if isinstance(content, str):
        return content[:max_chars]
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                item_type = item.get("type")
                if item_type == "text":
                    parts.append(str(item.get("text") or ""))
                elif item_type == "image_url":
                    parts.append("[image]")
                else:
                    parts.append(f"[{item_type or 'part'}]")
            else:
                parts.append(str(item))
        return "\n".join(parts)[:max_chars]
    return str(content)[:max_chars]


def allocate_cache_slot(
    call_type: str, key_payload: Dict[str, Any]
) -> Tuple[Optional[str], bool, bool]:
    """Allocates a deterministic slot path (handling identical repeated calls via seq)."""
    with _cache_lock:
        if not _cache_dir or (not _read_enabled and not _write_enabled):
            return None, False, False

        serialized = json.dumps(
            {"call_type": call_type, "payload": key_payload},
            sort_keys=True,
            ensure_ascii=False,
            default=str,
        )
        digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:24]
        base_key = f"{call_type}_{digest}"
        seq = _seq_counts.get(base_key, 0)
        _seq_counts[base_key] = seq + 1

        cache_path = os.path.join(_cache_dir, f"{base_key}__{seq}.json")
        return cache_path, _read_enabled, _write_enabled


def read_llm_cache(cache_path: Optional[str]) -> Optional[Dict[str, Any]]:
    """Reads a cached LLM/image response JSON file; returns None on miss or error."""
    if not cache_path or not os.path.exists(cache_path):
        return None
    try:
        with open(cache_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def write_llm_cache(cache_path: Optional[str], record: Dict[str, Any]) -> None:
    """Atomically persists a single LLM/image call result and appends to index.jsonl."""
    if not cache_path:
        return
    try:
        cache_dir = os.path.dirname(cache_path)
        if cache_dir:
            os.makedirs(cache_dir, exist_ok=True)

        payload = dict(record)
        if "saved_at" not in payload:
            payload["saved_at"] = datetime.datetime.now().isoformat(timespec="seconds")

        tmp_path = f"{cache_path}.{threading.get_ident()}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
        os.replace(tmp_path, cache_path)

        if cache_dir:
            index_path = os.path.join(cache_dir, "index.jsonl")
            index_entry = {
                "saved_at": payload.get("saved_at"),
                "call_type": payload.get("call_type"),
                "model_name": payload.get("model_name"),
                "file": os.path.basename(cache_path),
                "prompt_preview": payload.get("prompt_preview", ""),
            }
            with _index_lock:
                with open(index_path, "a", encoding="utf-8") as idx_f:
                    idx_f.write(json.dumps(index_entry, ensure_ascii=False) + "\n")
    except Exception as e:
        print(f"Warning: Failed to write LLM cache {cache_path}: {e}")
