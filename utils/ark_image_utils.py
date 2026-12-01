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
import os
import time
from typing import Any, Dict, Optional, Tuple

import dotenv
import requests

from utils.llm_cache import (
    allocate_cache_slot,
    extract_prompt_preview,
    read_llm_cache,
    write_llm_cache,
)

dot_file = os.path.join(os.path.dirname(__file__), "../.env")
dotenv.load_dotenv(dot_file)

DEFAULT_ARK_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"

ASPECT_RATIO_TO_SIZE = {
    "1:1": "2048x2048",
    "16:9": "2560x1440",
    "9:16": "1440x2560",
    "4:3": "2304x1728",
    "3:4": "1728x2304",
    "3:2": "2496x1664",
    "2:3": "1664x2496",
    "21:9": "3024x1296",
}


def get_ark_config() -> Tuple[str, str]:
    """Returns (api_key, base_url) for Volcengine Ark image generation."""
    api_key = os.getenv("ARK_API_KEY")
    if not api_key:
        raise ValueError("ARK_API_KEY must be set to use Doubao-Seedream image models.")
    base_url = os.getenv("ARK_BASE_URL", DEFAULT_ARK_BASE_URL).rstrip("/")
    return api_key, base_url


def _save_base64_image(img_base64: str, save_path: str, prompt: str) -> None:
    try:
        parent = os.path.dirname(save_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(save_path, "wb") as fh:
            fh.write(base64.b64decode(img_base64))
        print(f"Image for prompt '{prompt[:60]}...' saved to {save_path}")
    except Exception as e:
        print(f"Warning: Failed to save image to {save_path}: {e}")


def generate_image_with_ark(
    model_name: str = "doubao-seedream-5-5-261028",
    prompt: str = "",
    aspect_ratio: str = "16:9",
    generation_configs: Optional[Dict[str, Any]] = None,
    max_retries: int = 5,
    base_interval_sec: int = 5,
    save_path: Optional[str] = None,
    timeout: int = 180,
) -> Optional[str]:
    """Calls Volcengine Ark /images/generations (Doubao-Seedream) and returns base64 image string."""
    api_key, base_url = get_ark_config()
    configs = dict(generation_configs) if generation_configs else {}
    system_instruction = configs.pop("system_instruction", None)

    full_prompt = prompt
    if system_instruction:
        full_prompt = f"{system_instruction}\n\n{prompt}"

    mapped_size = ASPECT_RATIO_TO_SIZE.get(aspect_ratio, "2K")
    cache_path, cache_can_read, cache_can_write = allocate_cache_slot(
        "ark_image",
        {
            "model_name": model_name,
            "prompt": full_prompt,
            "aspect_ratio": aspect_ratio,
            "size": mapped_size,
        },
    )
    if cache_can_read and cache_path:
        cached = read_llm_cache(cache_path)
        if cached and cached.get("base64_img"):
            print(
                f"⏭️ [LLM Cache Hit] ark_image ({model_name}) <- {os.path.basename(cache_path)}"
            )
            if save_path:
                _save_base64_image(cached["base64_img"], save_path, prompt)
            return cached["base64_img"]

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    for attempt in range(max_retries):
        try:
            payload: Dict[str, Any] = {
                "model": model_name,
                "prompt": full_prompt,
                "size": mapped_size,
                "response_format": "b64_json",
                "output_format": "png",
                "watermark": False,
            }
            resp = requests.post(
                f"{base_url}/images/generations",
                headers=headers,
                json=payload,
                timeout=timeout,
            )

            if resp.status_code == 400 and "size" in resp.text.lower() and mapped_size != "2K":
                payload["size"] = "2K"
                payload["prompt"] = f"{full_prompt}\nAspect ratio: {aspect_ratio}."
                resp = requests.post(
                    f"{base_url}/images/generations",
                    headers=headers,
                    json=payload,
                    timeout=timeout,
                )

            if resp.status_code != 200:
                raise RuntimeError(
                    f"Ark image generation HTTP {resp.status_code}: {resp.text[:500]}"
                )

            data = resp.json().get("data") or []
            if not data:
                raise ValueError(f"Empty data returned by Ark image API: {resp.json()}")

            first_item = data[0]
            img_base64 = first_item.get("b64_json")
            if not img_base64 and first_item.get("url"):
                img_resp = requests.get(first_item["url"], timeout=60)
                img_resp.raise_for_status()
                img_base64 = base64.b64encode(img_resp.content).decode("utf-8")

            if img_base64:
                if cache_can_write and cache_path:
                    write_llm_cache(
                        cache_path,
                        {
                            "call_type": "ark_image",
                            "model_name": model_name,
                            "aspect_ratio": aspect_ratio,
                            "prompt_preview": extract_prompt_preview(full_prompt),
                            "base64_img": img_base64,
                        },
                    )
                if save_path:
                    _save_base64_image(img_base64, save_path, prompt)
                return img_base64

            raise ValueError(f"No b64_json or url found in Ark response: {first_item}")

        except Exception as e:
            err_str = str(e)
            print(f"Warning: Ark image generation failed: {err_str}")
            lowered = err_str.lower()
            if (
                "modelnotopen" in lowered
                or "setlimitexceeded" in lowered
                or "http 401" in lowered
                or "http 403" in lowered
                or "http 404" in lowered
            ):
                print("Detected non-retryable Ark API error. Not retrying.")
                break
            if attempt + 1 == max_retries:
                print(
                    f"Error: All {max_retries} retry attempts failed for Ark image generation."
                )
                break

            delay = base_interval_sec * (2 ** (attempt - 1)) if attempt > 0 else 0
            print(f"Retrying in {delay} seconds...")
            if delay > 0:
                time.sleep(delay)

    return None
