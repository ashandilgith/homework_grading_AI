from google import genai
from google.genai import types
import os
import time
import re
import json
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# FIX 1: Safely grab the API key whether it's named GEMINI_ or GOOGLE_ in your .env
api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
MODEL_NAME = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash")
# Tried in order when the main model is overloaded (503) or rate-limited (429)
FALLBACK_MODELS = [m.strip() for m in os.environ.get("GEMINI_FALLBACK_MODELS", "gemini-3.5-flash-lite").split(",") if m.strip()]
LAST_MODEL_USED = None
_RETRYABLE = ("503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED", "500", "INTERNAL", "overloaded", "high demand")


def _generate(client, contents):
    """Call Gemini with retries on temporary errors, then fall back to cheaper models."""
    global LAST_MODEL_USED
    import sys
    models = [os.environ.get("GEMINI_MODEL", MODEL_NAME)] + [m for m in FALLBACK_MODELS if m != MODEL_NAME]
    last_err = None
    for model in models:
        for attempt, wait in enumerate((0, 5, 15)):
            if wait:
                time.sleep(wait)
            t0 = time.time()
            try:
                print(f"[grader] {model} attempt {attempt+1}", file=sys.stderr, flush=True)
                budget = os.environ.get("GEMINI_THINKING_BUDGET", "2048")
                cfg = None
                if budget not in ("", "auto"):
                    cfg = types.GenerateContentConfig(
                        thinking_config=types.ThinkingConfig(thinking_budget=int(budget)))
                try:
                    resp = client.models.generate_content(model=model, contents=contents, config=cfg)
                except Exception as te:
                    if cfg is not None and "thinking" in str(te).lower():
                        resp = client.models.generate_content(model=model, contents=contents)
                    else:
                        raise
                print(f"[grader] {model} ok in {time.time()-t0:.1f}s", file=sys.stderr, flush=True)
                LAST_MODEL_USED = model
                return resp
            except Exception as e:
                last_err = e
                msg = str(e)
                print(f"[grader] {model} error after {time.time()-t0:.1f}s: {msg[:200]}", file=sys.stderr, flush=True)
                if not any(k in msg for k in _RETRYABLE):
                    raise
    raise RuntimeError("Google's AI service is busy right now. Please try again in a few minutes.") from last_err
_configured = False
_client = None
INLINE_LIMIT = 15 * 1024 * 1024  # send papers inline (never stored by Google) up to this total size


def _ensure_configured():
    """Configure lazily so the UI can load (and show a clear message) without a key."""
    global _configured, api_key, _client
    if not _configured:
        api_key = api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if not api_key:
            raise ValueError("API Key missing! Please set GEMINI_API_KEY in your .env file.")
        # google-genai sends the key as x-goog-api-key, which works with both AIza... and AQ.... keys
        _client = genai.Client(api_key=api_key.strip(),
                               http_options=types.HttpOptions(timeout=240_000))
        _configured = True
    return _client


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def _fmt(x):
    x = _num(x)
    return str(int(x)) if x.is_integer() else f"{x:g}"

def upload_to_gemini(path, mime_type="application/pdf"):
    """Uploads a large file to the Gemini Files API and waits for processing."""
    client = _ensure_configured()
    file = client.files.upload(file=path, config=types.UploadFileConfig(mime_type=mime_type))
    while file.state and file.state.name == "PROCESSING":
        time.sleep(1)
        file = client.files.get(name=file.name)
    if file.state and file.state.name == "FAILED":
        raise ValueError(f"File {file.name} failed to process.")
    return file


def _pdf_parts(paths):
    """Small PDFs go inline (nothing stored at Google); big ones via the Files API."""
    total = sum(os.path.getsize(p) for p in paths)
    if total <= INLINE_LIMIT:
        parts = []
        for p in paths:
            with open(p, "rb") as fh:
                parts.append(types.Part.from_bytes(data=fh.read(), mime_type="application/pdf"))
        return parts, []
    uploaded = [upload_to_gemini(p) for p in paths]
    return uploaded, uploaded

def build_prompt(max_score_override=0, has_style=False):
    """The marking instructions, shared by the app and the batch/cost tools."""
    # --- STYLE GUIDE ---
    style_instruction = "IMPORTANT: Adopt the TONE and STYLE of the provided 'Style Guide' PDF." if has_style else ""

    # --- DENOMINATOR LOGIC ---
    if int(max_score_override) > 0:
        max_score_instr = f"The total maximum marks for this paper is EXPLICITLY: {max_score_override}. Use this as the denominator."
    else:
        max_score_instr = "Detect the max marks. If optional questions exist, calculate only what a single student can attempt."

    # 3. REVISED PROMPT
    prompt = f"""
    You are an expert academic examiner and strict Teaching Assistant.

    INPUTS:
    1. Student Submission
    2. Marking Scheme
    3. Style Guide (Optional)

    {max_score_instr}
    {style_instruction}

    GRADING LOGIC (MANDATORY):

    Follow these steps EXACTLY:

    1. Identify the student name.
       - If not found, return "Unknown Student".

    2. Determine the correct total maximum marks:
       - Use explicit value if given.
       - Otherwise infer from marking scheme.
       - If optional questions exist, calculate only what a single student can attempt.
       - Calculate total maximum based on all mandatory questions (or where optional questions exist, the minimal mandatory) not just on questions attempted.

    3. Decompose the paper:
       - Break into ALL questions and sub-questions (e.g., 1a, 1b, 2c).
       - DO NOT skip any.

    4. Grade EACH question independently:
       For every question:
       - Compare strictly with marking scheme
       - Assign:
           score (numeric)
           max (numeric)
           status:
               "CORRECT" = full marks
               "PARTIAL" = some marks
               "INCORRECT" = wrong answer
               "UNATTEMPTED" = no answer - ensure to mark unattempted questions as unattempted.
       - Provide a SHORT justification explaining WHY marks were awarded or lost

    5. Consistency rules:
       - NEVER award marks without justification
       - NEVER exceed max marks
       - Be strict (do not assume correct intent if not shown)
       - If unclear answer → mark PARTIAL or INCORRECT with explanation

    6. After grading all questions:
       - Summarize:
           strengths (i.e. the areas of the subject the student seemed to have mastered in 3 to 5 lines)
           weaknesses (ie. which questions were unanswered, poorly answered or wrong, and any competency deficiency overlap, relevant observations in 3 to 5 lines)
           improvements (actionable)

    OUTPUT FORMAT (STRICT JSON ONLY):

    {{
        "student_name": "string",
        "questions": [
            {{
                "q": "Q1a",
                "score": 0,
                "max": 0,
                "status": "CORRECT | PARTIAL | INCORRECT | UNATTEMPTED",
                "reason": "short explanation"
            }}
        ],
        "summary": {{
            "strengths": "string",
            "weaknesses": "string",
            "improvements": "string"
        }}
    }}

    IMPORTANT:
    - DO NOT invent marks outside the scheme
    - DO NOT skip questions
    - DO NOT return anything outside JSON (No markdown blocks, no text outside the braces).
    """

    return prompt


def grade_submission(student_file_path, scheme_file_path, report_template_path=None, max_score_override=0):
    # 1. MODEL SELECTION
    #model = genai.GenerativeModel("gemini-2.5-pro")
    client = _ensure_configured()

    # 2. Papers: student script, marking scheme, optional style sample
    paths = [student_file_path, scheme_file_path] + ([report_template_path] if report_template_path else [])
    parts, uploaded = _pdf_parts(paths)
    prompt = build_prompt(max_score_override, has_style=bool(report_template_path))

    # 4. Generate
    try:
        response = _generate(client, parts + [prompt])
    finally:
        # Privacy: remove any uploaded papers from Gemini's file store right away
        for f in uploaded:
            try:
                client.files.delete(name=f.name)
            except Exception:
                pass
    
    tokens = getattr(getattr(response, "usage_metadata", None), "total_token_count", 0) or 0
    return parse_model_output(response.text or "", tokens, max_score_override)


def build_contents_from_bytes(paper_bytes, scheme_bytes, style_bytes=None, max_score_override=0):
    """Same request as grade_submission, built from raw PDF bytes (used by the overnight batch)."""
    parts = [types.Part.from_bytes(data=paper_bytes, mime_type="application/pdf"),
             types.Part.from_bytes(data=scheme_bytes, mime_type="application/pdf")]
    if style_bytes:
        parts.append(types.Part.from_bytes(data=style_bytes, mime_type="application/pdf"))
    return parts + [build_prompt(max_score_override, has_style=bool(style_bytes))]


def parse_model_output(raw_text, tokens=0, max_score_override=0):
    """Turn the model's JSON into (score, report_text, tokens). Scores are added up here, not by the AI."""
    try:
        text = (raw_text or "").strip()
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
        if not text.startswith("{") and "{" in text:
            text = text[text.index("{"): text.rindex("}") + 1]
        data = json.loads(text.strip())
        for q in data.get("questions", []):
            q["score"] = max(0.0, min(_num(q.get("score")), _num(q.get("max")) or _num(q.get("score"))))
        calculated_score = sum(_num(q.get("score")) for q in data.get("questions", []))
        if int(max_score_override) > 0:
            final_max = int(max_score_override)
        else:
            final_max = sum(_num(q.get("max")) for q in data.get("questions", []))

        student_name = data.get("student_name", "Unknown Student")
        report_lines = [f"**Student Name:** {student_name}", "\n### Detailed Question Breakdown"]
        for q in data.get("questions", []):
            label = str(q.get("q", "?")).strip()
            if not label.upper().startswith("Q"):
                label = "Q" + label
            report_lines.append(f"\n**{label}**")
            report_lines.append(f"Status: {q.get('status', 'N/A')}")
            report_lines.append(f"Score: {_fmt(q.get('score'))} / {_fmt(q.get('max'))}")
            report_lines.append(f"Feedback: {q.get('reason', '')}")
        summary = data.get("summary", {})
        report_lines.append("\n### Overall Performance Summary")
        report_lines.append(f"**Strengths:**\n{summary.get('strengths', 'None noted.')}\n")
        report_lines.append(f"**Weaknesses:**\n{summary.get('weaknesses', 'None noted.')}\n")
        report_lines.append(f"**Areas for Improvement:**\n{summary.get('improvements', 'None noted.')}")
        final_output_text = (f"**VERIFIED SCORE:** {_fmt(calculated_score)} / {_fmt(final_max)}\n\n"
                             + "\n".join(report_lines))
        return round(calculated_score), final_output_text, tokens
    except Exception as e:
        print(f"JSON Parsing failed: {e}")
        return 0, f"**Formatting Error.** Raw output:\n\n{raw_text}", tokens