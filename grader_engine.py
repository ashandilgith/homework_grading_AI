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


def _generate(client, contents, model=None):
    """Call Gemini with retries on temporary errors, then fall back to cheaper models."""
    global LAST_MODEL_USED
    import sys
    first = model or os.environ.get("GEMINI_MODEL", MODEL_NAME)
    models = [first] + [m for m in FALLBACK_MODELS if m != first]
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

def page_order_note(order):
    """[2, 1, 3] -> a sentence for the report; '' when the pages were already in order or the list is unusable."""
    try:
        order = [int(x) for x in (order or [])]
    except (TypeError, ValueError):
        return ""
    if len(order) < 2 or sorted(order) != list(range(1, len(order) + 1)) or order == sorted(order):
        return ""
    return ("The pages were uploaded out of order, so they were read and marked in this order: "
            + ", ".join(f"page {n}" for n in order) + " (numbered as uploaded).")


def normalize_q(label):
    """'Q3(a)', 'q 3a', '3.a' -> '3a'."""
    t = str(label or "").strip().lower()
    t = re.sub(r"^(question|q)\s*", "", t)
    return re.sub(r"[^0-9a-z]", "", t)


def parse_skip_list(text):
    """'Q3, 5b; Q7' -> ['3', '5b', '7']"""
    out = []
    for part in re.split(r"[,;\n]+", str(text or "")):
        n = normalize_q(part)
        if n and n not in out:
            out.append(n)
    return out


def is_skipped(label, skip_list):
    n = normalize_q(label)
    for s in skip_list or []:
        if n == s:
            return True
        # 'Q3' also covers 3a, 3b(i)...; '3' must not cover 31
        if n.startswith(s) and not (s[-1].isdigit() and n[len(s)].isdigit()):
            return True
    return False


def rules_text(settings):
    """Teacher's marking rules (dict from the app) -> instruction text for the prompt."""
    settings = settings or {}
    lines = []
    sp = settings.get("spelling", "scheme")
    if sp == "ignore":
        lines.append("Ignore spelling and grammar mistakes completely. Never deduct marks for them; judge only the content.")
    elif sp == "deduct":
        per = settings.get("spelling_penalty") or 1
        cap = settings.get("spelling_cap") or 2
        lines.append(f"Deduct {per:g} mark(s) for each spelling mistake in an answer, up to {cap:g} mark(s) per question, "
                     "and say in the reason how many marks were lost for spelling.")
    extra = str(settings.get("rules") or "").strip()
    if extra:
        lines.append(extra[:1500])
    return "\n".join(f"- {l}" for l in lines)


def build_prompt(max_score_override=0, has_style=False, settings=None):
    """The marking instructions, shared by the app and the batch/cost tools."""
    settings = settings or {}
    rules = rules_text(settings)
    rules_instr = ("TEACHER'S MARKING RULES (follow these exactly; where they differ from the general rules below, "
                   "these win):\n" + rules) if rules else ""
    skip = parse_skip_list(settings.get("skip", ""))
    skip_instr = ("QUESTIONS THE TEACHER HAS LEFT OUT: " + ", ".join("Q" + q for q in skip) +
                  " (including all their parts). Do not mark them. Still list them, with status \"NOT MARKED\", "
                  "score 0 and their usual max, and do not mention them as weaknesses.") if skip else ""
    if settings.get("check_pages"):
        skip_instr += ("\n    PAGE ORDER AND PAGE CHECK: these pages were photographed by hand and may be in the wrong order, "
                       "upside down or sideways. Before marking, work out the correct reading order from printed page "
                       "numbers, question numbers and sentences or workings that continue from one page to the next. "
                       "Read any upside-down or sideways page as if it were turned the right way up. Mark the paper in "
                       "that correct order, so an answer split across pages is judged as one answer. Add two top-level "
                       "fields: \"page_order\": the page numbers as uploaded (1 = first page uploaded) listed in the "
                       "correct reading order, e.g. [2, 1, 3]; and \"page_note\": one short sentence if any page is "
                       "repeated, cut off, upside down or unreadable, or if a question seems to be missing; otherwise an "
                       "empty string.")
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
    {rules_instr}
    {skip_instr}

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

    4b. Line-by-line checking for calculations, accounts and statements (MANDATORY):
       - List to yourself every entry/figure the scheme awards a mark for, then check the student's answer for EACH one.
       - A missing line item, a wrong figure, or an item on the wrong side loses that item's mark(s).
       - Apply "own figure" (of) marks only where the scheme allows them.
       - Give full marks ONLY if every mark-earning item in the scheme is present and correct. Name the missing or
         wrong items in the reason (e.g. "Rent payable 1,500 missing; sundry expenses should be 1,740").

    4c. Optional questions:
       - If the paper tells students to answer only some questions (e.g. "Answer THREE questions from this section"),
         mark the questions the student answered. List each question they did not choose with status "NOT MARKED",
         score 0, max 0. Never count an unchosen optional question as UNATTEMPTED.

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
                "status": "CORRECT | PARTIAL | INCORRECT | UNATTEMPTED | NOT MARKED",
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


def _grade_openai(model, paths, prompt):
    """Same marking request through OpenAI (Responses API, PDFs sent inline). Needs OPENAI_API_KEY."""
    import base64
    from openai import OpenAI
    oc = OpenAI(api_key=os.environ["OPENAI_API_KEY"])
    names = ["student_paper.pdf", "marking_scheme.pdf", "style_guide.pdf"]
    content = []
    for name, p in zip(names, paths):
        with open(p, "rb") as fh:
            b64 = base64.b64encode(fh.read()).decode()
        content.append({"type": "input_file", "filename": name, "file_data": f"data:application/pdf;base64,{b64}"})
    content.append({"type": "input_text", "text": prompt})
    last = None
    for wait in (0, 5, 15):
        if wait:
            time.sleep(wait)
        try:
            resp = oc.responses.create(model=model, input=[{"role": "user", "content": content}])
            usage = getattr(resp, "usage", None)
            return resp.output_text or "", int(getattr(usage, "total_tokens", 0) or 0)
        except Exception as e:
            last = e
            if not any(k in str(e) for k in ("429", "500", "503", "overloaded", "rate")):
                raise
    raise RuntimeError("OpenAI is busy right now. Please try again in a few minutes.") from last


def grade_submission(student_file_path, scheme_file_path, report_template_path=None, max_score_override=0, settings=None):
    # Model comes from the tutor's profile (Admin tab); default is GEMINI_MODEL
    model = (settings or {}).get("model") or None
    paths = [student_file_path, scheme_file_path] + ([report_template_path] if report_template_path else [])
    if model and model.startswith("gpt-"):
        if os.environ.get("OPENAI_API_KEY"):
            prompt = build_prompt(max_score_override, has_style=bool(report_template_path), settings=settings)
            text, tokens = _grade_openai(model, paths, prompt)
            global LAST_MODEL_USED
            LAST_MODEL_USED = model
            return parse_model_output(text, tokens, max_score_override, settings=settings)
        import sys
        print(f"[grader] {model} chosen but OPENAI_API_KEY is not set; using Gemini instead", file=sys.stderr, flush=True)
        model = None
    client = _ensure_configured()

    # Papers: student script, marking scheme, optional style sample
    parts, uploaded = _pdf_parts(paths)
    prompt = build_prompt(max_score_override, has_style=bool(report_template_path), settings=settings)

    # 4. Generate
    try:
        response = _generate(client, parts + [prompt], model=model)
    finally:
        # Privacy: remove any uploaded papers from Gemini's file store right away
        for f in uploaded:
            try:
                client.files.delete(name=f.name)
            except Exception:
                pass
    
    tokens = getattr(getattr(response, "usage_metadata", None), "total_token_count", 0) or 0
    return parse_model_output(response.text or "", tokens, max_score_override, settings=settings)


def build_contents_from_bytes(paper_bytes, scheme_bytes, style_bytes=None, max_score_override=0, settings=None):
    """Same request as grade_submission, built from raw PDF bytes (used by the overnight batch)."""
    parts = [types.Part.from_bytes(data=paper_bytes, mime_type="application/pdf"),
             types.Part.from_bytes(data=scheme_bytes, mime_type="application/pdf")]
    if style_bytes:
        parts.append(types.Part.from_bytes(data=style_bytes, mime_type="application/pdf"))
    return parts + [build_prompt(max_score_override, has_style=bool(style_bytes), settings=settings)]


def parse_model_output(raw_text, tokens=0, max_score_override=0, settings=None):
    """Turn the model's JSON into (score, report_text, tokens). Scores are added up here, not by the AI."""
    try:
        text = (raw_text or "").strip()
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
        if not text.startswith("{") and "{" in text:
            text = text[text.index("{"): text.rindex("}") + 1]
        data = json.loads(text.strip())
        skip = parse_skip_list((settings or {}).get("skip", ""))
        for q in data.get("questions", []):
            q["score"] = max(0.0, min(_num(q.get("score")), _num(q.get("max")) or _num(q.get("score"))))
            if str(q.get("status", "")).strip().upper() == "NOT MARKED" or (skip and is_skipped(q.get("q"), skip)):
                # Enforced here in code, whatever the model returned: not marked, not counted.
                teacher = bool(skip and is_skipped(q.get("q"), skip))
                q.update(score=0, max=0, status="NOT MARKED",
                         reason=("Left out by the teacher." if teacher else "Optional question not chosen by the student.")
                         + " Not counted in the total.")
        calculated_score = sum(_num(q.get("score")) for q in data.get("questions", []))
        if int(max_score_override) > 0:
            final_max = int(max_score_override)
        else:
            final_max = sum(_num(q.get("max")) for q in data.get("questions", []))

        student_name = data.get("student_name", "Unknown Student")
        report_lines = [f"**Student Name:** {student_name}"]
        order_note = page_order_note(data.get("page_order"))
        if order_note:
            report_lines.append(f"**Page order:** {order_note}")
        if str(data.get("page_note") or "").strip():
            report_lines.append(f"**Page check:** {str(data['page_note']).strip()}")
        report_lines.append("\n### Detailed Question Breakdown")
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