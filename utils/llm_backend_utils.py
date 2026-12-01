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

from typing import Any, Callable, Dict, List, Optional, Union

from utils.ark_image_utils import generate_image_with_ark
from utils.kimi_utils import (
    call_kimi_with_content,
    call_kimi_with_images,
    call_kimi_with_search_pro,
    call_kimi_with_text_prompt,
    get_kimi_image_part_from_path,
    parse_kimi_json_latex_response,
    parse_kimi_json_results,
    parse_kimi_latex_results,
)

parse_latex_results = parse_kimi_latex_results
parse_json_latex_response = parse_kimi_json_latex_response


def identity_parse(response: str):
    return response


def is_openai_model(model_name: str) -> bool:
    m = (model_name or "").lower()
    return "gpt" in m or m.startswith(("o1", "o3")) or "o1-" in m or "o3-" in m


def is_kimi_model(model_name: str) -> bool:
    return not is_openai_model(model_name)


def get_llm_parser(model_name: str, return_json: bool = True) -> Callable:
    if not return_json:
        return identity_parse

    if is_openai_model(model_name):
        from utils.openai_utils import parse_openai_json_results

        return parse_openai_json_results
    return parse_kimi_json_results


def _extract_openai_args(generation_configs: Optional[Dict[str, Any]]):
    system_prompt = None
    configs_for_openai = dict(generation_configs) if generation_configs else {}
    if "system_instruction" in configs_for_openai:
        system_prompt = configs_for_openai.pop("system_instruction")
    if "temperature" in configs_for_openai:
        configs_for_openai.pop("temperature")
    return system_prompt, configs_for_openai


def call_llm_with_text_prompt(
    prompt: str,
    model_name: str = "kimi-k3.1-pro",
    generation_configs: Optional[Dict[str, Any]] = None,
    check_parsed_response_not_none: bool = True,
    return_json: bool = True,
    result_parsing_func: Optional[Callable] = None,
) -> Dict[str, Any]:
    """
    Unified function to call Kimi or OpenAI models based on the model_name.
    """
    parser = (
        result_parsing_func
        if result_parsing_func is not None
        else get_llm_parser(model_name, return_json)
    )

    if generation_configs is None:
        generation_configs = {}

    if is_openai_model(model_name):
        from utils.openai_utils import call_openai_models_with_text_prompt

        system_prompt, configs_for_openai = _extract_openai_args(generation_configs)
        return call_openai_models_with_text_prompt(
            prompt=prompt,
            model_name=model_name,
            generation_configs=configs_for_openai,
            result_parsing_func=parser,
            check_parsed_response_not_none=check_parsed_response_not_none,
            system_prompt=system_prompt,
        )

    return call_kimi_with_text_prompt(
        prompt=prompt,
        model_name=model_name,
        generation_configs=generation_configs,
        result_parsing_func=parser,
        check_parsed_response_not_none=check_parsed_response_not_none,
    )


def call_llm_with_content(
    content: Union[str, List[Dict[str, Any]]],
    model_name: str = "kimi-k3.1-pro",
    generation_configs: Optional[Dict[str, Any]] = None,
    check_parsed_response_not_none: bool = True,
    return_json: bool = True,
    result_parsing_func: Optional[Callable] = None,
    system_prompt: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Unified function to call Kimi or OpenAI models with OpenAI-style multimodal content parts.
    """
    parser = (
        result_parsing_func
        if result_parsing_func is not None
        else get_llm_parser(model_name, return_json)
    )

    if generation_configs is None:
        generation_configs = {}

    if is_openai_model(model_name):
        from utils.openai_utils import call_openai_models_with_content

        extracted_sys, configs_for_openai = _extract_openai_args(generation_configs)
        final_sys = system_prompt if system_prompt is not None else extracted_sys
        content_list = (
            [{"type": "text", "text": content}]
            if isinstance(content, str)
            else content
        )
        return call_openai_models_with_content(
            content=content_list,
            model_name=model_name,
            generation_configs=configs_for_openai,
            result_parsing_func=parser,
            check_parsed_response_not_none=check_parsed_response_not_none,
            system_prompt=final_sys,
        )

    return call_kimi_with_content(
        content=content,
        model_name=model_name,
        generation_configs=generation_configs,
        result_parsing_func=parser,
        check_parsed_response_not_none=check_parsed_response_not_none,
        system_prompt=system_prompt,
    )


def call_llm_with_images(
    prompt: str,
    images: list[str],
    model_name: str = "kimi-k3.1-pro",
    generation_configs: Optional[Dict[str, Any]] = None,
    check_parsed_response_not_none: bool = True,
    return_json: bool = True,
    result_parsing_func: Optional[Callable] = None,
) -> Dict[str, Any]:
    """
    Unified function to call Kimi or OpenAI models with images based on the model_name.
    """
    parser = (
        result_parsing_func
        if result_parsing_func is not None
        else get_llm_parser(model_name, return_json)
    )

    if generation_configs is None:
        generation_configs = {}

    if is_openai_model(model_name):
        from utils.openai_utils import (
            call_openai_models_with_content,
            get_openai_image_part_from_path,
        )

        system_prompt, configs_for_openai = _extract_openai_args(generation_configs)
        content = [{"type": "text", "text": prompt}]
        for image_path in images:
            content.extend(get_openai_image_part_from_path(image_path))

        return call_openai_models_with_content(
            content=content,
            model_name=model_name,
            generation_configs=configs_for_openai,
            result_parsing_func=parser,
            check_parsed_response_not_none=check_parsed_response_not_none,
            system_prompt=system_prompt,
        )

    return call_kimi_with_images(
        prompt=prompt,
        images=images,
        model_name=model_name,
        generation_configs=generation_configs,
        result_parsing_func=parser,
        check_parsed_response_not_none=check_parsed_response_not_none,
    )


def call_llm_with_pdf(
    pdf_path: str,
    prompt: str,
    model_name: str = "kimi-k3.1-pro",
    system_instruction: Optional[str] = None,
    temperature: float = 0.7,
    check_parsed_response_not_none: bool = True,
    return_json: bool = True,
    result_parsing_func: Optional[Callable] = None,
) -> Dict[str, Any]:
    """
    Unified function to evaluate a PDF by extracting text and calling Kimi or OpenAI.
    """
    parser = (
        result_parsing_func
        if result_parsing_func is not None
        else get_llm_parser(model_name, return_json)
    )

    from utils.pdf_utils import load_paper

    paper_text = load_paper(pdf_path, min_size=100)
    full_prompt = f"Paper Content:\n{paper_text}\n\nTask:\n{prompt}"

    if is_openai_model(model_name):
        from utils.openai_utils import call_openai_models_with_text_prompt

        return call_openai_models_with_text_prompt(
            prompt=full_prompt,
            model_name=model_name,
            generation_configs={},
            result_parsing_func=parser,
            check_parsed_response_not_none=check_parsed_response_not_none,
            system_prompt=system_instruction,
        )

    return call_kimi_with_text_prompt(
        prompt=full_prompt,
        model_name=model_name,
        generation_configs={},
        result_parsing_func=parser,
        check_parsed_response_not_none=check_parsed_response_not_none,
        system_prompt=system_instruction,
    )


def call_llm_with_search(
    prompt: str,
    model_name: str = "kimi-k3.1-pro",
    cutoff_date: Optional[str] = None,
    system_prompt: Optional[str] = None,
    generation_configs: Optional[Dict[str, Any]] = None,
    check_parsed_response_not_none: bool = True,
    return_json: bool = True,
    result_parsing_func: Optional[Callable] = None,
    max_search_turns: int = 5,
) -> Dict[str, Any]:
    """
    Unified function for web-search-augmented LLM calls using Kimi Search Pro.
    """
    parser = (
        result_parsing_func
        if result_parsing_func is not None
        else get_llm_parser(model_name, return_json)
    )

    return call_kimi_with_search_pro(
        prompt=prompt,
        model_name=model_name if is_kimi_model(model_name) else "kimi-k3.1-pro",
        system_prompt=system_prompt,
        cutoff_date=cutoff_date,
        max_search_turns=max_search_turns,
        result_parsing_func=parser,
        check_parsed_response_not_none=check_parsed_response_not_none,
    )


def generate_image(
    model_name: str = "doubao-seedream-5-5-261028",
    prompt: str = "",
    aspect_ratio: str = "16:9",
    generation_configs: Optional[Dict[str, Any]] = None,
    max_retries: int = 5,
    base_interval_sec: int = 5,
    save_path: Optional[str] = None,
) -> Optional[str]:
    """
    Unified image generation router using Doubao-Seedream on Volcengine Ark.
    """
    return generate_image_with_ark(
        model_name=model_name,
        prompt=prompt,
        aspect_ratio=aspect_ratio,
        generation_configs=generation_configs,
        max_retries=max_retries,
        base_interval_sec=base_interval_sec,
        save_path=save_path,
    )
