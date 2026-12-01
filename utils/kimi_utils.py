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

import base64
import json
import mimetypes
import os
import re
import threading
import time
from collections import deque
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

import dotenv
import requests

from utils.llm_cache import (
    allocate_cache_slot,
    extract_prompt_preview,
    read_llm_cache,
    write_llm_cache,
)

try:
    import json_repair  # type: ignore
except ImportError:
    json_repair = None

dot_file = os.path.join(os.path.dirname(__file__), "../.env")
dotenv.load_dotenv(dot_file)

DEFAULT_MOONSHOT_BASE_URL = "https://api.moonshot.cn/v1"

_kimi_rate_lock = threading.Lock()
_kimi_request_timestamps: deque = deque()
_kimi_sem_lock = threading.Lock()
_kimi_concurrency_sem: Optional[threading.BoundedSemaphore] = None
_kimi_concurrency_sem_limit: Optional[int] = None


def _get_kimi_rpm_limit() -> int:
    try:
        return max(0, int(os.getenv("KIMI_RPM_LIMIT", "90")))
    except (TypeError, ValueError):
        return 90


def _get_kimi_max_concurrency() -> int:
    try:
        return max(0, int(os.getenv("KIMI_MAX_CONCURRENCY", "12")))
    except (TypeError, ValueError):
        return 12


def _get_kimi_concurrency_semaphore() -> Optional[threading.BoundedSemaphore]:
    global _kimi_concurrency_sem, _kimi_concurrency_sem_limit
    limit = _get_kimi_max_concurrency()
    if limit <= 0:
        return None
    with _kimi_sem_lock:
        if _kimi_concurrency_sem is None or _kimi_concurrency_sem_limit != limit:
            _kimi_concurrency_sem = threading.BoundedSemaphore(limit)
            _kimi_concurrency_sem_limit = limit
        return _kimi_concurrency_sem


def _wait_for_kimi_rate_limit() -> None:
    """Thread-safe global sliding-window RPM rate limiter for Kimi API."""
    rpm_limit = _get_kimi_rpm_limit()
    if rpm_limit <= 0:
        return

    window_sec = 61.0
    with _kimi_rate_lock:
        while True:
            now = time.monotonic()
            while _kimi_request_timestamps and (now - _kimi_request_timestamps[0]) >= window_sec:
                _kimi_request_timestamps.popleft()
            if len(_kimi_request_timestamps) < rpm_limit:
                _kimi_request_timestamps.append(now)
                return
            sleep_for = window_sec - (now - _kimi_request_timestamps[0])
            if sleep_for > 0:
                time.sleep(sleep_for)


def get_moonshot_config() -> Tuple[str, str]:
    """Returns (api_key, base_url) for Moonshot / Kimi API."""
    api_key = os.getenv("MOONSHOT_API_KEY")
    if not api_key:
        raise ValueError("MOONSHOT_API_KEY must be set to use Kimi models.")
    base_url = os.getenv("MOONSHOT_BASE_URL", DEFAULT_MOONSHOT_BASE_URL).rstrip("/")
    return api_key, base_url


def parse_kimi_json_results(response: str):
    if not response or not isinstance(response, str):
        return None

    json_pattern = r"```json(.*?)```"
    matches = re.findall(json_pattern, response, re.DOTALL)

    if not matches:
        json_pattern = r"(\{.*\}|\[.*\])"
        matches = re.findall(json_pattern, response, re.DOTALL)

    for json_string in matches:
        json_string = json_string.strip()
        try:
            return json.loads(json_string)
        except json.JSONDecodeError:
            try:
                json_string_clean = re.sub(r"[\x00-\x1F\x7F]", "", json_string)
                json_string_clean = re.sub(r",\s*([\]}])", r"\1", json_string_clean)
                json_string_clean = re.sub(
                    r'\\(?![\\"/bfnrtu])', r"\\\\", json_string_clean
                )
                return json.loads(json_string_clean)
            except json.JSONDecodeError:
                if json_repair is not None:
                    try:
                        repaired = json_repair.loads(json_string)
                        if isinstance(repaired, (dict, list)):
                            return repaired
                    except Exception:
                        pass
                continue

    for start_char, end_char in [("{", "}"), ("[", "]")]:
        try:
            start_idx = response.find(start_char)
            end_idx = response.rfind(end_char)
            if start_idx != -1 and end_idx != -1 and end_idx > start_idx:
                json_string = response[start_idx : end_idx + 1]
                json_string_clean = re.sub(r"[\x00-\x1F\x7F]", "", json_string)
                json_string_clean = re.sub(r",\s*([\]}])", r"\1", json_string_clean)
                json_string_clean = re.sub(
                    r'\\(?![\\"/bfnrtu])', r"\\\\", json_string_clean
                )
                return json.loads(json_string_clean)
        except Exception:
            if json_repair is not None:
                try:
                    start_idx = response.find(start_char)
                    end_idx = response.rfind(end_char)
                    if start_idx != -1 and end_idx != -1 and end_idx > start_idx:
                        repaired = json_repair.loads(response[start_idx : end_idx + 1])
                        if isinstance(repaired, (dict, list)):
                            return repaired
                except Exception:
                    pass

    return None


def parse_kimi_latex_results(response: str) -> str:
    if not response or not isinstance(response, str):
        return ""
    match = re.search(r"```latex\s*(.*?)\s*```", response.strip(), re.DOTALL)
    if match:
        return match.group(1)
    return response


def parse_kimi_json_latex_response(response_text: str) -> str:
    """
    Extracts the JSON worklog and the LaTeX code from the LLM response.
    """
    result: Dict[str, Any] = {"json": None, "latex": None}

    json_match = re.search(r"```json\s*(.*?)\s*```", response_text, re.DOTALL)
    if json_match:
        try:
            result["json"] = json.loads(json_match.group(1))
        except json.JSONDecodeError:
            if json_repair is not None:
                try:
                    result["json"] = json_repair.loads(json_match.group(1))
                except Exception:
                    print(" >> Error: Failed to parse JSON worklog from response.")
                    result["json"] = {"error": "Invalid JSON format returned"}
            else:
                print(" >> Error: Failed to parse JSON worklog from response.")
                result["json"] = {"error": "Invalid JSON format returned"}

    latex_match = re.search(r"```latex\s*(.*?)\s*```", response_text, re.DOTALL)
    if latex_match:
        result["latex"] = latex_match.group(1)
    else:
        print(" >> Warning: No ```latex``` block found.")

    return json.dumps(result)


def get_kimi_image_part_from_path(image_path: str) -> Dict[str, Any]:
    mime_type, _ = mimetypes.guess_type(image_path)
    if not mime_type or not mime_type.startswith("image/"):
        mime_type = "image/png"
    with open(image_path, "rb") as image_file:
        base64_image = base64.b64encode(image_file.read()).decode("utf-8")
    return get_kimi_image_part_from_base64(base64_image, mime_type=mime_type)


def get_kimi_image_part_from_base64(
    base64_str: str, mime_type: str = "image/jpeg"
) -> Dict[str, Any]:
    return {
        "type": "image_url",
        "image_url": {
            "url": f"data:{mime_type};base64,{base64_str}",
        },
    }


def _sanitize_kimi_configs(
    model_name: str, generation_configs: Optional[Dict[str, Any]]
) -> Tuple[Optional[str], Dict[str, Any]]:
    """Extracts system_instruction and drops unsupported/invalid parameters for Kimi."""
    configs = dict(generation_configs) if generation_configs else {}
    system_instruction = configs.pop("system_instruction", None)

    for unsupported_key in (
        "tools",
        "response_modalities",
        "image_config",
        "candidate_count",
    ):
        configs.pop(unsupported_key, None)

    model_lower = model_name.lower()
    # kimi-k3* / kimi-k2.5* always-on reasoning models reject any temperature != 1
    if "kimi-k3" in model_lower or "kimi-k2.5" in model_lower:
        configs.pop("temperature", None)

    return system_instruction, configs


def _consume_sse_chat_completion(
    resp: requests.Response,
    timeout: int = 1200,
) -> Dict[str, Any]:
    """Consumes a Moonshot OpenAI-compatible SSE stream into a chat.completion dict."""
    resp.encoding = "utf-8"
    start_ts = time.monotonic()
    deadline = start_ts + timeout
    last_heartbeat = start_ts

    content_parts: List[str] = []
    reasoning_parts: List[str] = []
    tool_calls_by_index: Dict[int, Dict[str, Any]] = {}
    finish_reason: Optional[str] = None

    for raw_line in resp.iter_lines(decode_unicode=True):
        now = time.monotonic()
        if now > deadline:
            raise requests.ReadTimeout(
                f"Kimi SSE stream exceeded total timeout of {timeout}s"
            )
        if not raw_line:
            continue
        line = raw_line.strip()
        if not line.startswith("data:"):
            continue
        data_str = line[5:].strip()
        if data_str == "[DONE]":
            break
        try:
            chunk = json.loads(data_str)
        except json.JSONDecodeError:
            continue

        if chunk.get("error"):
            raise RuntimeError(f"Kimi stream error: {chunk['error']}")

        choices = chunk.get("choices") or []
        if choices:
            choice = choices[0]
            if choice.get("finish_reason") is not None:
                finish_reason = choice.get("finish_reason")
            delta = choice.get("delta") or {}

            delta_content = delta.get("content")
            if delta_content:
                content_parts.append(delta_content)

            delta_reasoning = delta.get("reasoning_content")
            if delta_reasoning:
                reasoning_parts.append(delta_reasoning)

            for tc_delta in delta.get("tool_calls") or []:
                idx = tc_delta.get("index")
                if idx is None:
                    idx = len(tool_calls_by_index)
                else:
                    idx = int(idx)
                slot = tool_calls_by_index.setdefault(
                    idx,
                    {
                        "id": "",
                        "type": "function",
                        "function": {"name": "", "arguments": ""},
                    },
                )
                if tc_delta.get("id"):
                    slot["id"] = tc_delta["id"]
                if tc_delta.get("type"):
                    slot["type"] = tc_delta["type"]
                fn_delta = tc_delta.get("function") or {}
                if fn_delta.get("name"):
                    slot["function"]["name"] += fn_delta["name"]
                if fn_delta.get("arguments"):
                    slot["function"]["arguments"] += fn_delta["arguments"]

        if now - last_heartbeat >= 30:
            r_chars = sum(len(x) for x in reasoning_parts)
            c_chars = sum(len(x) for x in content_parts)
            print(
                f"⏳ [Kimi Stream] receiving... ({int(now - start_ts)}s elapsed, reasoning={r_chars} chars, content={c_chars} chars)"
            )
            last_heartbeat = now

    content_str = "".join(content_parts)
    msg: Dict[str, Any] = {
        "role": "assistant",
        "content": content_str if (content_parts or not tool_calls_by_index) else None,
    }
    if reasoning_parts:
        msg["reasoning_content"] = "".join(reasoning_parts)
    if tool_calls_by_index:
        msg["tool_calls"] = [
            tool_calls_by_index[i] for i in sorted(tool_calls_by_index.keys())
        ]

    return {
        "choices": [
            {
                "index": 0,
                "message": msg,
                "finish_reason": finish_reason,
            }
        ]
    }


def _post_chat_completions(
    payload: Dict[str, Any],
    api_key: str,
    base_url: str,
    timeout: int = 1200,
    http_max_retries: int = 2,
) -> Dict[str, Any]:
    sem = _get_kimi_concurrency_semaphore()
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    req_payload = dict(payload)
    req_payload["stream"] = True

    last_err: Optional[Exception] = None
    for http_attempt in range(http_max_retries):
        try:
            if sem is not None:
                sem.acquire()
            try:
                _wait_for_kimi_rate_limit()
                with requests.post(
                    f"{base_url}/chat/completions",
                    headers=headers,
                    json=req_payload,
                    timeout=(30, timeout),
                    stream=True,
                ) as resp:
                    status_code = resp.status_code
                    if status_code == 200:
                        ctype = (resp.headers.get("Content-Type") or "").lower()
                        if "text/event-stream" in ctype:
                            return _consume_sse_chat_completion(resp, timeout=timeout)
                        return resp.json()
                    err_text = resp.text[:500]
            finally:
                if sem is not None:
                    sem.release()

            err_msg = f"Kimi API HTTP {status_code}: {err_text}"
            if status_code == 429 or status_code >= 500:
                last_err = RuntimeError(err_msg)
                if http_attempt + 1 < http_max_retries:
                    delay = (
                        min(60, 10 * (http_attempt + 1))
                        if status_code == 429
                        else 3 * (http_attempt + 1)
                    )
                    print(
                        f"Warning: {err_msg} (HTTP retry {http_attempt + 1}/{http_max_retries} in {delay}s)"
                    )
                    time.sleep(delay)
                    continue
            raise RuntimeError(err_msg)
        except requests.RequestException as req_err:
            last_err = req_err
            if http_attempt + 1 < http_max_retries:
                delay = 3 * (http_attempt + 1)
                print(
                    f"Warning: Kimi request error: {req_err} (HTTP retry {http_attempt + 1}/{http_max_retries} in {delay}s)"
                )
                time.sleep(delay)
                continue
            raise

    if last_err is not None:
        raise last_err
    raise RuntimeError("Kimi HTTP request failed unexpectedly")


def _is_non_retryable_error(error_msg: str) -> bool:
    lowered = error_msg.lower()
    return (
        "maximum number of tokens allowed" in lowered
        or "context_length_exceeded" in lowered
        or "http 400" in lowered
        or "400 bad request" in lowered
        or "invalid_request_error" in lowered
        or "http 401" in lowered
        or "http 403" in lowered
        or "http 404" in lowered
        or "authentication" in lowered
        or "invalid_api_key" in lowered
        or "insufficient_balance" in lowered
        or "exceeded_current_quota" in lowered
    )


def _compute_retry_delay(error_msg: str, attempt: int, base_interval_sec: int) -> float:
    lowered = error_msg.lower()
    if "http 429" in lowered or "rate_limit" in lowered:
        return min(60, 10 * (attempt + 1))
    return base_interval_sec * (2 ** (attempt - 1)) if attempt > 0 else 0


def call_kimi_with_content(
    content: Union[str, List[Dict[str, Any]]],
    model_name: str = "kimi-k3.1-pro",
    max_retries: int = 3,
    base_interval_sec: int = 5,
    result_parsing_func: Callable = parse_kimi_json_results,
    generation_configs: Optional[Dict[str, Any]] = None,
    check_parsed_response_not_none: bool = True,
    system_prompt: Optional[str] = None,
    timeout: int = 1200,
) -> Dict[str, Any]:
    """Calls Kimi Chat Completions API with retry logic and exponential backoff."""
    api_key, base_url = get_moonshot_config()
    extracted_sys, clean_configs = _sanitize_kimi_configs(model_name, generation_configs)
    final_system_prompt = system_prompt if system_prompt is not None else extracted_sys

    raw_response = None
    parsed_response = None

    cache_path, cache_can_read, cache_can_write = allocate_cache_slot(
        "kimi_chat",
        {
            "model_name": model_name,
            "system_prompt": final_system_prompt,
            "content": content,
            "configs": clean_configs,
        },
    )
    if cache_can_read and cache_path:
        cached = read_llm_cache(cache_path)
        if cached and cached.get("raw_response") is not None:
            try:
                cached_parsed = result_parsing_func(cached["raw_response"])
            except Exception:
                cached_parsed = None
            if (not check_parsed_response_not_none) or (cached_parsed is not None):
                print(
                    f"⏭️ [LLM Cache Hit] kimi_chat ({model_name}) <- {os.path.basename(cache_path)}"
                )
                return {
                    "raw_response": cached["raw_response"],
                    "parsed_response": cached_parsed,
                }

    for attempt in range(max_retries):
        try:
            messages: List[Dict[str, Any]] = []
            if final_system_prompt:
                messages.append({"role": "system", "content": final_system_prompt})
            messages.append({"role": "user", "content": content})

            payload: Dict[str, Any] = {
                "model": model_name,
                "messages": messages,
                **clean_configs,
            }
            data = _post_chat_completions(
                payload, api_key=api_key, base_url=base_url, timeout=timeout
            )
            choices = data.get("choices") or []
            if not choices:
                raise ValueError(f"Empty choices returned by Kimi API: {data}")
            message = choices[0].get("message") or {}
            raw_response = message.get("content")
            if raw_response is None:
                raise ValueError(f"Incomplete response from Kimi API (empty content): {data}")

            parsed_response = result_parsing_func(raw_response)

            if check_parsed_response_not_none:
                assert (
                    parsed_response is not None
                ), f"Parsed response is None, Here is the raw response:\n{raw_response}"

            if cache_can_write and cache_path:
                write_llm_cache(
                    cache_path,
                    {
                        "call_type": "kimi_chat",
                        "model_name": model_name,
                        "prompt_preview": extract_prompt_preview(content),
                        "raw_response": raw_response,
                    },
                )

            return {
                "raw_response": raw_response,
                "parsed_response": parsed_response,
            }

        except Exception as e:
            error_msg = str(e)
            print(
                f"Warning: Kimi API call (model={model_name}) failed on attempt {attempt + 1} of {max_retries}. Error: {error_msg}"
            )

            if _is_non_retryable_error(error_msg):
                print("Detected non-retryable 400 / token-limit error. Not retrying.")
                raise e

            if attempt + 1 == max_retries:
                print(f"Error: All {max_retries} retry attempts failed.")
                raise e

            delay = _compute_retry_delay(error_msg, attempt, base_interval_sec)
            print(f"Retrying in {delay} seconds...")
            if delay > 0:
                time.sleep(delay)

    print("Error: Exited retry loop unexpectedly.")
    return {"raw_response": raw_response, "parsed_response": parsed_response}


def call_kimi_with_text_prompt(
    prompt: str,
    model_name: str = "kimi-k3.1-pro",
    result_parsing_func: Callable = parse_kimi_json_results,
    generation_configs: Optional[Dict[str, Any]] = None,
    check_parsed_response_not_none: bool = True,
    max_retries: int = 3,
    base_interval_sec: int = 5,
    system_prompt: Optional[str] = None,
    timeout: int = 1200,
) -> Dict[str, Any]:
    return call_kimi_with_content(
        content=prompt,
        model_name=model_name,
        max_retries=max_retries,
        base_interval_sec=base_interval_sec,
        result_parsing_func=result_parsing_func,
        generation_configs=generation_configs,
        check_parsed_response_not_none=check_parsed_response_not_none,
        system_prompt=system_prompt,
        timeout=timeout,
    )


def call_kimi_with_images(
    prompt: str,
    images: List[str],
    model_name: str = "kimi-k3.1-pro",
    result_parsing_func: Callable = parse_kimi_json_results,
    generation_configs: Optional[Dict[str, Any]] = None,
    check_parsed_response_not_none: bool = True,
    max_retries: int = 3,
    base_interval_sec: int = 5,
    system_prompt: Optional[str] = None,
    timeout: int = 1200,
) -> Dict[str, Any]:
    content: List[Dict[str, Any]] = [{"type": "text", "text": prompt}]
    for image_path in images:
        content.append(get_kimi_image_part_from_path(image_path))

    return call_kimi_with_content(
        content=content,
        model_name=model_name,
        max_retries=max_retries,
        base_interval_sec=base_interval_sec,
        result_parsing_func=result_parsing_func,
        generation_configs=generation_configs,
        check_parsed_response_not_none=check_parsed_response_not_none,
        system_prompt=system_prompt,
        timeout=timeout,
    )


def _cutoff_to_time_window(cutoff_date: Optional[str]) -> Optional[Dict[str, str]]:
    if not cutoff_date:
        return None
    parts = cutoff_date.strip().split("-")
    if len(parts) == 2 and len(parts[0]) == 4:
        return {"end": f"{parts[0]}-{parts[1].zfill(2)}-01"}
    if len(parts) == 3 and len(parts[0]) == 4:
        return {"end": f"{parts[0]}-{parts[1].zfill(2)}-{parts[2].zfill(2)}"}
    return None


def kimi_search_pro(
    text_query: str,
    limit: int = 8,
    sites: Optional[List[str]] = None,
    cutoff_date: Optional[str] = None,
    timeout: int = 30,
) -> List[Dict[str, Any]]:
    """Calls Moonshot Kimi Search Pro endpoint (POST /v1/tools/search_pro)."""
    api_key, base_url = get_moonshot_config()
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload: Dict[str, Any] = {
        "text_query": text_query,
        "limit": max(1, min(int(limit), 20)),
    }
    if sites:
        payload["sites"] = sites
    tw = _cutoff_to_time_window(cutoff_date)
    if tw:
        payload["time_window"] = tw

    resp = requests.post(
        f"{base_url}/tools/search_pro",
        headers=headers,
        json=payload,
        timeout=timeout,
    )
    if resp.status_code != 200:
        raise RuntimeError(
            f"Kimi Search Pro HTTP {resp.status_code}: {resp.text[:500]}"
        )
    data = resp.json()
    return data.get("search_results", []) or []


def _format_search_pro_results(
    results: List[Dict[str, Any]],
    max_chunks_per_result: int = 2,
    max_chunk_chars: int = 500,
) -> str:
    if not results:
        return "No search results found."

    lines = []
    for idx, item in enumerate(results, 1):
        title = item.get("title") or "(no title)"
        url = item.get("url") or ""
        site = item.get("site_name") or ""
        date = item.get("date") or ""
        authority = item.get("authority") or ""
        snippet = item.get("snippet") or ""
        chunks = item.get("chunks") or []

        header = f"[{idx}] Title: {title} | Site: {site} | Date: {date} | Authority: {authority} | URL: {url}"
        lines.append(header)
        if snippet:
            lines.append(f"Snippet: {snippet[:max_chunk_chars]}")
        for c_idx, chunk in enumerate(chunks[:max_chunks_per_result], 1):
            text = (chunk.get("text") or "").strip()
            if text:
                lines.append(f"Chunk {c_idx}: {text[:max_chunk_chars]}")
        lines.append("")
    return "\n".join(lines).strip()


def call_kimi_with_search_pro(
    prompt: str,
    model_name: str = "kimi-k3.1-pro",
    system_prompt: Optional[str] = None,
    cutoff_date: Optional[str] = None,
    max_search_turns: int = 5,
    search_limit: int = 8,
    result_parsing_func: Callable = parse_kimi_json_results,
    check_parsed_response_not_none: bool = True,
    max_retries: int = 2,
    base_interval_sec: int = 5,
    timeout: int = 1200,
) -> Dict[str, Any]:
    """
    Runs a multi-turn tool-calling loop using Kimi and the Kimi Search Pro REST tool.
    Preserves `reasoning_content` and `tool_calls` across turns as required by Kimi K3.1 Pro.
    """
    api_key, base_url = get_moonshot_config()
    tools = [
        {
            "type": "function",
            "function": {
                "name": "kimi_search_pro",
                "description": (
                    "Search the web via Kimi Search Pro for academic papers, titles, "
                    "publication years, venues, and relevant passages."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "text_query": {
                            "type": "string",
                            "description": "Search query string.",
                        },
                        "limit": {
                            "type": "integer",
                            "description": "Maximum number of search results to return (1-20).",
                        },
                    },
                    "required": ["text_query"],
                },
            },
        }
    ]

    raw_response = None
    parsed_response = None

    cache_path, cache_can_read, cache_can_write = allocate_cache_slot(
        "kimi_search_pro",
        {
            "model_name": model_name,
            "system_prompt": system_prompt,
            "prompt": prompt,
            "cutoff_date": cutoff_date,
            "max_search_turns": max_search_turns,
            "search_limit": search_limit,
        },
    )
    if cache_can_read and cache_path:
        cached = read_llm_cache(cache_path)
        if cached and cached.get("raw_response") is not None:
            try:
                cached_parsed = result_parsing_func(cached["raw_response"])
            except Exception:
                cached_parsed = None
            if (not check_parsed_response_not_none) or (cached_parsed is not None):
                print(
                    f"⏭️ [LLM Cache Hit] kimi_search_pro ({model_name}) <- {os.path.basename(cache_path)}"
                )
                return {
                    "raw_response": cached["raw_response"],
                    "parsed_response": cached_parsed,
                }

    for attempt in range(max_retries):
        try:
            search_queries: List[str] = []
            messages: List[Dict[str, Any]] = []
            if system_prompt:
                messages.append({"role": "system", "content": system_prompt})
            messages.append({"role": "user", "content": prompt})

            final_message_content = None

            for _turn in range(max_search_turns):
                payload: Dict[str, Any] = {
                    "model": model_name,
                    "messages": messages,
                    "tools": tools,
                }
                data = _post_chat_completions(
                    payload, api_key=api_key, base_url=base_url, timeout=timeout
                )
                choices = data.get("choices") or []
                if not choices:
                    raise ValueError(f"Empty choices returned by Kimi API: {data}")
                choice = choices[0]
                msg = choice.get("message") or {}
                tool_calls = msg.get("tool_calls") or []

                assistant_msg: Dict[str, Any] = {
                    "role": "assistant",
                    "content": msg.get("content") or "",
                }
                if msg.get("reasoning_content") is not None:
                    assistant_msg["reasoning_content"] = msg["reasoning_content"]
                if tool_calls:
                    assistant_msg["tool_calls"] = tool_calls
                messages.append(assistant_msg)

                if tool_calls:
                    for tc in tool_calls:
                        fn = tc.get("function") or {}
                        fn_name = fn.get("name")
                        raw_args = fn.get("arguments") or "{}"
                        try:
                            args = (
                                json.loads(raw_args)
                                if isinstance(raw_args, str)
                                else dict(raw_args)
                            )
                        except Exception:
                            args = {"text_query": str(raw_args)}

                        if fn_name == "kimi_search_pro":
                            query = args.get("text_query") or args.get("query") or ""
                            limit = args.get("limit") or search_limit
                            if query:
                                search_queries.append(query)
                            try:
                                search_results = kimi_search_pro(
                                    text_query=query,
                                    limit=int(limit),
                                    cutoff_date=cutoff_date,
                                )
                                tool_output = _format_search_pro_results(search_results)
                            except Exception as search_err:
                                tool_output = f"Search error: {search_err}"
                        else:
                            tool_output = f"Unknown tool: {fn_name}"

                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc.get("id", ""),
                                "name": fn_name or "kimi_search_pro",
                                "content": tool_output,
                            }
                        )
                    continue

                final_message_content = msg.get("content")
                break

            if final_message_content is None:
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "Based on all the search results already retrieved above, "
                            "output the final JSON answer strictly following the requested schema."
                        ),
                    }
                )
                payload = {
                    "model": model_name,
                    "messages": messages,
                }
                data = _post_chat_completions(
                    payload, api_key=api_key, base_url=base_url, timeout=timeout
                )
                choices = data.get("choices") or []
                if choices:
                    final_message_content = (choices[0].get("message") or {}).get("content")

            if not final_message_content:
                raise ValueError("Empty content returned by Kimi Search Pro loop")

            raw_response = final_message_content
            parsed_response = result_parsing_func(raw_response)

            if check_parsed_response_not_none:
                assert (
                    parsed_response is not None
                ), f"Parsed response is None, Here is the raw response:\n{raw_response}"

            if cache_can_write and cache_path:
                write_llm_cache(
                    cache_path,
                    {
                        "call_type": "kimi_search_pro",
                        "model_name": model_name,
                        "prompt_preview": extract_prompt_preview(prompt),
                        "search_queries": search_queries,
                        "raw_response": raw_response,
                    },
                )

            return {
                "raw_response": raw_response,
                "parsed_response": parsed_response,
            }

        except Exception as e:
            error_msg = str(e)
            print(
                f"Warning: Kimi Search Pro call (model={model_name}) failed on attempt {attempt + 1} of {max_retries}. Error: {error_msg}"
            )
            if _is_non_retryable_error(error_msg):
                raise e
            if attempt + 1 == max_retries:
                raise e
            delay = _compute_retry_delay(error_msg, attempt, base_interval_sec)
            if delay > 0:
                time.sleep(delay)

    return {"raw_response": raw_response, "parsed_response": parsed_response}
