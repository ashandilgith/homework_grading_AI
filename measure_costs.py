"""Measure real marking cost per paper (GTM step 1, due 29 Dec).

Runs the same student scripts through one or more Gemini models using the
Batch API (50% off), with the marking scheme cached and thinking capped, then
reports tokens, pages and cost per paper, and compares marks between models.

Usage (needs GEMINI_API_KEY in the environment or .env):
    python measure_costs.py --scheme scheme.pdf --scripts ./scripts \
        --models gemini-3.1-pro-preview gemini-3.8-flash --thinking 2048

    --no-batch   run normal (interactive) calls instead of batch
    --no-cache   send the scheme with every paper instead of caching it

Outputs cost_results.csv and cost_summary.md in --out (default ./cost_run).
Uploaded files and caches are deleted at the end (student papers are personal data).

FREE-TIER KEYS: Gemini 3.1 Pro is not available (limit 0) and Batch is usually not offered,
so use: --models gemini-3.8-flash --no-batch. Google may use free-tier prompts to improve its
products, so do NOT send real students' papers on a free key; use sample or consented scripts.
"""
import argparse
import csv
import glob
import json
import os
import re
import sys
import time

from dotenv import load_dotenv
from google import genai
from google.genai import types
from pypdf import PdfReader

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("GEMINI_API_KEY", os.environ.get("GOOGLE_API_KEY", ""))
from grader_engine import build_prompt  # noqa: E402  (shared marking prompt)

load_dotenv()

# USD per 1M tokens (standard). Batch = 50% of these. Checked 27 Dec 2026.
PRICES = {
    "gemini-3.1-pro-preview": {"in": 2.00, "out": 12.00, "cached": 0.20, "storage_hr": 4.50},
    "gemini-3.8-flash": {"in": 1.50, "out": 7.50, "cached": 0.15, "storage_hr": 1.00},  # from 1 Jan 2027
    "gemini-3.5-flash-lite": {"in": 0.30, "out": 2.50, "cached": 0.03, "storage_hr": 1.00},
}
FX = float(os.environ.get("USD_LKR", "335"))
PAGES_PER_PAPER = 8  # GTM unit: 1 paper = up to 8 pages


def pages(path):
    try:
        return len(PdfReader(path).pages)
    except Exception:
        return 0


def upload(client, path):
    f = client.files.upload(file=path, config={"mime_type": "application/pdf"})
    while f.state and f.state.name == "PROCESSING":
        time.sleep(1)
        f = client.files.get(name=f.name)
    return f


def parse_marks(text):
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    if "{" in text:
        text = text[text.index("{"): text.rindex("}") + 1]
    data = json.loads(text)
    qs = {str(q.get("q")): float(q.get("score") or 0) for q in data.get("questions", [])}
    total = sum(qs.values())
    out_of = sum(float(q.get("max") or 0) for q in data.get("questions", []))
    return qs, total, out_of


def cost_usd(model, usage, batch, cache_tokens=0, cache_hours=0.0, n_papers=1):
    p = PRICES.get(model, PRICES["gemini-3.1-pro-preview"])
    k = 0.5 if batch else 1.0
    prompt = usage.get("prompt", 0)
    cached = usage.get("cached", 0)
    out = usage.get("candidates", 0) + usage.get("thoughts", 0)
    fresh = max(prompt - cached, 0)
    c = (fresh * p["in"] + cached * p["cached"] + out * p["out"]) / 1e6 * k
    # cache storage, shared across all papers in the run
    c += cache_tokens * p["storage_hr"] / 1e6 * cache_hours / max(n_papers, 1)
    return c


def run_model(client, model, scheme_file, scripts, args, prompt):
    cache = None
    cache_tokens = 0
    t0 = time.time()
    base_cfg = dict(
        thinking_config=types.ThinkingConfig(thinking_budget=args.thinking),
        response_mime_type="application/json",
    )
    if not args.no_cache:
        try:
            cache = client.caches.create(
                model=model,
                config=types.CreateCachedContentConfig(
                    display_name="eskwela-scheme",
                    contents=[types.Content(role="user", parts=[
                        types.Part.from_uri(file_uri=scheme_file.uri, mime_type="application/pdf"),
                        types.Part.from_text(text="This is the MARKING SCHEME (input 2).")])],
                    system_instruction=prompt,
                    ttl=f"{args.cache_ttl}s",
                ),
            )
            cache_tokens = (cache.usage_metadata.total_token_count if cache.usage_metadata else 0) or 0
        except Exception as e:  # scheme too small to cache, or model without caching
            print(f"  [{model}] cache not used: {e}")
            cache = None

    def contents_for(f):
        parts = [types.Part.from_uri(file_uri=f.uri, mime_type="application/pdf"),
                 types.Part.from_text(text="This is the STUDENT SUBMISSION (input 1). Mark it now.")]
        if cache is None:
            parts = [types.Part.from_uri(file_uri=scheme_file.uri, mime_type="application/pdf"),
                     types.Part.from_text(text=prompt)] + parts
        return [types.Content(role="user", parts=parts)]

    cfg = dict(base_cfg)
    if cache is not None:
        cfg["cached_content"] = cache.name

    results = []
    if args.no_batch:
        for name, f in scripts:
            r = client.models.generate_content(model=model, contents=contents_for(f),
                                               config=types.GenerateContentConfig(**cfg))
            results.append((name, r.text, r.usage_metadata))
    else:
        reqs = [types.InlinedRequest(contents=contents_for(f), config=types.GenerateContentConfig(**cfg),
                                     metadata={"script": name}) for name, f in scripts]
        job = client.batches.create(model=model, src=reqs, config={"display_name": "eskwela-cost-test"})
        print(f"  [{model}] batch {job.name} submitted; polling...")
        while job.state.name not in ("JOB_STATE_SUCCEEDED", "JOB_STATE_FAILED", "JOB_STATE_CANCELLED", "JOB_STATE_EXPIRED"):
            time.sleep(30)
            job = client.batches.get(name=job.name)
            print(f"    {job.state.name}")
        if job.state.name != "JOB_STATE_SUCCEEDED":
            raise RuntimeError(f"batch ended {job.state.name}: {job.error}")
        for (name, _), ir in zip(scripts, job.dest.inlined_responses):
            r = ir.response
            results.append((name, r.text if r else "", r.usage_metadata if r else None))

    hours = (time.time() - t0) / 3600
    if cache is not None:
        try:
            client.caches.delete(name=cache.name)
        except Exception:
            pass
    return results, cache_tokens, hours


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scheme", required=True)
    ap.add_argument("--scripts", required=True, help="folder of student PDFs, or a glob")
    ap.add_argument("--models", nargs="+", default=["gemini-3.1-pro-preview", "gemini-3.8-flash"])
    ap.add_argument("--thinking", type=int, default=2048, help="thinking token cap")
    ap.add_argument("--cache-ttl", type=int, default=3600)
    ap.add_argument("--no-batch", action="store_true")
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--out", default="cost_run")
    args = ap.parse_args()

    key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not key:
        sys.exit("Set GEMINI_API_KEY first.")
    client = genai.Client(api_key=key)
    os.makedirs(args.out, exist_ok=True)

    paths = sorted(glob.glob(os.path.join(args.scripts, "*.pdf")) if os.path.isdir(args.scripts) else glob.glob(args.scripts))
    if not paths:
        sys.exit("No student PDFs found.")
    prompt = build_prompt(0)

    uploaded = []
    try:
        scheme_file = upload(client, args.scheme)
        uploaded.append(scheme_file)
        scripts = []
        for p in paths:
            f = upload(client, p)
            uploaded.append(f)
            scripts.append((os.path.basename(p), f))
        page_count = {os.path.basename(p): pages(p) for p in paths}

        rows, marks = [], {}
        for model in args.models:
            print(f"Running {model} on {len(scripts)} scripts (batch={not args.no_batch}, cache={not args.no_cache})")
            results, cache_tokens, hours = run_model(client, model, scheme_file, scripts, args, prompt)
            for name, text, um in results:
                u = {
                    "prompt": getattr(um, "prompt_token_count", 0) or 0,
                    "cached": getattr(um, "cached_content_token_count", 0) or 0,
                    "candidates": getattr(um, "candidates_token_count", 0) or 0,
                    "thoughts": getattr(um, "thoughts_token_count", 0) or 0,
                }
                usd = cost_usd(model, u, not args.no_batch, cache_tokens, hours, len(results))
                try:
                    qs, total, out_of = parse_marks(text)
                    ok = True
                except Exception:
                    qs, total, out_of, ok = {}, 0, 0, False
                marks[(model, name)] = qs
                pg = page_count.get(name, 0)
                units = max(1, -(-pg // PAGES_PER_PAPER)) if pg else 1
                rows.append({
                    "model": model, "script": name, "pages": pg, "paper_units": units,
                    **u, "total_tokens": u["prompt"] + u["candidates"] + u["thoughts"],
                    "cost_usd": round(usd, 5), "cost_lkr": round(usd * FX, 2),
                    "cost_lkr_per_unit": round(usd * FX / units, 2),
                    "cost_lkr_per_unit_if_batch": round(cost_usd(model, u, True, cache_tokens, hours, len(results)) * FX / units, 2),
                    "score": total, "out_of": out_of, "parsed_ok": ok,
                })
    finally:
        for f in uploaded:  # privacy: remove papers from Gemini's file store
            try:
                client.files.delete(name=f.name)
            except Exception:
                pass

    with open(os.path.join(args.out, "cost_results.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    lines = ["# Eskwela cost test", "", f"Batch: {not args.no_batch} · Cache: {not args.no_cache} · Thinking cap: {args.thinking} · FX {FX}", ""]
    for model in args.models:
        mr = [r for r in rows if r["model"] == model]
        if not mr:
            continue
        lkr = sorted(r["cost_lkr_per_unit"] for r in mr)
        tok = sorted(r["total_tokens"] for r in mr)
        lines += [f"## {model}",
                  f"- papers: {len(mr)}, parsed OK: {sum(r['parsed_ok'] for r in mr)}",
                  f"- tokens per paper: median {tok[len(tok)//2]:,}, max {tok[-1]:,}",
                  f"- LKR per paper unit (8 pages): median {lkr[len(lkr)//2]:.1f}, max {lkr[-1]:.1f}",
                  f"- same, if run through Batch API: max {max(r['cost_lkr_per_unit_if_batch'] for r in mr):.1f}",
                  f"- margin at Rs 120: median {(1 - lkr[len(lkr)//2] / 120) * 100:.0f}%, worst {(1 - lkr[-1] / 120) * 100:.0f}%",
                  ""]
    if len(args.models) >= 2:
        a, b = args.models[0], args.models[1]
        diffs, agree, n = [], 0, 0
        for name, _ in scripts:
            qa, qb = marks.get((a, name), {}), marks.get((b, name), {})
            for q in set(qa) & set(qb):
                n += 1
                agree += qa[q] == qb[q]
            ta = sum(qa.values()); tb = sum(qb.values())
            diffs.append(abs(ta - tb))
        lines += [f"## {b} vs {a}",
                  f"- question-level agreement: {agree}/{n} ({(agree / n * 100 if n else 0):.0f}%)",
                  f"- total-mark difference per paper: mean {sum(diffs) / max(len(diffs), 1):.1f}, max {max(diffs) if diffs else 0:.1f}", ""]
    open(os.path.join(args.out, "cost_summary.md"), "w").write("\n".join(lines))
    print("\n".join(lines))


if __name__ == "__main__":
    main()
