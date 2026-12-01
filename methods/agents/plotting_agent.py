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

import os
import json
import base64
import threading
import concurrent.futures

from utils.common_utils import load_md_file
from utils.paper_banana_utils import (
    retrieve_few_shot_examples,
    predict_figure_content,
    style_figure_content,
    generate_figure_visuals,
    critique_and_revise_figure,
    generate_figure_caption,
)


def process_single_figure(
    fig_plan,
    raw_materials_dir,
    model_name="kimi-k3.1-pro",
    image_model_name="doubao-seedream-5-5-261028",
    max_critic_rounds=3,
):
    print(f"Processing figure: {fig_plan.get('figure_id', 'Unknown')}")
    title = fig_plan.get("title", "")
    plot_type = fig_plan.get("plot_type", "").lower()
    data_source_str = fig_plan.get("data_source", "").lower()
    objective = fig_plan.get("objective", "")
    aspect_ratio = fig_plan.get("aspect_ratio", "16:9")

    if plot_type not in ["plot", "diagram"]:
        task_name = "plot" if "chart" in plot_type or "plot" in plot_type else "diagram"
    else:
        task_name = plot_type

    # Gather raw material
    raw_content = ""
    for filename in os.listdir(raw_materials_dir):
        if not filename.endswith(".md"):
            continue

        match = False
        filename_lower = filename.lower()
        if "idea" in data_source_str and "idea" in filename_lower:
            match = True
        if "experiment" in data_source_str and "experiment" in filename_lower:
            match = True

        if match or filename_lower in data_source_str:
            filepath = os.path.join(raw_materials_dir, filename)
            raw_content += f"\n--- {filename} ---\n"
            raw_content += load_md_file(filepath)

    if not raw_content:
        for filename in ["experimental_log.md", "idea_sparse.md"]:
            filepath = os.path.join(raw_materials_dir, filename)
            if os.path.exists(filepath):
                raw_content += f"\n--- {filename} ---\n"
                raw_content += load_md_file(filepath)

    # 1. Retrieve few-shot examples
    print(f"[{fig_plan.get('figure_id', 'Unknown')}] Retrieving few-shot examples...")
    visual_intent = f"Title: {title}\nObjective: {objective}"
    examples = retrieve_few_shot_examples(
        task_name=task_name,
        raw_content=raw_content,
        description=visual_intent,
        model_name=model_name,
    )

    # 2. Plan/Predict Content
    print(f"[{fig_plan.get('figure_id', 'Unknown')}] Planning figure content...")
    figure_desc = predict_figure_content(
        task_name=task_name,
        raw_content=raw_content,
        description=visual_intent,
        examples=examples,
        model_name=model_name,
    )

    # 3. Stylist Refinement
    print(f"[{fig_plan.get('figure_id', 'Unknown')}] Styling figure content...")
    styled_figure_desc = style_figure_content(
        task_name=task_name,
        raw_content=raw_content,
        description=visual_intent,
        figure_desc=figure_desc,
        model_name=model_name,
    )

    # 4. Initial Generation
    print(
        f"[{fig_plan.get('figure_id', 'Unknown')}] Generating initial visual with aspect ratio {aspect_ratio}..."
    )
    base64_img = generate_figure_visuals(
        task_name=task_name,
        figure_description=styled_figure_desc,
        model_name=model_name,
        image_model_name=image_model_name,
        aspect_ratio=aspect_ratio,
    )

    current_description = styled_figure_desc
    current_img = base64_img

    # 5. Critic Iteration
    critic_history = []
    if task_name == "diagram" and not current_img:
        print(
            f"[{fig_plan.get('figure_id', 'Unknown')}] Initial diagram image generation failed (None); skipping critic rounds to save tokens."
        )
    else:
        for round_idx in range(max_critic_rounds):
            print(
                f"[{fig_plan.get('figure_id', 'Unknown')}] Running critic round {round_idx + 1}/{max_critic_rounds}..."
            )
            try:
                revised_desc, suggestions = critique_and_revise_figure(
                    task_name=task_name,
                    raw_content=raw_content,
                    description=visual_intent,
                    figure_desc=current_description,
                    base64_image=current_img,
                    round_idx=round_idx,
                    model_name=model_name,
                )

                critic_history.append(
                    {
                        "round": round_idx,
                        "suggestions": suggestions,
                        "revised_description": revised_desc,
                    }
                )

                if suggestions.strip() == "No changes needed.":
                    print(
                        f"[{fig_plan.get('figure_id', 'Unknown')}] Critic round {round_idx + 1}: No changes needed. Finishing refinement."
                    )
                    break

                print(
                    f"[{fig_plan.get('figure_id', 'Unknown')}] Critic round {round_idx + 1}: Changes needed. Re-generating based on suggestions..."
                )
                current_description = revised_desc
                new_img = generate_figure_visuals(
                    task_name=task_name,
                    figure_description=current_description,
                    model_name=model_name,
                    image_model_name=image_model_name,
                    aspect_ratio=aspect_ratio,
                )

                if new_img:
                    current_img = new_img
            except Exception as e:
                print(
                    f"[ERROR in {fig_plan.get('figure_id', 'Unknown')} Critic Round {round_idx + 1}]: {e}"
                )
                break

    if not current_img:
        print(
            f"[{fig_plan.get('figure_id', 'Unknown')}] Skipping caption generation because figure generation failed (None)."
        )
        caption = ""
    else:
        print(f"[{fig_plan.get('figure_id', 'Unknown')}] Generating caption...")
        caption = generate_figure_caption(
            task_name=task_name,
            raw_content=raw_content,
            description=visual_intent,
            figure_desc=current_description,
            base64_image=current_img,
            model_name=model_name,
        )

    clean_description = current_description
    if "Detailed Description:" in clean_description:
        clean_description = clean_description.replace(
            "Detailed Description:", ""
        ).strip()
    if "**Detailed Description:**" in clean_description:
        clean_description = clean_description.replace(
            "**Detailed Description:**", ""
        ).strip()

    print(f"[{fig_plan.get('figure_id', 'Unknown')}] Figure processing complete.")
    return {
        "figure_id": fig_plan.get("figure_id"),
        "title": title,
        "task_name": task_name,
        "description": clean_description,
        "caption": caption,
        "aspect_ratio": aspect_ratio,
        "critic_history": critic_history,
        "base64_img": current_img,
    }


class PlottingAgent:
    def __init__(
        self,
        model_name: str = "kimi-k3.1-pro",
        image_model_name: str = "doubao-seedream-5-5-261028",
        max_critic_rounds: int = 3,
    ):
        self.model_name = model_name
        self.image_model_name = image_model_name
        self.max_critic_rounds = max_critic_rounds

    def run(
        self,
        outline_json_path: str,
        raw_materials_dir: str,
        output_filepath: str = None,
        resume: bool = False,
    ):
        with open(outline_json_path, "r", encoding="utf-8") as f:
            outline_data = json.load(f)

        plotting_plan = outline_data.get("plotting_plan", [])

        output_dir = None
        figures_dir = None
        if output_filepath:
            output_dir = os.path.dirname(output_filepath)
            if output_dir:
                os.makedirs(output_dir, exist_ok=True)
            figures_dir = os.path.join(output_dir, "figures")
            os.makedirs(figures_dir, exist_ok=True)

        results = []
        completed_ids = set()
        if resume and output_filepath and os.path.exists(output_filepath):
            try:
                with open(output_filepath, "r", encoding="utf-8") as f:
                    existing_results = json.load(f)
                if isinstance(existing_results, list):
                    for item in existing_results:
                        fid = item.get("figure_id")
                        img_rel = item.get("image_path")
                        if fid and img_rel and output_dir:
                            img_abs = os.path.join(output_dir, img_rel)
                            if os.path.exists(img_abs) and os.path.getsize(img_abs) > 0:
                                results.append(item)
                                completed_ids.add(fid)
            except Exception as e:
                print(f"[Warn] Failed to load existing plotting results for resume: {e}")

        pending_plans = []
        for plan in plotting_plan:
            fid = plan.get("figure_id")
            if fid and fid in completed_ids:
                print(f"⏭️ [Resume] Skipping already generated figure: {fid}")
            else:
                pending_plans.append(plan)

        save_lock = threading.Lock()

        def _persist_single_result(res: dict):
            with save_lock:
                if output_filepath:
                    if res.get("base64_img") and figures_dir:
                        fig_id_clean = res["figure_id"].replace(" ", "_").lower()
                        img_path = os.path.join(figures_dir, f"{fig_id_clean}.jpg")
                        try:
                            with open(img_path, "wb") as fh:
                                fh.write(base64.b64decode(res["base64_img"]))
                            print(f"Saved {img_path}")
                            res["image_path"] = f"figures/{fig_id_clean}.jpg"
                        except Exception as e:
                            print(f"Failed to save image {fig_id_clean}: {e}")

                    if "base64_img" in res:
                        del res["base64_img"]

                results.append(res)
                if output_filepath:
                    with open(output_filepath, "w", encoding="utf-8") as f:
                        json.dump(results, f, indent=4, ensure_ascii=False)

        if pending_plans:
            with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
                futures = {
                    executor.submit(
                        process_single_figure,
                        plan,
                        raw_materials_dir,
                        self.model_name,
                        self.image_model_name,
                        self.max_critic_rounds,
                    ): plan
                    for plan in pending_plans
                }
                for future in concurrent.futures.as_completed(futures):
                    try:
                        res = future.result()
                        _persist_single_result(res)
                    except Exception as e:
                        plan = futures[future]
                        import traceback

                        print(f"[ERROR] Failed processing {plan.get('figure_id')}: {e}")
                        traceback.print_exc()
        elif output_filepath and not os.path.exists(output_filepath):
            with open(output_filepath, "w", encoding="utf-8") as f:
                json.dump(results, f, indent=4, ensure_ascii=False)

        return results
