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
import traceback
import json
import shutil

from utils.pdf_utils import compile_latex, load_paper, pdf_to_grid_images
from utils.llm_backend_utils import (
    call_llm_with_images,
    call_llm_with_text_prompt,
    parse_json_latex_response,
)

from autoraters.agent_review import perform_review_agentreview

from methods.prompts.content_refinement_agent import (
    content_refinement_agent_system_prompt,
)


class ContentRefinementAgent:
    def __init__(
        self,
        experimental_log_path: str,
        citation_map_path: str,
        guidelines_path: str,
        model_name: str = "kimi-k3.1-pro",
        max_reflections: int = 3,
        work_dir: str = "./paper_workspace",
    ):
        """
        Agent responsible for refining a paper by dynamically generating reviews
        and addressing feedback in a loop.
        """
        self.model_name = model_name
        self.max_reflections = max_reflections
        self.system_prompt = content_refinement_agent_system_prompt
        self.work_dir = work_dir

        os.makedirs(self.work_dir, exist_ok=True)
        os.makedirs(
            os.path.join(self.work_dir, "pdf_screenshots", "content_refinement"),
            exist_ok=True,
        )
        os.makedirs(
            os.path.join(self.work_dir, "pdf_screenshots", "format_refinement"),
            exist_ok=True,
        )
        os.makedirs(os.path.join(self.work_dir, "peer_reviews"), exist_ok=True)
        print(f" >> Work directory: {self.work_dir}")

        self.experimental_log_path = experimental_log_path
        self.guidelines_path = guidelines_path
        self.citation_map_path = citation_map_path

        self.worklogs = {}
        self.format_worklogs = {}
        self.current_tex = ""
        self.initial_score = 0
        self.current_score = 0

    def _read_file(self, path: str) -> str:
        try:
            with open(path, "r", encoding="utf-8") as f:
                return f.read()
        except FileNotFoundError:
            print(f" >> Warning: File not found at {path}")
            return ""

    def _get_peer_review(self, pdf_path: str, iteration_label: str) -> dict:
        """Helper to call the external reviewer."""
        print(f" >> [AgentReview] Generating feedback for {iteration_label} paper...")
        try:
            paper_text = load_paper(pdf_path=pdf_path)

            review = perform_review_agentreview(
                text=paper_text,
                model_name=self.model_name,
            )

            score = review.get("Overall", 0)
            print(f" >> [Reviewer] Score for {iteration_label}: {score}/10")

            version_name = "v0" if iteration_label == "initial" else iteration_label
            review_path = os.path.join(
                self.work_dir, "peer_reviews", f"review_{version_name}.json"
            )
            with open(review_path, "w", encoding="utf-8") as f:
                json.dump(review, f, indent=4)

            return review, float(score)
        except Exception as e:
            print(f" >> [Reviewer] Error generating review: {e}")
            traceback.print_exc()
            return {"Error": str(e), "Overall": 0}, 0.0

    def _get_formatting_review(self, pdf_path: str, iteration_label: str) -> dict:
        """Helper to call VLM for formatting feedback."""
        print(
            f" >> [VLM] Generating formatting feedback for {iteration_label} paper..."
        )
        try:
            v_num = iteration_label.split("_")[-1]
            screenshots_dir = os.path.join(
                self.work_dir, "pdf_screenshots", "format_refinement", f"v{v_num}"
            )
            image_paths = pdf_to_grid_images(pdf_path, screenshots_dir)

            guidelines = self._read_file(self.guidelines_path)

            prompt = (
                """
Analyze the provided page images of a research paper for formatting issues.
You must strictly follow the provided formatting guidelines and examples. Do not create rules based on your own assumptions or general knowledge if they are not explicitly supported by the guidelines or contradicted by the examples.

You must output the status for EVERY SINGLE figure and table found in the paper, and then list any other text content or layout issues.
Pay attention to column margins and page edges. Only report issues if a figure or table clearly overflows into the gutter or margin. Do not flag figures or tables that are simply filling the column width fully.

Formatting Guidelines:
"""
                + guidelines
                + """

Respond in JSON format with the following structure:
```json
{
  "figure_and_tables": {
    "Figure 1": {
      "detected_issue": "The figure is too wide and spills into the right margin.",
      "suggested_fix": "Use `[width=\\\\linewidth]` in `\\\\includegraphics` to scale the figure to the column width."
    },
    "Table 1": {
      "detected_issue": "None",
      "suggested_fix": "None"
    },
    # ...
  },
  "other_issues": [
    {
      "page": "Integer (page number starting from 1)",
      "element": "String ('Section x, Paragraph y' or other specific location details)",
      "detected_issue": "String describing the layout or text content issue",
      "suggested_fix": "String suggesting the fix"
    },
    # ...
  ]
}
```
"""
            )
            response_dict = call_llm_with_images(
                prompt=prompt,
                images=image_paths,
                model_name=self.model_name,
            )

            formatting_review = response_dict["parsed_response"]

            return formatting_review
        except Exception as e:
            print(f" >> [VLM] Error generating formatting review: {e}")
            traceback.print_exc()
            return {"Error": str(e)}

    def _extract_scores(self, review: dict) -> dict:
        """Extracts numerical scores from the review dictionary for comparison."""
        axes = [
            "Originality",
            "Quality",
            "Clarity",
            "Significance",
            "Soundness",
            "Presentation",
            "Contribution",
            "Overall",
            "Confidence",
        ]
        scores = {}
        for axis in axes:
            val = review.get(axis, 0)
            try:
                scores[axis] = float(val)
            except ValueError:
                scores[axis] = 0.0
        return scores

    def run(self, texfile_path: str, resume: bool = False) -> str:
        """
        Main execution loop:
        1. Compile Initial Draft -> Review.
        2. Refine -> Compile -> Review.
        3. Repeat until score increases or max_reflections reached.
        """
        final_pdf_output_path = os.path.join(self.work_dir, "final_refined_paper.pdf")
        format_worklog_save_path = os.path.join(
            self.work_dir, "format_refinement_worklog.json"
        )
        if (
            resume
            and os.path.exists(final_pdf_output_path)
            and os.path.exists(format_worklog_save_path)
        ):
            print(
                f"⏭️ [Resume] Found final_refined_paper.pdf, skipping ContentRefinementAgent."
            )
            return final_pdf_output_path

        self.current_tex = self._read_file(texfile_path)
        worklog_save_path = os.path.join(
            self.work_dir, "content_refinement_worklog.json"
        )

        context_files = {
            "guidelines": self._read_file(self.guidelines_path),
            "experimental_log": self._read_file(self.experimental_log_path),
            "citations": self._read_file(self.citation_map_path),
        }

        # --- STEP 0: Initial Compilation & Baseline Review ---
        initial_pdf_path = os.path.join(self.work_dir, "initial_draft.pdf")
        review_v0_path = os.path.join(self.work_dir, "peer_reviews", "review_v0.json")
        v0_screenshots_dir = os.path.join(
            self.work_dir, "pdf_screenshots", "content_refinement", "v0"
        )

        if resume and os.path.exists(initial_pdf_path) and os.path.exists(review_v0_path):
            with open(review_v0_path, "r", encoding="utf-8") as f:
                current_peer_review = json.load(f)
            self.current_score = float(current_peer_review.get("Overall", 0))
            self.initial_score = self.current_score
            existing_v0_grids = (
                sorted(
                    os.path.join(v0_screenshots_dir, fn)
                    for fn in os.listdir(v0_screenshots_dir)
                    if fn.endswith((".png", ".jpg"))
                )
                if os.path.exists(v0_screenshots_dir)
                else []
            )
            latest_grid_images = (
                existing_v0_grids
                if existing_v0_grids
                else pdf_to_grid_images(initial_pdf_path, v0_screenshots_dir)
            )
            print(
                f"⏭️ [Resume] Loaded baseline V0 PDF and review (Score: {self.current_score})"
            )
        else:
            print("\n=== Initial Baseline Review ===")
            with open(
                os.path.join(self.work_dir, "initial_draft.tex"), "w", encoding="utf-8"
            ) as f:
                f.write(self.current_tex)

            compile_latex(self.work_dir, initial_pdf_path, "initial_draft")
            print(f" >> Initial PDF saved to {initial_pdf_path}")

            if not os.path.exists(initial_pdf_path):
                print(" >> Error: Initial PDF failed to compile. Cannot review.")
                return f" >> Error: Initial PDF '{initial_pdf_path}' failed to compile. Cannot review."

            print(f" >> Generating snapshots for V0...")
            latest_grid_images = pdf_to_grid_images(initial_pdf_path, v0_screenshots_dir)

            current_peer_review, self.current_score = self._get_peer_review(
                initial_pdf_path, "initial"
            )
            self.initial_score = self.current_score

        final_valid_pdf_path = initial_pdf_path

        # --- Content Refinement Loop ---
        start_iter = 0
        content_loop_stopped = False
        if resume and os.path.exists(worklog_save_path):
            try:
                with open(worklog_save_path, "r", encoding="utf-8") as f:
                    loaded_worklogs = json.load(f)
                if isinstance(loaded_worklogs, dict) and loaded_worklogs:
                    self.worklogs = loaded_worklogs
                    sorted_entries = sorted(
                        self.worklogs.values(),
                        key=lambda e: int(e.get("round", 0)),
                    )
                    for entry in sorted_entries:
                        r_num = int(entry.get("round", 0))
                        start_iter = max(start_iter, r_num)
                        outcome = entry.get("outcome", "")
                        if outcome in (
                            "ACCEPTED_SCORE_INCREASE",
                            "ACCEPTED_NEUTRAL_IMPROVEMENT",
                        ):
                            cand_tex = os.path.join(
                                self.work_dir, f"refined_paper_v{r_num}.tex"
                            )
                            cand_pdf = os.path.join(
                                self.work_dir, f"refined_paper_v{r_num}.pdf"
                            )
                            cand_rev = os.path.join(
                                self.work_dir, "peer_reviews", f"review_v{r_num}.json"
                            )
                            cand_shots_dir = os.path.join(
                                self.work_dir,
                                "pdf_screenshots",
                                "content_refinement",
                                f"v{r_num}",
                            )
                            if (
                                os.path.exists(cand_tex)
                                and os.path.exists(cand_pdf)
                                and os.path.exists(cand_rev)
                            ):
                                self.current_tex = self._read_file(cand_tex)
                                final_valid_pdf_path = cand_pdf
                                with open(cand_rev, "r", encoding="utf-8") as rf:
                                    current_peer_review = json.load(rf)
                                self.current_score = float(
                                    current_peer_review.get("Overall", 0)
                                )
                                if os.path.exists(cand_shots_dir):
                                    shots = sorted(
                                        os.path.join(cand_shots_dir, fn)
                                        for fn in os.listdir(cand_shots_dir)
                                        if fn.endswith((".png", ".jpg"))
                                    )
                                    if shots:
                                        latest_grid_images = shots
                        elif outcome in (
                            "REJECTED_SCORE_DECREASE",
                            "REJECTED_DEGRADATION",
                        ):
                            content_loop_stopped = True
                    print(
                        f"⏭️ [Resume] Restored {start_iter} completed refinement round(s) (current score: {self.current_score})."
                    )
            except Exception as e:
                print(f" >> Warning: Failed to load content refinement worklog: {e}")

        last_compile_error = ""
        consecutive_compile_failures = 0
        for i in ([] if content_loop_stopped else range(start_iter, self.max_reflections)):
            print(f"\n=== Refinement Iteration {i+1}/{self.max_reflections} ===")

            cur_filename = f"refined_paper_v{i+1}"
            cur_pdf_path = os.path.join(self.work_dir, f"{cur_filename}.pdf")

            previous_log_str = (
                json.dumps(self.worklogs, indent=4) if self.worklogs else "None"
            )

            compile_error_block = (
                f"\n--- PREVIOUS LATEX COMPILATION ERROR (MUST FIX) ---\n{last_compile_error}\n"
                if last_compile_error
                else ""
            )

            user_prompt_text = f"""
REFLECTION ITERATION {i+1}.

--- PREVIOUS ITERATION LOG ---
{previous_log_str}
{compile_error_block}
--- CURRENT REVIEWER FEEDBACK (Score: {self.current_score}) ---
{json.dumps(current_peer_review, indent=2)}

--- CONFERENCE GUIDELINES ---
{context_files['guidelines']}

--- EXPERIMENTAL LOG (Data Truth) ---
{context_files['experimental_log']}

--- CITATION MAP (Reference Truth) ---
{context_files['citations']}

--- CURRENT LATEX SOURCE ---
{self.current_tex}

INSTRUCTION: 
1. Your goal is to IMPROVE the reviewer score (Current: {self.current_score}).
2. Address the 'Weaknesses' and 'Questions' in the Reviewer Feedback above.
3. Output the JSON Worklog first, then the Full Revised LaTeX.
"""

            print(" >> calling Refinement Agent...")
            try:
                response_dict = call_llm_with_images(
                    prompt=user_prompt_text,
                    images=latest_grid_images,
                    generation_configs={"system_instruction": self.system_prompt},
                    model_name=self.model_name,
                    result_parsing_func=parse_json_latex_response,
                    return_json=False,
                )

                parsed = json.loads(response_dict["parsed_response"])

                new_tex = parsed["latex"]
                if not new_tex:
                    print(" >> Error: No LaTeX generated.")
                    break

                with open(
                    os.path.join(self.work_dir, f"{cur_filename}.tex"),
                    "w",
                    encoding="utf-8",
                ) as f:
                    f.write(new_tex)

                print(" >> Compiling new draft...")
                compiled_ok, compile_err = compile_latex(
                    self.work_dir, cur_pdf_path, cur_filename
                )

                if not compiled_ok or not os.path.exists(cur_pdf_path):
                    consecutive_compile_failures += 1
                    last_compile_error = compile_err or "pdflatex failed to produce PDF."
                    print(
                        f" >> Compilation Failed ({consecutive_compile_failures}/2). Error summary:\n{last_compile_error[:500]}"
                    )
                    if consecutive_compile_failures >= 2:
                        print(" >> Stopping content refinement early after 2 consecutive LaTeX compilation failures.")
                        break
                    continue

                last_compile_error = ""
                consecutive_compile_failures = 0

                print(f" >> New PDF saved to {cur_pdf_path}")

                screenshots_dir = os.path.join(
                    self.work_dir, "pdf_screenshots", "content_refinement", f"v{i+1}"
                )
                print(f" >> Generating snapshots for v{i+1}...")
                candidate_grid_images = pdf_to_grid_images(cur_pdf_path, screenshots_dir)

                new_review, new_score = self._get_peer_review(cur_pdf_path, f"v{i+1}")

                # --- COMPARISON LOGIC & METRICS EXTRACTION ---
                old_metrics = self._extract_scores(current_peer_review)
                new_metrics = self._extract_scores(new_review)

                excluded_axes = ["Overall", "Confidence"]
                comparison_axes = [
                    k for k in new_metrics.keys() if k not in excluded_axes
                ]

                total_gain = 0.0
                total_drop = 0.0
                deltas = {}

                for k in comparison_axes:
                    delta = new_metrics.get(k, 0) - old_metrics.get(k, 0)
                    deltas[k] = delta
                    if delta > 0:
                        total_gain += delta
                    elif delta < 0:
                        total_drop += abs(delta)

                current_log_entry = {
                    "round": i + 1,
                    "agent_plan": parsed["json"],
                    "scores_before": old_metrics,
                    "scores_after": new_metrics,
                    "deltas": deltas,
                    "total_gain": total_gain,
                    "total_drop": total_drop,
                    "outcome": "UNKNOWN",  # Will be updated below
                }

                print(f" >> Score Analysis v{i+1}:")
                print(
                    f"    Overall: {old_metrics['Overall']} -> {new_metrics['Overall']}"
                )
                print(f"    Sub-axes Gain: +{total_gain} | Drop: -{total_drop}")
                print(f"    Sub-axes Deltas: {deltas}")

                # Case 1: Overall Increased -> SUCCESS -> ACCEPT & CONTINUE
                if new_metrics["Overall"] > old_metrics["Overall"]:
                    print(
                        " >> SUCCESS: Overall Score increased! Progressing to next iteration..."
                    )

                    current_log_entry["outcome"] = "ACCEPTED_SCORE_INCREASE"
                    self.worklogs[f"v{i+1}"] = current_log_entry

                    self.current_tex = new_tex
                    self.current_score = new_score
                    current_peer_review = new_review
                    final_valid_pdf_path = cur_pdf_path
                    latest_grid_images = candidate_grid_images

                    # Save Log and Continue loop
                    with open(worklog_save_path, "w", encoding="utf-8") as f:
                        json.dump(self.worklogs, f, indent=4)

                # Case 2: Overall Decreased -> FAIL -> BREAK & REVERT
                elif new_metrics["Overall"] < old_metrics["Overall"]:
                    print(
                        " >> STOP: Overall Score decreased. Reverting to previous iteration."
                    )

                    current_log_entry["outcome"] = "REJECTED_SCORE_DECREASE"
                    self.worklogs[f"v{i+1}"] = current_log_entry

                    # Save Log and Break
                    with open(worklog_save_path, "w", encoding="utf-8") as f:
                        json.dump(self.worklogs, f, indent=4)
                    break

                # Case 3: Overall Same
                else:
                    if total_drop > total_gain:
                        # Case 3b: Too much internal degradation -> BREAK & REVERT
                        print(
                            " >> STOP: Overall same, but sub-axes degraded (Drop > Gain). Reverting."
                        )

                        current_log_entry["outcome"] = "REJECTED_DEGRADATION"
                        self.worklogs[f"v{i+1}"] = current_log_entry

                        # Save Log and Break
                        with open(worklog_save_path, "w", encoding="utf-8") as f:
                            json.dump(self.worklogs, f, indent=4)
                        break
                    else:
                        # Case 3a: Gain >= Drop -> ACCEPT & CONTINUE
                        print(
                            " >> ACCEPT & CONTINUE: Overall same, internal metrics stable/improved. Progressing to next iteration..."
                        )

                        current_log_entry["outcome"] = "ACCEPTED_NEUTRAL_IMPROVEMENT"
                        self.worklogs[f"v{i+1}"] = current_log_entry

                        self.current_tex = new_tex
                        self.current_score = new_score
                        current_peer_review = new_review
                        final_valid_pdf_path = cur_pdf_path
                        latest_grid_images = candidate_grid_images

                        # Save Log and Continue loop
                        with open(worklog_save_path, "w", encoding="utf-8") as f:
                            json.dump(self.worklogs, f, indent=4)
            except Exception as e:
                print(f" >> Error during refinement loop: {e}")
                traceback.print_exc()
                break

        # End of Loop

        # Save format v0 (baseline for formatting)
        format_v0_tex_path = os.path.join(self.work_dir, "format_candidate_v0.tex")
        with open(format_v0_tex_path, "w", encoding="utf-8") as f:
            f.write(self.current_tex)

        format_v0_screenshots_dir = os.path.join(
            self.work_dir, "pdf_screenshots", "format_refinement", "v0"
        )
        print(f" >> Generating snapshots for format v0...")
        pdf_to_grid_images(final_valid_pdf_path, format_v0_screenshots_dir)

        # --- Formatting Loop ---
        print(" >> Starting dedicated formatting loop...")
        max_formatting_loops = 1
        start_fmt_iter = 0
        if resume and os.path.exists(format_worklog_save_path):
            try:
                with open(format_worklog_save_path, "r", encoding="utf-8") as f:
                    loaded_fmt = json.load(f)
                if isinstance(loaded_fmt, dict) and loaded_fmt:
                    self.format_worklogs = loaded_fmt
                    start_fmt_iter = len(self.format_worklogs)
                    for k, entry in sorted(self.format_worklogs.items()):
                        if entry.get("outcome") == "ACCEPTED_COMPILE_SUCCESS":
                            cand_tex = os.path.join(
                                self.work_dir, f"formatted_candidate_{k}.tex"
                            )
                            cand_pdf = os.path.join(
                                self.work_dir, f"formatted_candidate_{k}.pdf"
                            )
                            if os.path.exists(cand_tex) and os.path.exists(cand_pdf):
                                self.current_tex = self._read_file(cand_tex)
                                final_valid_pdf_path = cand_pdf
                    print(
                        f"⏭️ [Resume] Restored {start_fmt_iter} formatting iteration(s)."
                    )
            except Exception as e:
                print(f" >> Warning: Failed to load format worklog: {e}")

        for fmt_i in range(start_fmt_iter, max_formatting_loops):
            print(f"\n=== Formatting Iteration {fmt_i+1}/{max_formatting_loops} ===")

            formatting_review = self._get_formatting_review(
                final_valid_pdf_path, f"fmt_loop_{fmt_i+1}"
            )

            has_issues = False

            fig_tabs = formatting_review.get("figure_and_tables", {})
            if isinstance(fig_tabs, dict):
                for item, details in fig_tabs.items():
                    if isinstance(details, dict):
                        issue = details.get("detected_issue", "")
                        if issue and issue.lower() != "none":
                            has_issues = True
                            break

            if not has_issues:
                other = formatting_review.get("other_issues", [])
                if isinstance(other, list):
                    for item in other:
                        if isinstance(item, dict):
                            issue = item.get("detected_issue", "")
                            if issue and issue.lower() != "none":
                                has_issues = True
                                break
                        elif isinstance(item, str) and item.lower() != "none":
                            has_issues = True
                            break
                elif isinstance(other, str) and other.lower() != "none":
                    has_issues = True

            if not has_issues:
                print(" >> No critical formatting issues found. Breaking loop.")
                self.format_worklogs[f"v{fmt_i+1}"] = {
                    "outcome": "NO_ISSUES_FOUND",
                    "formatting_feedback": formatting_review,
                }
                with open(format_worklog_save_path, "w", encoding="utf-8") as f:
                    json.dump(self.format_worklogs, f, indent=4)
                break

            print(" >> [VLM] Found formatting issues. Calling LLM to fix...")

            prompt = f"""You are a LaTeX formatting expert. Your task is to fix the formatting issues identified in the feedback below.
You must STRICTLY follow the provided formatting guidelines.
CRITICAL: You are ONLY allowed to make formatting, layout, and spacing adjustments. You MUST NOT change any content, text, claims, data, or citations in the paper unless explicitly allowed by the feedback.

--- CURRENT FORMATTING FEEDBACK ---
{json.dumps(formatting_review, indent=2)}

--- CONFERENCE GUIDELINES ---
{self._read_file(self.guidelines_path)}

--- CURRENT LATEX SOURCE ---
{self.current_tex}

Output the Full Revised LaTeX only, inside a 
```latex 
paper_content
``` 
block.
"""

            try:
                response_dict = call_llm_with_text_prompt(
                    prompt=prompt,
                    model_name=self.model_name,
                    result_parsing_func=lambda x: {"raw_response": x},
                    check_parsed_response_not_none=False,
                    return_json=False,
                )

                raw_response = response_dict["raw_response"]
                if "```latex" in raw_response:
                    new_tex = raw_response.split("```latex")[1].split("```")[0].strip()
                else:
                    new_tex = raw_response.strip()

                candidate_tex_name = f"formatted_candidate_v{fmt_i+1}"
                candidate_tex_path = os.path.join(
                    self.work_dir, f"{candidate_tex_name}.tex"
                )
                candidate_pdf_path = os.path.join(
                    self.work_dir, f"{candidate_tex_name}.pdf"
                )

                with open(candidate_tex_path, "w", encoding="utf-8") as f:
                    f.write(new_tex)

                compile_latex(self.work_dir, candidate_pdf_path, candidate_tex_name)

                if os.path.exists(candidate_pdf_path):
                    print(f" >> Formatting iteration {fmt_i+1} compiled successfully.")
                    self.current_tex = new_tex
                    final_valid_pdf_path = candidate_pdf_path

                    log_entry = {
                        "outcome": "ACCEPTED_COMPILE_SUCCESS",
                        "formatting_feedback": formatting_review,
                    }
                    self.format_worklogs[f"v{fmt_i+1}"] = log_entry
                else:
                    print(
                        f" >> Formatting iteration {fmt_i+1} failed to compile. Skipping."
                    )
                    log_entry = {
                        "outcome": "REJECTED_COMPILE_FAILURE",
                        "formatting_feedback": formatting_review,
                    }
                    self.format_worklogs[f"v{fmt_i+1}"] = log_entry

                format_worklog_save_path = os.path.join(
                    self.work_dir, "format_refinement_worklog.json"
                )
                with open(format_worklog_save_path, "w", encoding="utf-8") as f:
                    json.dump(self.format_worklogs, f, indent=4)

            except Exception as e:
                print(f" >> Error during formatting iteration: {e}")
                traceback.print_exc()

        # Save Final Output
        final_pdf_output_path = os.path.join(self.work_dir, "final_refined_paper.pdf")
        final_tex_path = os.path.join(self.work_dir, "final_refined_paper.tex")

        with open(final_tex_path, "w", encoding="utf-8") as f:
            f.write(self.current_tex)

        if os.path.exists(final_valid_pdf_path):
            shutil.copy(final_valid_pdf_path, final_pdf_output_path)
        else:
            compile_latex(self.work_dir, final_pdf_output_path, "final_refined_paper")

        print(
            f" >> Process Complete. Final Score: {self.current_score}, Final PDF at: {final_pdf_output_path}"
        )
        return final_pdf_output_path
