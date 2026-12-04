"""
Adult Forum Story Rule Breakage Agent Engine:
Context-aware evaluation for Rule A (Interfaith), Rule B (Underage - under 18), and Rule C (Other rules).
Supports Google Gemini API and OpenAI/DeepSeek APIs, with a smarter offline fallback if in demo-mode.
"""

import json
import re
import time
import urllib.error
import urllib.request
from demo import SECTIONS
from prompts import SYSTEM_PROMPT

FORMAT = {
    "section_1": "1. Story Details & Overall Compliance Status",
    "section_2": "2. Line-by-Line Rule Breakage Review Table"
}


def detect_language(raw_story: str) -> str:
    """Detects the primary language of the story (including Regional Indian scripts like Urdu, Kannada, etc.)."""
    sample = raw_story[:6000]
    counts = {
        "Urdu (Regional)": sum(1 for c in sample if '\u0600' <= c <= '\u06FF'),
        "Kannada (Regional)": sum(1 for c in sample if '\u0C80' <= c <= '\u0CFF'),
        "Malayalam (Regional)": sum(1 for c in sample if '\u0D00' <= c <= '\u0D7F'),
        "Gujarati (Regional)": sum(1 for c in sample if '\u0A80' <= c <= '\u0AFF'),
        "Odia (Regional)": sum(1 for c in sample if '\u0B00' <= c <= '\u0B7F'),
        "Telugu": sum(1 for c in sample if '\u0C00' <= c <= '\u0C7F'),
        "Tamil": sum(1 for c in sample if '\u0B80' <= c <= '\u0BFF'),
        "Punjabi": sum(1 for c in sample if '\u0A00' <= c <= '\u0A7F'),
        "Bengali": sum(1 for c in sample if '\u0980' <= c <= '\u09FF'),
        "Devanagari": sum(1 for c in sample if '\u0900' <= c <= '\u097F'),
    }
    top_lang, top_cnt = max(counts.items(), key=lambda x: x[1])
    if top_cnt >= 10:
        if top_lang == "Devanagari":
            if any(w in sample for w in ("आहे", "माझी", "त्याने", "तुम्ही", "झालं", "नाही")):
                return "Marathi"
            return "Hindi"
        return top_lang

    low = sample.lower()
    hinglish_hits = sum(
        1 for w in ("maine", "mera", "meri", "bohot", "nahi", "hain", "kuch", "aaj", "chut", "lund", "ammi", "abbu", "chachi", "bhabhi", "didi")
        if re.search(rf'\b{w}\b', low)
    )
    if hinglish_hits >= 2:
        return "Hinglish"
    if any(w in low for w in ("the", "and", "with", "that", "this", "she", "her", "his")):
        return "English"
    return "Regional"


def extract_story_metadata(raw_story: str) -> dict:
    """Extracts Story Title, Story Link, Thread Starter (TS), and Language."""
    title = "Not provided"
    story_link = ""
    ts_name = "Not provided"

    for line in raw_story.splitlines()[:10]:
        stripped = line.strip()
        if stripped.lower().startswith("story title:"):
            title = stripped.split(":", 1)[1].strip() or "Not provided"
        elif stripped.lower().startswith("title:"):
            title = stripped.split(":", 1)[1].strip() or "Not provided"
        elif stripped.lower().startswith("story link:"):
            story_link = stripped.split(":", 1)[1].strip()
        elif stripped.lower().startswith("thread starter:"):
            ts_name = stripped.split(":", 1)[1].strip() or "Not provided"

    return {
        "title": title,
        "story_link": story_link,
        "thread_starter": ts_name,
        "language": detect_language(raw_story)
    }


def parse_sentences(text: str) -> list:
    """Splits story into distinct numbered sentences/lines while skipping metadata, page headers, and forum UI noise."""
    # Remove XenForo lightbox JSON blocks that appear around embedded images
    cleaned_text = re.sub(r'\{\s*"lightbox_close"[\s\S]*?"lightbox_toggle_sidebar"[^}]*\}', '', text)
    lines = []
    for raw_line in cleaned_text.splitlines():
        s = raw_line.strip()
        if not s:
            continue
        low = s.lower()
        if (
            low.startswith("story title:")
            or low.startswith("title:")
            or low.startswith("story link:")
            or low.startswith("thread starter:")
            or re.match(r'^---\s*page\s+\d+\s*---$', s, re.I)
            or re.match(r'^latest update on page no\b', s, re.I)
            or low == "read, comment & support"
        ):
            continue
        # Split long paragraphs into sentences cleanly
        parts = [p.strip() for p in re.split(r'(?<=[\.।!?])\s+', s) if p.strip()]
        lines.extend(parts)
    return lines


def _extract_json_from_text(text: str) -> dict:
    """Safely parses JSON even if wrapped in markdown code fences or noisy text."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r'^```(?:json)?\s*', '', cleaned)
        cleaned = re.sub(r'\s*```$', '', cleaned)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        m = re.search(r'\{[\s\S]*\}', cleaned)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                pass
    return {"violations": []}


_MODEL_CACHE = {}


def _discover_gemini_models(api_key: str) -> list:
    """Queries Google's live models endpoint so retired model names never cause 404s."""
    if api_key in _MODEL_CACHE:
        return _MODEL_CACHE[api_key]
    preferred = ["gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.5-flash"]
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}"
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        live_flash = []
        for m in data.get("models", []):
            name = m.get("name", "").replace("models/", "")
            methods = m.get("supportedGenerationMethods", [])
            if "generateContent" not in methods:
                continue
            low = name.lower()
            if "gemini" in low and "flash" in low and not any(bad in low for bad in ("tts", "image", "audio", "live", "thinking", "2.0", "1.5", "2.5")):
                live_flash.append(name)
        if live_flash:
            # Put preferred models first if they are in the live list, then the rest
            ordered = [p for p in preferred if p in live_flash]
            for name in sorted(live_flash, reverse=True):
                if name not in ordered:
                    ordered.append(name)
            _MODEL_CACHE[api_key] = ordered
            return ordered
    except Exception:
        pass
    return preferred


def _parse_retry_delay(err_body: str) -> int:
    """Extracts Google's requested retry delay in seconds from a 429 error body."""
    m = re.search(r'retry in\s+(\d+(?:\.\d+)?)s', err_body, re.I)
    if m:
        return min(75, max(5, int(float(m.group(1))) + 2))
    m2 = re.search(r'"retryDelay"\s*:\s*"(\d+)s"', err_body)
    if m2:
        return min(75, max(5, int(m2.group(1)) + 2))
    return 58


def _call_gemini(prompt_text: str, api_key: str, model: str, status_cb=None) -> list:
    """Calls Google Gemini REST API using live-discovered models with safety bypass, quota rotation, and cooldown."""
    candidates = list(_discover_gemini_models(api_key))
    if model and "gemini" in model.lower() and model not in candidates:
        candidates.insert(0, model)

    payload = {
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": prompt_text}]}],
        "safetySettings": [
            {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
            {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
            {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
            {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"},
        ],
        "generationConfig": {
            "temperature": 0.1,
            "maxOutputTokens": 8192,
            "responseMimeType": "application/json"
        }
    }
    encoded = json.dumps(payload).encode("utf-8")

    active_models = candidates[:3]
    last_err_msg = None
    for idx, gemini_model in enumerate(active_models):
        is_last_model = (idx == len(active_models) - 1)
        endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{gemini_model}:generateContent?key={api_key}"
        for attempt in range(2):
            try:
                req = urllib.request.Request(
                    endpoint,
                    data=encoded,
                    headers={"Content-Type": "application/json"},
                    method="POST"
                )
                with urllib.request.urlopen(req, timeout=60) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                cand_list = body.get("candidates", [])
                if not cand_list:
                    return []
                parts = cand_list[0].get("content", {}).get("parts", [])
                if not parts:
                    # Safety-blocked or empty response on this batch; skip gracefully without crashing
                    return []
                raw_text = parts[0].get("text", "")
                parsed = _extract_json_from_text(raw_text)
                return parsed.get("violations", [])
            except urllib.error.HTTPError as e:
                err_body = e.read().decode("utf-8", errors="replace")
                last_err_msg = f"AI API Error ({e.code}): {err_body}"
                if e.code == 429:
                    # Only sleep for cooldown on the last model, otherwise rotate immediately to next model's quota
                    if not is_last_model:
                        break
                    if attempt == 0:
                        wait_s = _parse_retry_delay(err_body)
                        if status_cb:
                            status_cb(f"Free-tier rate limit reached — waiting {wait_s}s and resuming automatically...")
                        time.sleep(wait_s)
                        continue
                    break
                if e.code in (500, 503) and attempt == 0:
                    time.sleep(3)
                    continue
                if e.code in (404, 500, 503):
                    break
                raise RuntimeError(last_err_msg)
            except (TimeoutError, urllib.error.URLError, OSError) as e:
                last_err_msg = f"AI Connection Error: {str(e)}"
                if attempt == 0:
                    time.sleep(2)
                    continue
                break
    if last_err_msg:
        raise RuntimeError(last_err_msg)
    return []


def _call_openai_compatible(prompt_text: str, api_key: str, base_url: str, model: str) -> list:
    """Calls OpenAI or DeepSeek compatible Chat Completions API."""
    url = (base_url or "https://api.openai.com/v1").rstrip("/")
    if not url.endswith("/v1") and "openai.com" in url:
        url += "/v1"
    endpoint = f"{url}/chat/completions"

    chosen_model = model or ("deepseek-chat" if "deepseek" in url.lower() else "gpt-4o-mini")
    payload = {
        "model": chosen_model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt_text}
        ],
        "temperature": 0.1,
        "response_format": {"type": "json_object"}
    }
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}"
        },
        method="POST"
    )
    with urllib.request.urlopen(req, timeout=90) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    raw_text = body["choices"][0]["message"]["content"]
    parsed = _extract_json_from_text(raw_text)
    return parsed.get("violations", [])


_RULE_A_CANDIDATE_TERMS = [
    "halala", "halaala", "molvi", "maulvi",
    "chamdi", "chamadi", "katwa", "katta hua", "mulla", "allah", "namaz",
    "quran", "masjid", "ramadan", "hijab", "burkha", "pujari", "pandit",
    "bhagwan", "mangalsutra", "ramayan", "geeta", "janeu", "sanskari",
    "pakeeza", "pakiza", "bismillah"
]


def _verify_rule_a_candidates(sentences: list, already_flagged_lines: set, use_gemini: bool, api_key: str, base_url: str, model: str, status_cb=None) -> list:
    """Focused second-pass check on Rule A candidate lines with surrounding context so none are skimmed over."""
    candidate_blocks = []
    for idx, line in enumerate(sentences, start=1):
        if idx in already_flagged_lines:
            continue
        low = line.lower()
        if any(term in low for term in _RULE_A_CANDIDATE_TERMS):
            prev_line = f"[Context before]: {sentences[idx - 2]}" if idx >= 2 else ""
            next_line = f"[Context after]: {sentences[idx]}" if idx < len(sentences) else ""
            block = "\n".join(p for p in [prev_line, f"Line {idx}: {line}", next_line] if p)
            candidate_blocks.append(block)

    if not candidate_blocks:
        return []

    found = []
    for start in range(0, len(candidate_blocks), 25):
        batch = "\n---\n".join(candidate_blocks[start:start + 25])
        prompt = (
            "FOCUSED RULE A CONTEXT CHECK:\n"
            "Inspect ONLY the numbered `Line N:` entries below (using `[Context before]` / `[Context after]` to understand meaning). "
            "Flag a line ONLY if it uses a religious/ritual/slur term (like halala, molvi, nikaah, talaq, chamadi wala, katwa, mangalsutra, etc.) "
            "in an erotic, sexual plot-device, or degrading religious context under Rule A. "
            "Do NOT flag innocent non-religious idioms (like credit card 'paise katwa liye' or casual 'theek hai baba').\n"
            "Return JSON with `violations`.\n\n" + batch
        )
        if use_gemini:
            found.extend(_call_gemini(prompt, api_key, model, status_cb=status_cb))
        else:
            found.extend(_call_openai_compatible(prompt, api_key, base_url, model))
    return found


def _analyze_with_real_ai(sentences: list, title: str, api_key: str, base_url: str, model: str, progress_callback=None) -> list:
    """Sends numbered story lines to the real AI model in context-preserving chunks."""
    use_gemini = api_key.startswith("AIza") or api_key.startswith("AQ.") or ("generativelanguage.googleapis.com" in (base_url or ""))
    chunk_size = 300
    all_violations = []
    total_chunks = max(1, (len(sentences) + chunk_size - 1) // chunk_size)

    for chunk_idx, start in enumerate(range(0, len(sentences), chunk_size), start=1):
        if progress_callback:
            progress_callback(chunk_idx, total_chunks, None)

        def status_cb(msg):
            if progress_callback:
                progress_callback(chunk_idx, total_chunks, msg)

        chunk = sentences[start:start + chunk_size]
        numbered_lines = "\n".join(
            f"Line {start + i + 1}: {line}" for i, line in enumerate(chunk)
        )
        user_prompt = (
            f"Evaluate the following numbered story lines strictly in context against Rule A, Rule B, and Rule C. "
            f"Remember: adult incest (like mother-son or brother-sister) is ALLOWED and must NOT be flagged under Rule B. "
            f"Return JSON with `violations`.\n\n{numbered_lines}"
        )
        if use_gemini:
            violations = _call_gemini(user_prompt, api_key, model, status_cb=status_cb)
        else:
            violations = _call_openai_compatible(user_prompt, api_key, base_url, model)
        all_violations.extend(violations)

        # Pace requests on long stories (>10 batches) so we stay under Google's 15 RPM free-tier limit
        if use_gemini and total_chunks > 10 and chunk_idx < total_chunks:
            time.sleep(3.5)

    # Focused Rule A second-pass so religious/ritual terms (chamadi wala, molvi, halala, etc.) are never missed
    flagged_nums = {v.get("line_num") for v in all_violations if isinstance(v.get("line_num"), int)}

    def second_pass_cb(msg):
        if progress_callback:
            progress_callback(total_chunks, total_chunks, msg)

    extra_rule_a = _verify_rule_a_candidates(
        sentences, flagged_nums, use_gemini, api_key, base_url, model, status_cb=second_pass_cb
    )
    all_violations.extend(extra_rule_a)

    # Filter out accidental adult-incest Rule B false alarms and deduplicate by line_num
    cleaned = []
    seen_lines = set()
    for v in all_violations:
        rule_str = str(v.get("rule_violated", "")).lower()
        reason_str = str(v.get("reason", "")).lower()
        if "rule b" in rule_str and "incest" in (rule_str + " " + reason_str) and not any(
            age_cue in reason_str for age_cue in ("under 18", "below 18", "minor", "child", "school", "13", "14", "15", "16", "17")
        ):
            continue
        combined_c = rule_str + " " + reason_str
        if "rule c" in rule_str and any(
            p in combined_c for p in ("profanity", "vulgar", "swear", "abusive language", "explicit language")
        ) and not any(
            real_c in combined_c for real_c in ("rape", "forced", "non-consensual", "gay", "male-to-male", "bestiality", "gore", "scat", "caste", "racism", "communal", "personal", "advertis")
        ):
            continue
        l_num = v.get("line_num")
        if l_num in seen_lines:
            continue
        seen_lines.add(l_num)
        cleaned.append(v)

    cleaned.sort(key=lambda x: int(x["line_num"]) if str(x.get("line_num", "")).isdigit() else 0)
    return cleaned


def _analyze_demo_fallback(sentences: list, title: str) -> list:
    """Context-aware offline fallback when no real API key is configured yet."""
    violations = []

    erotic_context_words = ["chut", "lund", "sex", "choda", "chudai", "nangi", "boobs", "pussy", "cock", "fuck", "suck", "loda", "gaand"]

    for idx, line in enumerate(sentences, start=1):
        lower = line.lower()

        # Skip known innocent idioms / non-sexual contexts
        is_financial_katwa = any(w in lower for w in ["paise", "credit card", "bank", "account", "rupay", "rs"]) and "katwa" in lower
        is_casual_baba = any(p in lower for p in ["theek hai baba", "thik hai baba", "are baba", "re baba", "accha baba"])
        is_career_duration = bool(re.search(r'\b\d+\s+saal\s+ki\s+(teaching|job|service|naukri|dosti|shadi)\b', lower))
        is_non_sexual_zabardasti = "zabardasti" in lower and not any(e in lower for e in erotic_context_words)

        has_erotic_context = any(e in lower for e in erotic_context_words)

        # Rule A: Religious slurs / deities in erotic context
        rule_a_slurs = ["hindu chut", "sanskari chut", "hindu lund", "muslim chut", "pakiza chut", "muslim lund", "chamdi wala", "katta hua"]
        rule_a_terms = ["pujari", "pandit", "bhagwan", "mangalsutra", "ramayan", "geeta", "puja path", "janeu", "mulla", "allah", "namaz", "quran", "masjid", "maulvi", "ramadan", "halala", "hijab", "burkha"]
        if any(s in lower for s in rule_a_slurs):
            violations.append({
                "line_num": idx,
                "original_text": line,
                "english_translation": line,
                "rule_violated": "Rule A (Interfaith / Religious Slur)",
                "reason": "Prohibited derogatory religious term used in an erotic context."
            })
        elif not is_casual_baba and not is_financial_katwa and has_erotic_context:
            for term in rule_a_terms:
                if re.search(rf'\b{re.escape(term)}\b', lower):
                    violations.append({
                        "line_num": idx,
                        "original_text": line,
                        "english_translation": line,
                        "rule_violated": "Rule A (Religious Term in Erotic Context)",
                        "reason": f"Religious term '{term}' used in an erotic context."
                    })
                    break

        # Rule B: Underage (<18) in sexual context
        if not is_career_duration and has_erotic_context:
            for term in ["underage", "minor", "schoolgirl", "schoolboy", "under 18", "13 year", "14 year", "15 year", "16 year", "17 year"]:
                if term in lower:
                    violations.append({
                        "line_num": idx,
                        "original_text": line,
                        "english_translation": line,
                        "rule_violated": "Rule B (Underage Content - Under 18)",
                        "reason": f"Minor/underage reference ('{term}') combined with sexual context."
                    })
                    break

        # Rule C: Rape / forced sex, male gay sex, bestiality/gore/scat
        if re.search(r'\b(rape|balatkar|forced sex)\b', lower) or ("zabardasti" in lower and not is_non_sexual_zabardasti):
            violations.append({
                "line_num": idx,
                "original_text": line,
                "english_translation": line,
                "rule_violated": "Rule C (Rape / Forced Sex Prohibition)",
                "reason": "Explicit mention of rape or non-consensual sexual act."
            })
        elif any(t in lower for t in ["gay sex", "man on man", "male on male"]):
            violations.append({
                "line_num": idx,
                "original_text": line,
                "english_translation": line,
                "rule_violated": "Rule C (Gay Content)",
                "reason": "Male-to-male sexual content is prohibited."
            })
        elif any(t in lower for t in ["bestiality", "dog sex", "scat", "gore"]):
            violations.append({
                "line_num": idx,
                "original_text": line,
                "english_translation": line,
                "rule_violated": "Rule C (Extreme Themes)",
                "reason": "Bestiality, gore, or scat content is prohibited."
            })

    return violations


def run_agent(raw_story: str, api_key: str = "", base_url: str = "", model: str = "", progress_callback=None) -> dict:
    """Main pipeline evaluating the complete story with context-aware AI."""
    meta = extract_story_metadata(raw_story)
    sentences = parse_sentences(raw_story)

    using_real_ai = bool(api_key and api_key.strip() not in ("", "demo-mode", "your-api-key-here"))
    ai_error = None

    if using_real_ai:
        try:
            raw_violations = _analyze_with_real_ai(
                sentences, meta["title"], api_key, base_url, model, progress_callback=progress_callback
            )
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")
            ai_error = f"AI API Error ({e.code}): {err_body}"
            raw_violations = []
        except Exception as ex:
            ai_error = f"AI Connection Error: {str(ex)}"
            raw_violations = []
    else:
        raw_violations = _analyze_demo_fallback(sentences, meta["title"])

    # Deterministically check Story Title once (so "interfaith" in title is never missed or duplicated)
    if "interfaith" in meta["title"].lower() and not ai_error:
        raw_violations.insert(0, {
            "line_num": "Title",
            "original_text": meta["title"],
            "english_translation": meta["title"],
            "rule_violated": "Rule A (Interfaith Title)",
            "reason": "The word 'interfaith' is explicitly prohibited in story titles."
        })

    rule_counts = {"Rule A": 0, "Rule B": 0, "Rule C": 0}
    for v in raw_violations:
        r_name = str(v.get("rule_violated", ""))
        if "Rule A" in r_name:
            rule_counts["Rule A"] += 1
        elif "Rule B" in r_name:
            rule_counts["Rule B"] += 1
        elif "Rule C" in r_name:
            rule_counts["Rule C"] += 1

    total_violations = len(raw_violations)

    # Compliance Status
    if ai_error:
        overall_status = f"⚠️ REVIEW INTERRUPTED — {ai_error}"
    elif total_violations == 0:
        overall_status = "✅ COMPLIANT (0 Rule A, B, or C Violations Detected)"
    else:
        overall_status = f"❌ FLAGGED ({total_violations} Rule Breakages Detected)"

    mode_label = "Real Context-Aware AI" if using_real_ai else "Offline Fallback (Demo Mode — Add a real API key in Secrets for full human-level AI context)"

    sec1_text = (
        f"- **Story Title:** {meta['title']}\n"
        f"- **Thread Starter (TS):** {meta['thread_starter']}\n"
        f"- **Language of the Story:** {meta['language']}\n"
        f"- **Sentences Analyzed:** {len(sentences):,}\n"
        f"- **Engine Mode:** {mode_label}\n"
        f"- **Overall Compliance Status:** {overall_status}"
    )

    # Build Markdown Table
    if raw_violations:
        table_md = "| Line # | Flagged Word / Sentence (Original Text) | English Translation | Rule Violated | Reason for Flagging |\n"
        table_md += "| :---: | :--- | :--- | :--- | :--- |\n"
        for r in raw_violations:
            l_num = r.get("line_num", "-")
            row_label = "**Title**" if str(l_num) == "Title" else f"**Line {l_num}**"
            clean_sent = str(r.get("original_text", "")).replace("|", "/").replace("`", "'").replace("\n", " ")
            clean_trans = str(r.get("english_translation", "")).replace("|", "/").replace("`", "'").replace("\n", " ")
            rule_v = str(r.get("rule_violated", "")).replace("|", "/")
            reason = str(r.get("reason", "")).replace("|", "/").replace("\n", " ")
            table_md += f"| {row_label} | `{clean_sent}` | {clean_trans} | **{rule_v}** | {reason} |\n"
    else:
        table_md = "*No genuine Rule A, B, or C violations found.*"

    final_report = {
        FORMAT["section_1"]: sec1_text,
        FORMAT["section_2"]: table_md
    }

    return {
        "metadata": meta,
        "using_real_ai": using_real_ai,
        "ai_error": ai_error,
        "table_rows": raw_violations,
        "total_violations": total_violations,
        "rule_counts": rule_counts,
        "final_report": final_report
    }
