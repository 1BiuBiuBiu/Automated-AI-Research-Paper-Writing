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
import difflib
import os
import time
from typing import Dict, List, Optional

import requests
from dotenv import load_dotenv  # type: ignore

try:
    from thefuzz import fuzz  # type: ignore
except ImportError:
    fuzz = None

cur_dir = os.path.dirname(os.path.realpath(__file__))
load_dotenv(os.path.join(cur_dir, "../.env"))

OPENALEX_WORKS_URL = "https://api.openalex.org/works"
OPENALEX_API_KEY = os.environ.get("OPENALEX_API_KEY")
OPENALEX_MAILTO = os.environ.get("OPENALEX_MAILTO")


def _fuzzy_ratio(a: str, b: str) -> int:
    if fuzz is not None:
        return int(fuzz.ratio(a, b))
    return int(round(difflib.SequenceMatcher(None, a, b).ratio() * 100))


def _reconstruct_abstract(abstract_inverted_index: Optional[Dict[str, List[int]]]) -> str:
    if not abstract_inverted_index or not isinstance(abstract_inverted_index, dict):
        return ""
    word_positions = []
    for word, positions in abstract_inverted_index.items():
        if not isinstance(positions, list):
            continue
        for pos in positions:
            word_positions.append((pos, word))
    if not word_positions:
        return ""
    word_positions.sort(key=lambda x: x[0])
    return " ".join(word for _, word in word_positions)


def _is_date_valid(p_date: Optional[str], p_year: Optional[int], cutoff_str: Optional[str]) -> bool:
    if not cutoff_str:
        return True
    try:
        parts = [int(x) for x in cutoff_str.split("-")]
        c_year = parts[0]
        c_month = parts[1] if len(parts) > 1 else 12
        c_day = parts[2] if len(parts) > 2 else 1
        cutoff_dt = datetime.datetime(c_year, c_month, c_day)
        if p_date:
            try:
                p_dt = datetime.datetime.strptime(p_date, "%Y-%m-%d")
                return p_dt < cutoff_dt
            except ValueError:
                pass
        if p_year:
            if p_year < c_year:
                return True
            if p_year == c_year and c_month > 1:
                return True
            return False
        return True
    except Exception:
        return True


def _normalize_openalex_work(work: Dict) -> Dict:
    work_id_raw = work.get("id") or ""
    short_id = work_id_raw.rstrip("/").split("/")[-1] if work_id_raw else ""

    title = work.get("title") or work.get("display_name") or ""
    authors = []
    for authorship in work.get("authorships") or []:
        author_obj = authorship.get("author") or {}
        name = author_obj.get("display_name")
        if name:
            authors.append({"name": name})

    primary_location = work.get("primary_location") or {}
    source = primary_location.get("source") or {}
    source_name = source.get("display_name")
    source_type = (source.get("type") or "").lower()

    biblio = work.get("biblio") or {}
    first_page = biblio.get("first_page")
    last_page = biblio.get("last_page")
    if first_page and last_page:
        pages = f"{first_page}-{last_page}"
    elif first_page:
        pages = str(first_page)
    else:
        pages = None

    journal_info = {}
    if source_type == "journal" and source_name:
        journal_info = {
            "name": source_name,
            "volume": biblio.get("volume"),
            "pages": pages,
        }

    return {
        "paperId": short_id,
        "title": title,
        "authors": authors,
        "venue": source_name or "arXiv",
        "year": work.get("publication_year"),
        "abstract": _reconstruct_abstract(work.get("abstract_inverted_index")),
        "citationCount": work.get("cited_by_count") or 0,
        "journal": journal_info,
        "publicationDate": work.get("publication_date"),
    }


def _build_openalex_params(base_params: Dict) -> Dict:
    params = dict(base_params)
    if OPENALEX_API_KEY:
        params["api_key"] = OPENALEX_API_KEY
    if OPENALEX_MAILTO:
        params["mailto"] = OPENALEX_MAILTO
    return params


def openalex_title_search(
    title_query: str, year_hint: int = None, cutoff_date: str = None
) -> Optional[Dict]:
    """Searches OpenAlex works by title and returns normalized metadata."""
    if not title_query:
        return None

    params = _build_openalex_params({"search": title_query, "per-page": 5})

    for attempt in range(3):
        try:
            rsp = requests.get(
                OPENALEX_WORKS_URL,
                params=params,
                timeout=10,
            )
            if rsp.status_code == 429:
                time.sleep(1.5 * (attempt + 1))
                continue
            if rsp.status_code != 200:
                return None

            results = rsp.json().get("results", [])
            if not results:
                return None

            best_match = None
            highest_score = 0
            best_base_ratio = 0

            for r in results:
                r_title = r.get("title") or r.get("display_name")
                if not r_title:
                    continue
                if not _is_date_valid(
                    r.get("publication_date"), r.get("publication_year"), cutoff_date
                ):
                    continue

                base_ratio = _fuzzy_ratio(title_query.lower(), r_title.lower())
                score = base_ratio
                if year_hint and r.get("publication_year") == year_hint:
                    score += 10
                if r.get("abstract_inverted_index"):
                    score += 5

                if score > highest_score:
                    highest_score = score
                    best_base_ratio = base_ratio
                    best_match = r

            if best_match is not None and (best_base_ratio > 70 or highest_score > 75):
                return _normalize_openalex_work(best_match)
            return None

        except Exception as e:
            print(f"      ⚠️ OpenAlex Error for '{title_query}': {e}")
            return None

    return None


def openalex_find_paper_id(paper_title: str, max_retries: int = 3) -> Optional[Dict]:
    """Queries OpenAlex by paper title and returns a unique OpenAlex work ID and title."""
    if not paper_title:
        return None

    params = _build_openalex_params({"search": paper_title, "per-page": 3})

    for attempt in range(max_retries):
        try:
            response = requests.get(OPENALEX_WORKS_URL, params=params, timeout=20)
            if response.status_code == 200:
                results = response.json().get("results") or []
                if results:
                    best = results[0]
                    best_ratio = -1
                    for item in results:
                        t = item.get("title") or item.get("display_name") or ""
                        ratio = _fuzzy_ratio(paper_title.lower(), t.lower())
                        if ratio > best_ratio:
                            best_ratio = ratio
                            best = item
                    work_id = (best.get("id") or "").rstrip("/").split("/")[-1]
                    work_title = best.get("title") or best.get("display_name") or ""
                    if work_id:
                        return {
                            "fetched_paper_id": work_id,
                            "fetched_paper_title": work_title,
                        }
                return None
            if response.status_code == 429:
                print("OpenAlex rate limit hit. Sleeping for 2 seconds...")
                time.sleep(2 * (attempt + 1))
                continue
            return None
        except Exception as e:
            print(f"Error fetching OpenAlex ID for ref: {paper_title}... -> {e}")
            return None

    return None


# Backwards-compatible alias
s2_title_search = openalex_title_search
