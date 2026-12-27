import google.generativeai as genai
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
_configured = False


def _ensure_configured():
    """Configure lazily so the UI can load (and show a clear message) without a key."""
    global _configured, api_key
    if not _configured:
        api_key = api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if not api_key:
            raise ValueError("API Key missing! Please set GEMINI_API_KEY in your .env file.")
        genai.configure(api_key=api_key)
        _configured = True


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def _fmt(x):
    x = _num(x)
    return str(int(x)) if x.is_integer() else f"{x:g}"

def upload_to_gemini(path, mime_type="application/pdf"):
    """Uploads the given file to Gemini and waits for processing."""
    file = genai.upload_file(path, mime_type=mime_type)
    
    while file.state.name == "PROCESSING":
        time.sleep(1)
        file = genai.get_file(file.name)
        
    if file.state.name == "FAILED":
        raise ValueError(f"File {file.name} failed to process.")
        
    return file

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
    _ensure_configured()
    model = genai.GenerativeModel(MODEL_NAME)

    # 2. Upload Files (Directly to Gemini's free storage, bypassing your locked GCP bucket)
    student_pdf = upload_to_gemini(student_file_path)
    scheme_pdf = upload_to_gemini(scheme_file_path)
    
    files_to_send = [student_pdf, scheme_pdf]
    
    # --- STYLE GUIDE ---
    if report_template_path:
        files_to_send.append(upload_to_gemini(report_template_path))
    prompt = build_prompt(max_score_override, has_style=bool(report_template_path))

    files_to_send.append(prompt)
    
    # 4. Generate
    #response = model.generate_content(files_to_send)
    # 4. Generate (with a 10-minute extended timeout)
    response = model.generate_content(
        files_to_send, 
        request_options={"timeout": 600}
    )

    # Privacy: remove the uploaded papers from Gemini's file store right away
    for f in files_to_send:
        if hasattr(f, "name") and not isinstance(f, str):
            try:
                genai.delete_file(f.name)
            except Exception:
                pass
    
    # 5. Parsing + Python Markdown Compilation
    try:
        text = response.text.strip()
        
        # Clean up any accidental markdown code blocks from the AI
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
        # Fall back to the outermost {...} if the model added stray text
        if not text.startswith("{") and "{" in text:
            text = text[text.index("{"): text.rindex("}") + 1]

        data = json.loads(text.strip())
        # Never trust the model to stay within max marks
        for q in data.get("questions", []):
            q["score"] = max(0.0, min(_num(q.get("score")), _num(q.get("max")) or _num(q.get("score"))))
        
        # A. MATH CHECK
        calculated_score = sum(_num(q.get('score')) for q in data.get('questions', []))
        
        # B. DENOMINATOR CHECK 
        # (Note: Assuming this avoids the double-counting issue previously fixed for parent/child questions)
        if int(max_score_override) > 0:
            final_max = int(max_score_override)
        else:
            final_max = sum(_num(q.get('max')) for q in data.get('questions', []))

        # C. PYTHON-GENERATED READABLE REPORT
        student_name = data.get("student_name", "Unknown Student")
        
        report_lines = [
            f"**Student Name:** {student_name}",
            "\n### Detailed Question Breakdown"
        ]
        
        for q in data.get("questions", []):
            label = str(q.get('q', '?')).strip()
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
        
        feedback_report = "\n".join(report_lines)

        final_output_text = f"**VERIFIED SCORE:** {_fmt(calculated_score)} / {_fmt(final_max)}\n\n" + feedback_report

        return round(calculated_score), final_output_text, response.usage_metadata.total_token_count

    except Exception as e:
        print(f"JSON Parsing failed: {e}")
        tokens = getattr(getattr(response, "usage_metadata", None), "total_token_count", 0) or 0
        return 0, f"**Formatting Error.** Raw output:\n\n{response.text}", tokens