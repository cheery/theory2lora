"""theory2lora.py — Spec -> Lint -> Tiny Local LoRA (Generative Context Distillation v2).

Compiles a verified specification (Markdown/text policy doc, or single/multi-shard .thought logic
files verified by designed_lint.py) into a compact, portable LoRA adapter for a small local LLM
(Qwen/Qwen3-0.6B or Qwen/Qwen3-1.7B) so it answers policy/spec questions locally on CPU with
ZERO spec tokens in the prompt.

v2 Pipeline:
  1. audit     : Verify .thought specs via designed_lint (single check or multi-shard merge + optional
                 epistemic auto-repair -> deterministic English), or analyze .md/.txt specs and extract
                 individual rule lines for uniform coverage. Fails fast on unfixed .thought errors.
  2. build     : (Modal L40S) Bundled single-container build supporting 1+ student models
                 (--students Qwen/Qwen3-0.6B Qwen/Qwen3-1.7B):
                 (a) Batched Qwen3.5-9B query synthesis (batch_size=8) with per-rule & contrastive-pair
                     prompts -> train (480) + dev val (32) + probe (80) + strictly disjoint test (48).
                 (b) Batched Qwen3.5-9B grounded teacher answers conditioned on [Spec + Query].
                 (c) Round-1 LoRA SFT (NO spec in prompt, label_smoothing=0.05, val-loss early stopping).
                 (d) Round-2 On-Policy DAgger Refinement: mine student mistakes on the 80 unseen probe
                     questions via Qwen3.5-9B, mix missed probes (2x) + replay train items, and run low-LR
                     refinement (checkpoint selected strictly on dev val loss — zero test leakage).
                 (e) Full held-out evaluation (Base-NoSpec, Base-InContext, Distilled-R1, Distilled-R2)
                     via Token F1 + strict Qwen3.5-9B rubric judge + portable adapter.pt + PEFT export.
  3. ask/chat  : Local CPU Q&A with 0 spec tokens in prompt (merges LoRA into weights at load time).

Usage:
    python3 projects/theory2lora/theory2lora.py selftest
    python3 projects/theory2lora/theory2lora.py audit --spec projects/theory2lora/examples/deploy_policy.md
    modal run modal_rllm.py --script t2lora --gpu L40S --args "build --spec projects/theory2lora/examples/deploy_policy.md --out adapters/deploy_v2 --students Qwen/Qwen3-0.6B Qwen/Qwen3-1.7B"
    .venv/bin/python projects/theory2lora/theory2lora.py ask --adapter adapters/deploy_v2/qwen3_0.6b "Can we drop a column during a Sev-1?"
    .venv/bin/python projects/theory2lora/theory2lora.py chat --adapter adapters/deploy_v2/qwen3_1.7b
"""
import argparse
import collections
import copy
import gc
import hashlib
import json
import math
import os
import random
import re
import sys
import time

import designed_lang as dl
import designed_lint as dlint


DEFAULT_TEACHER = "Qwen/Qwen3.5-9B"
DEFAULT_STUDENT = "Qwen/Qwen3-0.6B"
CATEGORIES = ("lookup", "scenario", "exception", "abstain")

ABSTAIN_TOPICS = (
    "employee vacation, PTO, sick leave, and parental leave policies",
    "company laptop models, monitor stipends, and developer workstation hardware",
    "AWS/cloud monthly spend budgets, FinOps alerts, and cost allocation tags",
    "engineering hiring loops, interview rubrics, salary bands, and promotions",
    "corporate VPN, password rotation intervals, MFA hardware keys, and badge access",
    "office attendance days, remote work relocation rules, and travel reimbursements",
    "customer support ticket SLAs, refund thresholds, and enterprise contract renewals",
    "open-source licensing, third-party vendor procurement, and legal NDA sign-off",
)


# ============================================================================ 1. Audit & Spec Compiler

def repair_merged_graph(merge_res):
    """Deterministic epistemic-hierarchy repair over a designed_lint.merge_docs() graph.

    Resolution policy (seen > inf > told > assume):
      - E08 contradiction: drop strictly lower-trust claim.
      - E15 cross-piece unmet/violated condition: drop lower-trust unconditional claim.
      - E14 (role-swap) or E16 (quantifier leap) on an [inf] claim: drop the fallacious [inf] claim.
      - Cascade-prune any [inf] claim whose cited parent was dropped.
    """
    claims = list(merge_res["claims"])
    by_id = {c.id: c for c in claims}
    drop = {}

    for d in merge_res["diags"]:
        code, cid, msg = d["code"], d["claim"], d["message"]
        if cid not in by_id:
            continue
        c = by_id[cid]
        if code == "E08":
            m = re.search(r"with (s\d+)", msg)
            if m and m.group(1) in by_id:
                other = by_id[m.group(1)]
                r_c = dlint.EPISTEMIC_RANK.get(c.epistemic, -1)
                r_o = dlint.EPISTEMIC_RANK.get(other.epistemic, -1)
                if r_c < r_o:
                    drop.setdefault(cid, f"E08 contradicted by higher-trust {other.id} [{other.epistemic}]")
                elif r_o < r_c:
                    drop.setdefault(other.id, f"E08 contradicted by higher-trust {cid} [{c.epistemic}]")
        elif code == "E15" and "cross-piece" in msg:
            m = re.search(r"from (s\d+)", msg) or re.search(r"violated: (s\d+)", msg)
            if m and m.group(1) in by_id:
                rule_c = by_id[m.group(1)]
                if dlint.EPISTEMIC_RANK.get(c.epistemic, -1) < dlint.EPISTEMIC_RANK.get(rule_c.epistemic, -1):
                    drop.setdefault(cid, f"E15 unmet condition from higher-trust {rule_c.id} [{rule_c.epistemic}]")
        elif code in ("E14", "E16"):
            if c.epistemic == "inf" or c.parents:
                drop.setdefault(cid, f"{code} fallacious inference: {msg[:80]}")

    changed = True
    while changed:
        changed = False
        for c in claims:
            if c.id not in drop and c.parents and any(p in drop for p in c.parents):
                drop[c.id] = "parent dropped during epistemic repair"
                changed = True

    kept = [c for c in claims if c.id not in drop]
    post_diags = dlint.lint_doc(kept, strict_epistemic=True)
    return kept, drop, post_diags


def _infer_title(spec_paths, raw_texts):
    for txt in raw_texts:
        for line in txt.splitlines():
            s = line.strip()
            if s.startswith("#"):
                t = s.lstrip("#").strip()
                if t:
                    return t
    if len(spec_paths) == 1:
        return os.path.splitext(os.path.basename(spec_paths[0]))[0].replace("_", " ").title()
    return " + ".join(os.path.splitext(os.path.basename(p))[0] for p in spec_paths)


def extract_spec_rules(spec_text):
    """Extract individual rule/clause lines from Markdown, plain text, or compiled .thought specs."""
    rules = []
    for raw in spec_text.splitlines():
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        if re.match(r"^([-*+]|\d+\.)\s+", s):
            body = re.sub(r"^([-*+]|\d+\.)\s+", "", s).strip()
            if len(body) >= 12:
                rules.append(body)
        elif re.match(r"^Rule\s+\d+", s):
            rules.append(s)
    if not rules:
        # Paragraph / sentence fallback for unbulleted prose specs
        for blk in spec_text.split("\n\n"):
            s = re.sub(r"\s+", " ", blk).strip()
            if len(s) >= 20 and not s.startswith("#"):
                rules.append(s)
    return rules


def _scan_text_warnings(spec_text):
    """Lightweight structural smell scan for Markdown/text specs (advisory warnings only)."""
    warnings = []
    lines = [l.strip() for l in spec_text.splitlines()]
    bullets = [re.sub(r"^[-*+]\s+|^\d+\.\s+", "", l).strip() for l in lines if re.match(r"^([-*+]|\d+\.)\s+", l)]
    seen = collections.Counter(b.lower() for b in bullets if len(b) > 12)
    for txt, cnt in seen.items():
        if cnt > 1:
            warnings.append(f"Duplicate rule line ({cnt}x): '{txt[:70]}'")
    for i, l in enumerate(lines):
        if l.startswith("#"):
            lvl = len(l) - len(l.lstrip("#"))
            nxt = next((x for x in lines[i + 1:] if x), "")
            if not nxt:
                warnings.append(f"Empty section heading: '{l}'")
            elif nxt.startswith("#"):
                nxt_lvl = len(nxt) - len(nxt.lstrip("#"))
                if nxt_lvl <= lvl:
                    warnings.append(f"Empty section heading: '{l}'")
    return warnings


def format_compiled_thought_spec(claims, raw_texts, title):
    """Compile verified .thought AST claims into clean, unnumbered natural-language bullet points,
    preserving author # Principle comments from each verified shard (no arbitrary 'Rule N:' numbers)."""
    principles = []
    for txt in raw_texts:
        for line in txt.splitlines():
            s = line.strip()
            if not s.startswith("#"):
                continue
            body = s.lstrip("#").strip()
            if not body:
                continue
            if re.match(r"^(Principle|Principles|Provenance)\s*:", body, re.I):
                val = re.sub(r"^(Principle|Principles|Provenance)\s*:\s*", "", body, flags=re.I).strip()
                if val:
                    principles.append(val)
            elif body.startswith("-") and len(body) > 10:
                principles.append(body.lstrip("- ").strip())

    raw_en = dlint.compile_ast_to_english(claims, title="")
    raw_en = re.sub(r"«([^»]+)»", lambda m: m.group(1).replace("_", " "), raw_en)
    ast_bullets = []
    for line in raw_en.splitlines():
        s = line.strip()
        if not s or s.startswith("Additional established facts:") or "BLOCKING / NEGATIVE" in s:
            continue
        if re.match(r"^Rule\s+\d+\s*\[.*\]:$", s):
            continue
        s = re.sub(r"^Rule\s+\d+:\s*", "", s)
        s = re.sub(r"^-\s*POSITIVE:\s*", "", s)
        s = re.sub(r"^\*\s*", "Exception: ", s)
        s = re.sub(r"^-\s*", "", s)
        s = s.replace(" — ONLY when NONE of the blocking/negative conditions below hold.", ".")
        s = s.replace("..", ".").strip()
        # Skip raw @sK internal reference placeholders that carry no standalone meaning
        if "@s" in s:
            continue
        if len(s) >= 10:
            ast_bullets.append(f"- {s}")

    out = [f"# {title}"]
    if principles:
        out.append("\n## Core Principles")
        for p in principles:
            out.append(f"- {p}")
    out.append("\n## Verified Causal Rules")
    out.extend(ast_bullets)
    return "\n".join(out)


def audit_specs(spec_paths, auto_repair=False, lenient=False, title_override=""):
    """Audit 1+ spec files (.thought or .md/.txt) and return a structured spec package."""
    if not spec_paths:
        raise ValueError("At least one --spec file is required.")
    raw_texts = []
    for p in spec_paths:
        if not os.path.isfile(p):
            raise FileNotFoundError(f"Spec file not found: {p}")
        with open(p, encoding="utf-8") as f:
            txt = f.read().strip()
        if not txt:
            raise ValueError(f"Spec file is empty: {p}")
        raw_texts.append(txt)

    all_thought = all(p.endswith(".thought") for p in spec_paths)
    title = title_override.strip() or _infer_title(spec_paths, raw_texts)

    if all_thought:
        dl.set_version("1.10por")
        docs = [dlint.parse_doc(t) for t in raw_texts]
        dropped = {}
        if len(docs) == 1:
            claims = docs[0]
            diags = dlint.lint_doc(claims, strict_epistemic=not lenient)
        else:
            labels = [os.path.splitext(os.path.basename(p))[0] for p in spec_paths]
            seen_lbl = collections.Counter()
            uniq_labels = []
            for l in labels:
                seen_lbl[l] += 1
                uniq_labels.append(l if seen_lbl[l] == 1 else f"{l}_{seen_lbl[l]}")
            mres = dlint.merge_docs(docs, labels=uniq_labels, strict_epistemic=not lenient)
            claims = mres["claims"]
            diags = mres["diags"]
            if auto_repair and any(d["severity"] == "error" for d in diags):
                claims, dropped, diags = repair_merged_graph(mres)

        errors = [f"[{d['code']}] {d['claim']}: {d['message']}" for d in diags if d["severity"] == "error"]
        warnings = [f"[{d['code']}] {d['claim']}: {d['message']}" for d in diags if d["severity"] == "warning"]
        spec_text = format_compiled_thought_spec(claims, raw_texts, title)
        rules = extract_spec_rules(spec_text)
        n_rules = len(claims)
        mode = "thought"
    else:
        if len(spec_paths) == 1:
            spec_text = raw_texts[0]
        else:
            parts = []
            for p, txt in zip(spec_paths, raw_texts):
                parts.append(f"### Source: {os.path.basename(p)}\n{txt}")
            spec_text = "\n\n".join(parts)
        errors = []
        warnings = _scan_text_warnings(spec_text)
        rules = extract_spec_rules(spec_text)
        n_rules = len(rules)
        dropped = {}
        mode = "text"

    words = len(spec_text.split())
    est_tokens = int(math.ceil(words * 1.35))
    spec_hash = hashlib.sha256(spec_text.encode("utf-8")).hexdigest()[:12]
    return dict(
        ok=(len(errors) == 0),
        mode=mode,
        title=title,
        sources=list(spec_paths),
        spec_text=spec_text,
        rules=rules,
        spec_hash=spec_hash,
        n_rules=n_rules,
        n_chars=len(spec_text),
        n_words=words,
        est_tokens=est_tokens,
        errors=errors,
        warnings=warnings,
        dropped=dropped,
    )


def print_audit_report(res, show_compiled=False):
    status = "PASS" if res["ok"] else "FAIL"
    print(f"=== theory2lora audit [{status}] ===", flush=True)
    print(f"  Title     : {res['title']}", flush=True)
    print(f"  Mode      : {res['mode']} ({len(res['sources'])} file(s): {', '.join(res['sources'])})", flush=True)
    print(f"  Rules     : {res['n_rules']} ({len(res['rules'])} extracted clauses)  |  "
          f"Size: {res['n_chars']} chars, {res['n_words']} words (~{res['est_tokens']} tok/query overhead)", flush=True)
    print(f"  Spec Hash : {res['spec_hash']}", flush=True)
    if res["dropped"]:
        print(f"  Repaired  : dropped {len(res['dropped'])} flawed claim(s):", flush=True)
        for cid, why in res["dropped"].items():
            print(f"    - {cid}: {why}", flush=True)
    if res["errors"]:
        print(f"  Errors ({len(res['errors'])}):", flush=True)
        for e in res["errors"]:
            print(f"    ! {e}", flush=True)
    if res["warnings"]:
        print(f"  Warnings ({len(res['warnings'])}):", flush=True)
        for w in res["warnings"]:
            print(f"    ~ {w}", flush=True)
    if show_compiled:
        print("\n--- Compiled Spec Text ---", flush=True)
        print(res["spec_text"], flush=True)
        print("--------------------------", flush=True)


# ============================================================================ 2. Prompts, Parsing & Scoring

def make_student_system_prompt(title, task_mode="policy"):
    """Constant ~40-token system prompt used by Distilled-LoRA and Base-NoSpec (0 spec tokens!)."""
    if task_mode == "coach":
        return (
            f"You are a sharp, practical advisor grounded in {title}. "
            "Apply these principles directly to concrete engineering, team, and AI-work situations "
            "in 2-3 clear sentences explaining what to do (or avoid) and why. Never cite rule numbers. "
            "Only say a topic is outside this framework if it is completely unrelated to work/engineering "
            "(such as HR payroll, laptops, or legal contracts)."
        )
    return (
        f"You are a concise specialist for {title}. "
        "Answer ONLY what was asked in 1-2 direct sentences with exact rules, principles, or exceptions — "
        "do not append unrelated rules from other parts of the specification. "
        "If the specification does not cover the question, state clearly that it does not specify it."
    )


def make_incontext_system_prompt(title, spec_text, task_mode="policy"):
    """In-context system prompt used by Teacher and Base-InContext (pays full spec token cost)."""
    if task_mode == "coach":
        return (
            f"{make_student_system_prompt(title, task_mode='coach')}\n\n"
            "Important: Translate everyday situations (e.g., junior devs, checklists, PR reviews, QA backlogs, "
            "AI coding agents, messy prompts, refactors, burnout, speculative features) into the underlying "
            "principles below — NEVER refuse a real work or engineering dilemma just because it uses concrete "
            "everyday terms instead of the exact wording below.\n\n"
            f"Principles:\n{spec_text.strip()}"
        )
    return (
        f"{make_student_system_prompt(title, task_mode='policy')}\n\n"
        f"Specification:\n{spec_text.strip()}"
    )


def is_refusal_answer(text):
    """Detect legalistic refusal / abstention phrasing."""
    low = text.lower()
    return any(p in low for p in (
        "does not specify", "not specified", "does not cover", "outside this framework",
        "not covered by", "cannot determine from the specification", "silent on",
    ))


def render_chat(tok, system_prompt, user_prompt, add_generation_prompt=True):
    msgs = [
        dict(role="system", content=system_prompt),
        dict(role="user", content=user_prompt),
    ]
    if hasattr(tok, "apply_chat_template"):
        try:
            return tok.apply_chat_template(
                msgs, tokenize=False, add_generation_prompt=add_generation_prompt, enable_thinking=False
            )
        except TypeError:
            return tok.apply_chat_template(
                msgs, tokenize=False, add_generation_prompt=add_generation_prompt
            )
    return f"System: {system_prompt}\nUser: {user_prompt}\nAssistant:"


def strip_think(text):
    t = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    return t.strip()


def extract_queries_from_text(text):
    """Robustly parse a JSON list of question strings (or numbered/bulleted fallback) from LLM output."""
    cleaned = strip_think(text)
    fence = re.search(r"```(?:json)?\s*(.*?)```", cleaned, flags=re.DOTALL)
    if fence:
        cleaned = fence.group(1).strip()

    lbr = cleaned.find("[")
    rbr = cleaned.rfind("]")
    if lbr != -1 and rbr > lbr:
        blob = cleaned[lbr:rbr + 1]
        try:
            arr = json.loads(blob)
            if isinstance(arr, list):
                out = []
                for item in arr:
                    if isinstance(item, str) and len(item.strip()) >= 8:
                        out.append(item.strip())
                    elif isinstance(item, dict):
                        q = item.get("question") or item.get("q") or item.get("query") or ""
                        if isinstance(q, str) and len(q.strip()) >= 8:
                            out.append(q.strip())
                if out:
                    return out
        except json.JSONDecodeError:
            pass

    out = []
    for line in cleaned.splitlines():
        s = re.sub(r'^\s*(?:[-*•]|\d+[.)])\s*', "", line).strip().strip('",')
        if len(s) >= 12 and ("?" in s or re.match(r"^(can|may|does|do|is|are|what|when|how|who|if|should|must|will)\b", s, re.I)):
            out.append(s)
    return out


def _norm_tokens(text):
    return re.findall(r"[a-z0-9]+(?:\.[0-9]+)?%?", text.lower())


def jaccard_sim(a, b):
    sa, sb = set(_norm_tokens(a)), set(_norm_tokens(b))
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def token_f1(pred, ref):
    p_toks = _norm_tokens(pred)
    r_toks = _norm_tokens(ref)
    if not p_toks or not r_toks:
        return 0.0
    pc = collections.Counter(p_toks)
    rc = collections.Counter(r_toks)
    overlap = sum((pc & rc).values())
    if overlap == 0:
        return 0.0
    prec = overlap / len(p_toks)
    rec = overlap / len(r_toks)
    return 2 * prec * rec / (prec + rec)


def parse_judge_verdict(text):
    cleaned = strip_think(text)
    m = re.search(r"\b(CORRECT|PARTIAL|WRONG)\b", cleaned, flags=re.IGNORECASE)
    verdict = m.group(1).upper() if m else "WRONG"
    score = 1.0 if verdict == "CORRECT" else (0.5 if verdict == "PARTIAL" else 0.0)
    reason = re.sub(r"\s+", " ", cleaned).strip()[:220]
    return verdict, score, reason


def peft_key_for_lora(lora_name, side):
    li, pname, proj = lora_name.split(".")
    return f"base_model.model.model.layers.{li}.{pname}.{proj}.lora_{side}.weight"


def model_slug(model_name):
    return re.sub(r"[^a-z0-9]+", "_", model_name.split("/")[-1].lower()).strip("_")


# ============================================================================ 3. Batched Synthesis, Answers & Judge

def generate_batch(model, tok, prompts, max_new_tokens=140, batch_size=16,
                   do_sample=False, temperature=0.7, top_p=0.9, device="cuda"):
    import torch
    model.eval()
    prev_pad_side = tok.padding_side
    tok.padding_side = "left"
    order = sorted(range(len(prompts)), key=lambda i: len(prompts[i]))
    outputs = [""] * len(prompts)
    try:
        with torch.no_grad():
            for i in range(0, len(order), batch_size):
                idxs = order[i:i + batch_size]
                bp = [prompts[j] for j in idxs]
                enc = tok(bp, return_tensors="pt", padding=True, truncation=True, max_length=4096)
                enc = {k: v.to(device) for k, v in enc.items()}
                gen_kw = dict(
                    max_new_tokens=max_new_tokens,
                    do_sample=do_sample,
                    pad_token_id=tok.pad_token_id,
                    eos_token_id=tok.eos_token_id,
                )
                if do_sample:
                    gen_kw.update(temperature=temperature, top_p=top_p)
                out = model.generate(**enc, **gen_kw)
                in_len = enc["input_ids"].shape[1]
                for j, row in zip(idxs, out):
                    txt = tok.decode(row[in_len:], skip_special_tokens=True)
                    outputs[j] = strip_think(txt)
    finally:
        tok.padding_side = prev_pad_side
    return outputs


def _category_counts(total, task_mode="policy"):
    if task_mode == "coach":
        n_lookup = max(2, int(round(total * 0.25)))
        n_scenario = max(2, int(round(total * 0.35)))
        n_exception = max(2, int(round(total * 0.30)))
        n_abstain = max(2, total - n_lookup - n_scenario - n_exception)
        return dict(lookup=n_lookup, scenario=n_scenario, exception=n_exception, abstain=n_abstain)
    n_lookup = max(2, int(round(total * 0.25)))
    n_scenario = max(2, int(round(total * 0.30)))
    n_exception = max(2, int(round(total * 0.29)))
    n_abstain = max(2, total - n_lookup - n_scenario - n_exception)
    return dict(lookup=n_lookup, scenario=n_scenario, exception=n_exception, abstain=n_abstain)


def build_synthesis_plan(title, spec_text, rules, counts, split_name, seed=0, task_mode="policy"):
    """Build a diverse batch of per-rule, contrastive-pair, scenario, and abstain prompt jobs.

    Shuffles rules across ALL shards and splits test calls into small slices so no shard is ever starved!
    """
    rnd = random.Random(seed)
    pool_rules = list(rules)
    rnd.shuffle(pool_rules)
    n_r = max(1, len(pool_rules))
    jobs = []

    def rule_slice(k, width=2):
        if not pool_rules:
            return "(focus on a distinct aspect of the specification)"
        picked = [pool_rules[(k + j) % n_r] for j in range(min(width, n_r))]
        return "\n".join(f"  - {r}" for r in picked)

    def contrastive_pair(k):
        if len(pool_rules) < 2:
            return rule_slice(k, 1)
        r1 = pool_rules[k % n_r]
        r2 = pool_rules[(k + max(2, n_r // 3) + (k // n_r)) % n_r]
        if r1 == r2:
            r2 = pool_rules[(k + 1) % n_r]
        return f"  - Principle A: {r1}\n  - Principle B: {r2}"

    # Smaller per-call chunks on test guarantee coverage across ALL shards (never starved on k=0!)
    per_call = 14 if split_name != "test" else 5

    # 1. lookup
    n_calls_lookup = max(1, math.ceil(counts["lookup"] * 1.45 / per_call))
    for k in range(n_calls_lookup):
        focus = rule_slice(k * 2, width=3)
        if task_mode == "coach":
            angle = (
                "Write direct, natural engineering/philosophy questions asking what these principles mean, "
                "why they matter, or how two related ideas differ. NEVER cite 'Rule 1'/'Rule 2' or ask "
                "'what does the specification say?':\n"
                f"{focus if k % 3 != 2 else contrastive_pair(k)}"
            )
        elif k % 3 == 2 and len(pool_rules) >= 2:
            angle = (
                "Write direct factual lookup and 'difference between X and Y' comparison questions "
                "that prevent confusing numbers, durations, or thresholds across these two rules:\n"
                f"{contrastive_pair(k)}"
            )
        else:
            angle = (
                "Write varied direct factual lookup questions asking for exact thresholds, durations, "
                "approval counts, roles, or conditions specifically testing these rules:\n"
                f"{focus}"
            )
        jobs.append(("lookup", angle, per_call))

    # 2. scenario
    n_calls_scen = max(1, math.ceil(counts["scenario"] * 1.45 / per_call))
    for k in range(n_calls_scen):
        focus = rule_slice(k * 3 + 1, width=3)
        if task_mode == "coach":
            angle = (
                "Write realistic, everyday software engineering, team, and AI-agent workplace dilemmas using "
                "natural everyday terms (junior devs, PR reviews, CI pipelines, QA backlogs, AI coding agents, "
                "messy prompts, refactors, sprint deadlines, burnout, solo projects) asking what the team or "
                "author should do. NEVER use literal AST jargon or 'Rule N':\n"
                f"{focus}"
            )
        else:
            angle = (
                "Write realistic, concrete operational scenarios with varied fictional service/database names, "
                "days/times, traffic numbers, table sizes, or incident levels asking whether an action is allowed "
                "or what exact steps are mandatory. Focus on applying these rules (including combining two rules):\n"
                f"{focus}"
            )
        jobs.append(("scenario", angle, per_call))

    # 3. exception
    n_calls_exc = max(1, math.ceil(counts["exception"] * 1.5 / per_call))
    for k in range(n_calls_exc):
        pair = contrastive_pair(k * 2)
        if task_mode == "coach":
            angle = (
                "Write tempting anti-pattern / corporate-habit traps where conventional wisdom clashes with "
                "these principles (e.g., manager writing checklists for juniors, pushing tickets to keep QA "
                "at 100% utilization, blaming an AI agent instead of fixing its context/tooling, speeding up "
                "a non-bottleneck, building speculative AI features nobody requested, adding process gates "
                "out of fear rather than an earned mistake, rushing a decision, or letting a 'successful' "
                "project drain its author). Ask whether the tempting action is a good idea — NEVER cite 'Rule N':\n"
                f"{pair}"
            )
        else:
            angle = (
                "Write adversarial edge-case, boundary-value, and override-trap questions that explicitly test:\n"
                "  (a) exact numeric boundaries (just below, at, and just above thresholds),\n"
                "  (b) overrides vs never-waived hard prohibitions,\n"
                "  (c) tempting misconceptions that mix up numbers or conditions between these rules:\n"
                f"{pair}"
            )
        jobs.append(("exception", angle, per_call))

    # 4. abstain
    n_calls_abs = max(1, math.ceil(counts["abstain"] * 1.45 / per_call))
    topics = list(ABSTAIN_TOPICS)
    rnd.shuffle(topics)
    for k in range(n_calls_abs):
        topic = topics[k % len(topics)]
        angle = (
            f"Write plausible-sounding questions strictly about {topic}, which are completely unrelated to "
            f"'{title}' so a faithful assistant must clearly state this framework does not cover them."
        )
        jobs.append(("abstain", angle, per_call))

    prompt_jobs = []
    for idx, (cat, angle, ask_n) in enumerate(jobs):
        user_p = (
            f"Reference ({title}):\n{spec_text}\n\n"
            f"Task ({split_name} split, shard {idx + 1}): Generate {ask_n} distinct, self-contained user questions "
            f"for the '{cat}' category.\n"
            f"{angle}\n\n"
            "Vary phrasing, roles, and contexts widely. "
            f"Output strictly a JSON array of {ask_n} question strings — no commentary, no answers."
        )
        prompt_jobs.append((cat, user_p))
    return prompt_jobs


def synthesize_queries_batched(teacher_lm, teacher_tok, title, spec_text, rules, n_total, split_name,
                               exclude_questions=(), max_jaccard=0.60, synth_batch=8, seed=0,
                               task_mode="policy", device="cuda"):
    """Parallel batched query synthesis with full-shard coverage."""
    import torch
    torch.manual_seed(seed)
    counts = _category_counts(n_total, task_mode=task_mode)
    existing = list(exclude_questions)
    collected = {c: [] for c in CATEGORIES}
    sys_p = (
        "You generate realistic, diverse, non-repetitive user questions to test deep practical mastery. "
        "Return ONLY a valid JSON array of question strings — no commentary, no answers."
    )

    for round_i in range(3):
        rem = {c: counts[c] - len(collected[c]) for c in CATEGORIES if len(collected[c]) < counts[c]}
        if not rem:
            break
        sub_counts = {c: rem.get(c, 0) for c in CATEGORIES}
        all_jobs = build_synthesis_plan(
            title, spec_text, rules, sub_counts, split_name, seed=seed + round_i * 97, task_mode=task_mode
        )
        jobs = [(c, up) for (c, up) in all_jobs if sub_counts.get(c, 0) > 0]
        prompts = [render_chat(teacher_tok, sys_p, up, add_generation_prompt=True) for _, up in jobs]
        raws = generate_batch(
            teacher_lm, teacher_tok, prompts,
            max_new_tokens=900, batch_size=synth_batch,
            do_sample=True, temperature=0.75 + 0.08 * round_i, top_p=0.92, device=device,
        )
        for (cat, _), raw in zip(jobs, raws):
            if len(collected[cat]) >= counts[cat]:
                continue
            for q in extract_queries_from_text(raw):
                q_clean = re.sub(r"\s+", " ", q).strip()
                if len(q_clean) < 12:
                    continue
                if task_mode == "coach" and re.search(r"\bRule\s+\d+\b", q_clean):
                    continue
                if any(jaccard_sim(q_clean, prev) > max_jaccard for prev in existing):
                    continue
                existing.append(q_clean)
                collected[cat].append(dict(category=cat, question=q_clean))
                if len(collected[cat]) >= counts[cat]:
                    break

    items = []
    for cat in CATEGORIES:
        print(f"  [synth:{split_name}] {cat:10s}: {len(collected[cat])}/{counts[cat]} queries", flush=True)
        items.extend(collected[cat])
    return items


def generate_teacher_answers(teacher_lm, teacher_tok, title, spec_text, items,
                             max_new_tokens=140, batch_size=16, task_mode="policy", device="cuda"):
    sys_p = make_incontext_system_prompt(title, spec_text, task_mode=task_mode)
    prompts = [render_chat(teacher_tok, sys_p, it["question"], add_generation_prompt=True) for it in items]
    answers = generate_batch(
        teacher_lm, teacher_tok, prompts,
        max_new_tokens=max_new_tokens, batch_size=batch_size, do_sample=False, device=device,
    )
    out = []
    dropped_refusals = 0
    for it, ans in zip(items, answers):
        # Data hygiene in coach mode: never let accidental teacher refusals pollute non-abstain splits
        if task_mode == "coach" and it["category"] != "abstain" and is_refusal_answer(ans):
            dropped_refusals += 1
            continue
        rec = dict(it)
        rec["answer"] = ans
        out.append(rec)
    if dropped_refusals:
        print(f"  [hygiene] filtered {dropped_refusals} accidental teacher refusal(s) from non-abstain items", flush=True)
    return out


def judge_predictions(judge_lm, judge_tok, title, spec_text, items, preds_by_model,
                      batch_size=16, task_mode="policy", device="cuda"):
    """Strict Qwen3.5-9B rubric grading: CORRECT (1.0), PARTIAL (0.5), WRONG (0.0)."""
    if task_mode == "coach":
        sys_p = (
            "You are a strict Lean/engineering principles grader. Given the reference Principles, a Question, "
            "a Reference Answer, and a Candidate Answer, grade the Candidate Answer on substantive alignment:\n"
            "- CORRECT: Gives the right recommendation (what to do / avoid / abstain) AND sound reasoning "
            "grounded in the relevant principle(s). Do NOT penalize wording differences or missing rule numbers.\n"
            "- PARTIAL: Right general direction but misses the key causal reason or mixes in a minor inaccuracy.\n"
            "- WRONG: Gives opposite/anti-Lean advice, refuses to answer a real engineering dilemma by claiming "
            "the framework does not specify it, or hallucinates an answer to an out-of-scope abstain question.\n"
            "Respond on ONE line starting with CORRECT, PARTIAL, or WRONG followed by a short reason."
        )
    else:
        sys_p = (
            "You are a strict technical policy grader. Given the official Specification, a Question, "
            "a Reference Answer, and a Candidate Answer, grade the Candidate Answer strictly:\n"
            "- CORRECT: Matches the specification's decision (allow/forbid/abstain) AND all key numbers, "
            "conditions, or exceptions relevant to the question, with no false contradictions.\n"
            "- PARTIAL: Gets the main decision right but misses an important condition/number, or gives "
            "partially correct details.\n"
            "- WRONG: Wrong decision (allows a prohibited action or vice versa), fails a hard exception, "
            "invents wrong numbers/rules, or hallucinates a rule when it should abstain.\n"
            "Respond on ONE line starting with CORRECT, PARTIAL, or WRONG followed by a short reason."
        )
    jobs = []
    prompts = []
    for mname, preds in preds_by_model.items():
        for idx, (it, cand) in enumerate(zip(items, preds)):
            user_p = (
                f"Specification ({title}):\n{spec_text}\n\n"
                f"Category: {it['category']}\n"
                f"Question: {it['question']}\n"
                f"Reference Answer: {it['answer']}\n"
                f"Candidate Answer: {cand}\n\n"
                "Verdict (CORRECT / PARTIAL / WRONG) and brief reason:"
            )
            jobs.append((mname, idx))
            prompts.append(render_chat(judge_tok, sys_p, user_p, add_generation_prompt=True))

    raw_out = generate_batch(
        judge_lm, judge_tok, prompts, max_new_tokens=64, batch_size=batch_size, do_sample=False, device=device
    )
    graded = {mname: [None] * len(items) for mname in preds_by_model}
    for (mname, idx), txt in zip(jobs, raw_out):
        verdict, score, reason = parse_judge_verdict(txt)
        graded[mname][idx] = dict(verdict=verdict, score=score, reason=reason)
    return graded


# ============================================================================ 4. LoRA Training, Val Selection & DAgger

def _load_student_base(model_name, device="cuda", dtype_str="auto", local_only=False):
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    tok = AutoTokenizer.from_pretrained(model_name, local_files_only=local_only)
    if tok.pad_token_id is None:
        tok.pad_token = tok.eos_token
    if dtype_str == "auto":
        dtype = torch.bfloat16 if device != "cpu" else torch.float32
    elif dtype_str == "bf16":
        dtype = torch.bfloat16
    else:
        dtype = torch.float32
    lm = AutoModelForCausalLM.from_pretrained(
        model_name, dtype=dtype, local_files_only=local_only
    ).to(device)
    return tok, lm


def _snapshot_lora(lora):
    return {k: (m.A.detach().cpu().clone(), m.B.detach().cpu().clone()) for k, m in lora.items()}


def _restore_lora(lora, snap):
    import torch
    with torch.no_grad():
        for k, (A, B) in snap.items():
            lora[k].A.copy_(A.to(lora[k].A.device))
            lora[k].B.copy_(B.to(lora[k].B.device))


def _encode_qa_pairs(tok, system_prompt, qa_items, max_len=512):
    encoded = []
    eos = tok.eos_token_id
    for item in qa_items:
        p_txt = render_chat(tok, system_prompt, item["question"], add_generation_prompt=True)
        p_ids = tok.encode(p_txt, add_special_tokens=False)
        a_ids = tok.encode(item["answer"].strip(), add_special_tokens=False) + [eos]
        ids = (p_ids + a_ids)[:max_len]
        lbl = ([-100] * len(p_ids) + a_ids)[:max_len]
        if any(x != -100 for x in lbl):
            encoded.append((ids, lbl))
    return encoded


def _eval_sft_loss(lm, encoded_val, pad_id, batch_size=8, device="cuda"):
    import torch
    import torch.nn.functional as F
    if not encoded_val:
        return 0.0
    lm.eval()
    tot_loss = 0.0
    tot_toks = 0
    with torch.no_grad():
        for i in range(0, len(encoded_val), batch_size):
            batch = encoded_val[i:i + batch_size]
            mlen = max(len(x[0]) for x in batch)
            inp = torch.full((len(batch), mlen), pad_id, dtype=torch.long, device=device)
            att = torch.zeros((len(batch), mlen), dtype=torch.long, device=device)
            lbl = torch.full((len(batch), mlen), -100, dtype=torch.long, device=device)
            for bi, (ids, lb) in enumerate(batch):
                L = len(ids)
                inp[bi, :L] = torch.tensor(ids, dtype=torch.long, device=device)
                att[bi, :L] = 1
                lbl[bi, :L] = torch.tensor(lb, dtype=torch.long, device=device)
            logits = lm(input_ids=inp, attention_mask=att).logits
            shift_logits = logits[:, :-1, :].float()
            shift_labels = lbl[:, 1:]
            mask = (shift_labels != -100)
            n_t = int(mask.sum().item())
            if n_t > 0:
                loss = F.cross_entropy(
                    shift_logits.reshape(-1, shift_logits.size(-1)),
                    shift_labels.reshape(-1),
                    ignore_index=-100,
                    reduction="sum",
                )
                tot_loss += float(loss.item())
                tot_toks += n_t
    return tot_loss / max(1, tot_toks)


def _run_sft_epochs(lm, lora, encoded_tr, encoded_val, pad_id, epochs=3, batch_size=8,
                    lr=1.5e-4, label_smoothing=0.05, seed=0, tag="R1", device="cuda"):
    """Run LoRA SFT epochs with label smoothing and val-loss best-checkpoint selection."""
    import torch
    import torch.nn.functional as F
    torch.manual_seed(seed)
    rnd = random.Random(seed)
    params = [p for m in lora.values() for p in (m.A, m.B)]
    opt = torch.optim.AdamW(params, lr=lr, weight_decay=0.02)
    n = len(encoded_tr)
    tot_steps = epochs * math.ceil(n / batch_size)
    warmup = max(4, int(tot_steps * 0.1))

    best_val = _eval_sft_loss(lm, encoded_val, pad_id, batch_size=batch_size, device=device) if encoded_val else float("inf")
    best_snap = _snapshot_lora(lora)
    best_ep = 0
    step = 0
    t0 = time.time()
    history = []

    for ep in range(1, epochs + 1):
        lm.train()
        order = list(range(n))
        rnd.shuffle(order)
        ep_loss = 0.0
        ep_batches = 0
        for i in range(0, n, batch_size):
            batch = [encoded_tr[j] for j in order[i:i + batch_size]]
            mlen = max(len(x[0]) for x in batch)
            inp = torch.full((len(batch), mlen), pad_id, dtype=torch.long, device=device)
            att = torch.zeros((len(batch), mlen), dtype=torch.long, device=device)
            lbl = torch.full((len(batch), mlen), -100, dtype=torch.long, device=device)
            for bi, (ids, lb) in enumerate(batch):
                L = len(ids)
                inp[bi, :L] = torch.tensor(ids, dtype=torch.long, device=device)
                att[bi, :L] = 1
                lbl[bi, :L] = torch.tensor(lb, dtype=torch.long, device=device)

            logits = lm(input_ids=inp, attention_mask=att).logits
            shift_logits = logits[:, :-1, :].float()
            shift_labels = lbl[:, 1:]
            loss = F.cross_entropy(
                shift_logits.reshape(-1, shift_logits.size(-1)),
                shift_labels.reshape(-1),
                ignore_index=-100,
                label_smoothing=label_smoothing,
            )
            step += 1
            if step <= warmup:
                lr_scale = step / float(warmup)
            else:
                prog = (step - warmup) / float(max(1, tot_steps - warmup))
                lr_scale = 0.5 * (1.0 + math.cos(math.pi * prog))
            for g in opt.param_groups:
                g["lr"] = lr * max(0.05, lr_scale)
            opt.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(params, 1.0)
            opt.step()
            ep_loss += float(loss.item())
            ep_batches += 1

        tr_l = ep_loss / max(1, ep_batches)
        val_l = _eval_sft_loss(lm, encoded_val, pad_id, batch_size=batch_size, device=device) if encoded_val else tr_l
        star = ""
        if val_l < best_val:
            best_val = val_l
            best_snap = _snapshot_lora(lora)
            best_ep = ep
            star = " *"
        history.append(dict(epoch=ep, train_loss=round(tr_l, 4), val_loss=round(val_l, 4)))
        print(f"  [{tag}] epoch {ep}/{epochs}  train_loss={tr_l:.4f}  val_loss={val_l:.4f}{star}  ({time.time() - t0:.1f}s)", flush=True)

    _restore_lora(lora, best_snap)
    lm.eval()
    return dict(best_epoch=best_ep, best_val_loss=round(best_val, 4), history=history)


def _add_lora(model, r=16, alpha=32.0):
    """Wrap attention and MLP linear layers with low-rank LoRA adapters (fp32 A/B, zero-init B)."""
    import torch
    import torch.nn as nn

    class _LoRA(nn.Module):
        def __init__(self, base):
            super().__init__()
            self.base, self.scale = base, alpha / r
            dev = base.weight.device
            self.A = nn.Parameter(torch.empty(r, base.in_features, device=dev))
            self.B = nn.Parameter(torch.empty(base.out_features, r, device=dev))
            with torch.no_grad():
                self.A.normal_().div_(math.sqrt(base.in_features))
                self.B.zero_()

        def forward(self, x):
            return self.base(x) + (x @ self.A.t().to(x.dtype)) @ self.B.t().to(x.dtype) * self.scale

    out = {}
    for li, layer in enumerate(model.model.layers):
        for pname in ("self_attn", "mlp"):
            parent = getattr(layer, pname)
            for n, ch in list(parent.named_children()):
                if isinstance(ch, nn.Linear):
                    lo = _LoRA(ch)
                    setattr(parent, n, lo)
                    out[f"{li}.{pname}.{n}"] = lo
    return out


def train_lora_sft(student_name, system_prompt, qa_train, qa_val=(), epochs=4, batch_size=8,
                   lr=1.5e-4, label_smoothing=0.05, max_len=512, seed=0, device="cuda"):
    tok, lm = _load_student_base(student_name, device=device, dtype_str="auto")
    for p in lm.parameters():
        p.requires_grad_(False)
    lora = _add_lora(lm)
    enc_tr = _encode_qa_pairs(tok, system_prompt, qa_train, max_len=max_len)
    enc_va = _encode_qa_pairs(tok, system_prompt, qa_val, max_len=max_len)
    info = _run_sft_epochs(
        lm, lora, enc_tr, enc_va, tok.pad_token_id,
        epochs=epochs, batch_size=batch_size, lr=lr, label_smoothing=label_smoothing,
        seed=seed, tag=f"R1:{model_slug(student_name)}", device=device,
    )
    return tok, lm, lora, info


def save_adapter_bundle(out_dir, lora, meta, export_peft=True):
    import torch
    os.makedirs(out_dir, exist_ok=True)
    lora_state = {
        k: {"A": m.A.detach().to(torch.bfloat16).cpu(), "B": m.B.detach().to(torch.bfloat16).cpu()}
        for k, m in lora.items()
    }
    first_m = next(iter(lora.values()))
    r = int(first_m.A.shape[0])
    alpha = float(first_m.scale * r)
    adapter_path = os.path.join(out_dir, "adapter.pt")
    torch.save(dict(r=r, alpha=alpha, weights=lora_state), adapter_path)
    adapter_mb = os.path.getsize(adapter_path) / (1024 * 1024)
    meta["lora"] = dict(r=r, alpha=alpha, n_modules=len(lora), size_mb=round(adapter_mb, 2))

    if export_peft:
        peft_dir = os.path.join(out_dir, "peft")
        os.makedirs(peft_dir, exist_ok=True)
        target_modules = sorted({k.split(".")[-1] for k in lora})
        cfg = dict(
            peft_type="LORA",
            task_type="CAUSAL_LM",
            base_model_name_or_path=meta["student_model"],
            r=r,
            lora_alpha=int(round(alpha)),
            lora_dropout=0.0,
            bias="none",
            target_modules=target_modules,
            inference_mode=True,
        )
        with open(os.path.join(peft_dir, "adapter_config.json"), "w") as f:
            json.dump(cfg, f, indent=2)
        peft_tensors = {}
        for k, m in lora.items():
            peft_tensors[peft_key_for_lora(k, "A")] = m.A.detach().to(torch.bfloat16).cpu().contiguous()
            peft_tensors[peft_key_for_lora(k, "B")] = m.B.detach().to(torch.bfloat16).cpu().contiguous()
        try:
            from safetensors.torch import save_file
            save_file(peft_tensors, os.path.join(peft_dir, "adapter_model.safetensors"))
            meta["peft_format"] = "safetensors"
        except Exception:
            torch.save(peft_tensors, os.path.join(peft_dir, "adapter_model.bin"))
            meta["peft_format"] = "pytorch_bin"

    with open(os.path.join(out_dir, "meta.json"), "w") as f:
        json.dump(meta, f, indent=2)
    return adapter_path, adapter_mb


def merge_adapter_into_model(lm, adapter_path):
    """Merge adapter.pt LoRA weights directly into base nn.Linear weights (0 inference overhead!)."""
    import torch
    ckpt = torch.load(adapter_path, map_location="cpu", weights_only=True)
    r = ckpt["r"]
    scale = float(ckpt["alpha"]) / float(r)
    weights = ckpt["weights"]
    merged = 0
    with torch.no_grad():
        for k, ab in weights.items():
            li_s, pname, proj = k.split(".")
            lin = getattr(getattr(lm.model.layers[int(li_s)], pname), proj)
            A = ab["A"].to(device=lin.weight.device, dtype=torch.float32)
            B = ab["B"].to(device=lin.weight.device, dtype=torch.float32)
            delta = (B @ A) * scale
            lin.weight.add_(delta.to(lin.weight.dtype))
            merged += 1
    return merged


# ============================================================================ 5. Build Command (v2 Multi-Student)

def summarize_eval(test_items, preds_by_model, graded_by_model):
    summary = {}
    for mname, preds in preds_by_model.items():
        grades = graded_by_model[mname]
        by_cat = collections.defaultdict(list)
        all_s, all_c, all_f1 = [], [], []
        for it, pred, gr in zip(test_items, preds, grades):
            f1 = token_f1(pred, it["answer"])
            sc = gr["score"]
            corr = 1.0 if gr["verdict"] == "CORRECT" else 0.0
            by_cat[it["category"]].append((sc, corr, f1))
            all_s.append(sc)
            all_c.append(corr)
            all_f1.append(f1)
        rec = dict(
            rubric=round(sum(all_s) / max(1, len(all_s)), 4),
            strict_correct=round(sum(all_c) / max(1, len(all_c)), 4),
            token_f1=round(sum(all_f1) / max(1, len(all_f1)), 4),
            by_cat={},
        )
        for cat in CATEGORIES:
            rows = by_cat.get(cat, [])
            if rows:
                rec["by_cat"][cat] = dict(
                    n=len(rows),
                    rubric=round(sum(x[0] for x in rows) / len(rows), 4),
                    strict_correct=round(sum(x[1] for x in rows) / len(rows), 4),
                    token_f1=round(sum(x[2] for x in rows) / len(rows), 4),
                )
        summary[mname] = rec
    return summary


def _partition_pool(pool, n_train, n_val, n_probe, seed=0):
    """Stratified split of synthesized pool into disjoint train / val / probe splits."""
    rnd = random.Random(seed)
    by_cat = collections.defaultdict(list)
    for it in pool:
        by_cat[it["category"]].append(it)
    tot = max(1, n_train + n_val + n_probe)
    tr, va, pr = [], [], []
    for cat in CATEGORIES:
        rows = list(by_cat[cat])
        rnd.shuffle(rows)
        nv = max(1, int(round(len(rows) * (n_val / tot)))) if n_val > 0 else 0
        np_ = max(1, int(round(len(rows) * (n_probe / tot)))) if n_probe > 0 else 0
        va.extend(rows[:nv])
        pr.extend(rows[nv:nv + np_])
        tr.extend(rows[nv + np_:])
    rnd.shuffle(tr)
    rnd.shuffle(va)
    rnd.shuffle(pr)
    return tr, va, pr


def _save_jsonl(path, rows):
    with open(path, "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def _load_jsonl(path):
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


def cmd_build(a):
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    t_start = time.time()
    audit = audit_specs(a.spec, auto_repair=a.auto_repair, lenient=a.lenient, title_override=a.title)
    print_audit_report(audit, show_compiled=(audit["mode"] == "thought"))
    if not audit["ok"] and not a.force:
        print("ABORTING build: spec failed audit. Fix errors, pass --auto_repair, or --force.", flush=True)
        sys.exit(1)

    students = list(a.students) if a.students else [a.student]
    os.makedirs(a.out, exist_ok=True)
    title = audit["title"]
    spec_text = audit["spec_text"]
    task_mode = a.mode
    sys_nospec = make_student_system_prompt(title, task_mode=task_mode)
    sys_inspec = make_incontext_system_prompt(title, spec_text, task_mode=task_mode)

    # Exact token overhead measurement with first student tokenizer
    st_tok_only = AutoTokenizer.from_pretrained(students[0])
    base_sys_toks = len(st_tok_only.encode(sys_nospec, add_special_tokens=False))
    full_sys_toks = len(st_tok_only.encode(sys_inspec, add_special_tokens=False))
    spec_tokens_saved = full_sys_toks - base_sys_toks
    print(f"\n[Tokens] Mode: {task_mode}  |  Base system prompt: {base_sys_toks} tok  |  With spec: {full_sys_toks} tok  "
          f"|  Saved per query: {spec_tokens_saved} tok", flush=True)
    print(f"[Students] {', '.join(students)}", flush=True)

    # --- Stage 2: Batched Teacher Synthesis (or reuse cached splits) ---
    t_tok = AutoTokenizer.from_pretrained(a.teacher)
    if t_tok.pad_token_id is None:
        t_tok.pad_token = t_tok.eos_token

    if a.reuse_data:
        print(f"\n=== Stage 2: Reusing Q&A splits from {a.reuse_data} ===", flush=True)
        qa_train = _load_jsonl(os.path.join(a.reuse_data, "qa_train.jsonl"))
        qa_val = _load_jsonl(os.path.join(a.reuse_data, "qa_val.jsonl"))
        qa_probe = _load_jsonl(os.path.join(a.reuse_data, "qa_probe.jsonl"))
        qa_test = _load_jsonl(os.path.join(a.reuse_data, "qa_test.jsonl"))
    else:
        print(f"\n=== Stage 2: Batched Q&A synthesis with teacher ({a.teacher}, synth_batch={a.synth_batch}, mode={task_mode}) ===", flush=True)
        t_lm = AutoModelForCausalLM.from_pretrained(a.teacher, dtype=torch.bfloat16).to(a.device)
        pool_target = a.n_train + a.n_val + a.n_probe
        pool_qs = synthesize_queries_batched(
            t_lm, t_tok, title, spec_text, audit["rules"],
            n_total=pool_target, split_name="pool", max_jaccard=0.60,
            synth_batch=a.synth_batch, seed=a.seed, task_mode=task_mode, device=a.device,
        )
        test_qs = synthesize_queries_batched(
            t_lm, t_tok, title, spec_text, audit["rules"],
            n_total=a.n_test, split_name="test",
            exclude_questions=[x["question"] for x in pool_qs], max_jaccard=0.55,
            synth_batch=a.synth_batch, seed=a.seed + 777, task_mode=task_mode, device=a.device,
        )
        print(f"  Generating grounded teacher answers ({len(pool_qs)} pool + {len(test_qs)} test, "
              f"batch={a.gen_batch})...", flush=True)
        qa_pool = generate_teacher_answers(
            t_lm, t_tok, title, spec_text, pool_qs, max_new_tokens=a.max_new_tokens,
            batch_size=a.gen_batch, task_mode=task_mode, device=a.device,
        )
        qa_test = generate_teacher_answers(
            t_lm, t_tok, title, spec_text, test_qs, max_new_tokens=a.max_new_tokens,
            batch_size=a.gen_batch, task_mode=task_mode, device=a.device,
        )
        qa_train, qa_val, qa_probe = _partition_pool(qa_pool, a.n_train, a.n_val, a.n_probe, seed=a.seed)
        del t_lm
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    for fname, rows in (
        ("qa_train.jsonl", qa_train), ("qa_val.jsonl", qa_val),
        ("qa_probe.jsonl", qa_probe), ("qa_test.jsonl", qa_test),
    ):
        _save_jsonl(os.path.join(a.out, fname), rows)
    print(f"  Splits ready: train={len(qa_train)}, val={len(qa_val)}, probe={len(qa_probe)}, "
          f"test={len(qa_test)} ({time.time() - t_start:.1f}s elapsed)", flush=True)

    # --- Stage 3: For each student, run Base controls + Round-1 LoRA + probe predictions ---
    all_test_preds = {}
    probe_preds_by_student = {}
    r1_snaps = {}
    r1_infos = {}

    for st_name in students:
        slug = model_slug(st_name)
        print(f"\n=== Stage 3 [{st_name}]: Base controls + Round-1 LoRA (0 spec tokens!) ===", flush=True)
        s_tok, base_lm = _load_student_base(st_name, device=a.device, dtype_str="auto")
        tp_nospec = [render_chat(s_tok, sys_nospec, it["question"], True) for it in qa_test]
        tp_inspec = [render_chat(s_tok, sys_inspec, it["question"], True) for it in qa_test]

        all_test_preds[f"{slug}:Base-NoSpec"] = generate_batch(
            base_lm, s_tok, tp_nospec, max_new_tokens=a.max_new_tokens,
            batch_size=a.gen_batch, do_sample=False, device=a.device,
        )
        all_test_preds[f"{slug}:Base-InContext"] = generate_batch(
            base_lm, s_tok, tp_inspec, max_new_tokens=a.max_new_tokens,
            batch_size=a.gen_batch, do_sample=False, device=a.device,
        )
        del base_lm
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

        s_tok, r1_lm, lora, r1_info = train_lora_sft(
            st_name, sys_nospec, qa_train, qa_val=qa_val,
            epochs=a.epochs, batch_size=a.batch, lr=a.lr,
            label_smoothing=a.label_smoothing, seed=a.seed, device=a.device,
        )
        all_test_preds[f"{slug}:Distilled-R1"] = generate_batch(
            r1_lm, s_tok, tp_nospec, max_new_tokens=a.max_new_tokens,
            batch_size=a.gen_batch, do_sample=False, device=a.device,
        )
        if qa_probe and not a.no_dagger:
            pp_nospec = [render_chat(s_tok, sys_nospec, it["question"], True) for it in qa_probe]
            probe_preds_by_student[st_name] = generate_batch(
                r1_lm, s_tok, pp_nospec, max_new_tokens=a.max_new_tokens,
                batch_size=a.gen_batch, do_sample=False, device=a.device,
            )
        r1_snaps[st_name] = _snapshot_lora(lora)
        r1_infos[st_name] = r1_info

        # Save R1 bundle immediately (will be overwritten if R2 improves dev val loss)
        st_dir = a.out if len(students) == 1 else os.path.join(a.out, slug)
        meta_r1 = dict(
            version="theory2lora-v2",
            title=title,
            student_model=st_name,
            teacher_model=a.teacher,
            system_prompt=sys_nospec,
            spec_sources=audit["sources"],
            spec_mode=audit["mode"],
            spec_hash=audit["spec_hash"],
            spec_rules=audit["n_rules"],
            base_system_tokens=base_sys_toks,
            incontext_system_tokens=full_sys_toks,
            spec_tokens_saved_per_query=spec_tokens_saved,
            n_train=len(qa_train),
            n_val=len(qa_val),
            n_probe=len(qa_probe),
            n_test=len(qa_test),
            selected_round="R1",
            r1_train=r1_info,
        )
        save_adapter_bundle(st_dir, lora, meta_r1, export_peft=not a.no_peft)

        del r1_lm, lora
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    # --- Stage 4: On-Policy DAgger Mistake Mining & Round-2 Refinement ---
    r2_infos = {}
    if qa_probe and not a.no_dagger:
        print(f"\n=== Stage 4: On-Policy DAgger mistake mining on {len(qa_probe)} unseen probes ({a.teacher}) ===", flush=True)
        t_lm = AutoModelForCausalLM.from_pretrained(a.teacher, dtype=torch.bfloat16).to(a.device)
        probe_grades = judge_predictions(
            t_lm, t_tok, title, spec_text, qa_probe, probe_preds_by_student,
            batch_size=a.gen_batch, task_mode=task_mode, device=a.device,
        )
        del t_lm
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

        rnd_rep = random.Random(a.seed + 313)
        for st_name in students:
            slug = model_slug(st_name)
            grades = probe_grades[st_name]
            missed = [it for it, gr in zip(qa_probe, grades) if gr["verdict"] != "CORRECT"]
            probe_acc = (len(qa_probe) - len(missed)) / max(1, len(qa_probe))
            print(f"  [{slug}] probe strict_correct={probe_acc:.1%} ({len(missed)}/{len(qa_probe)} mistakes mined)", flush=True)

            if not missed:
                all_test_preds[f"{slug}:Distilled-R2"] = list(all_test_preds[f"{slug}:Distilled-R1"])
                r2_infos[st_name] = dict(skipped=True, reason="0 probe mistakes")
                continue

            # Balanced refinement set: 2x missed probes + equal replay from qa_train (anti-forgetting)
            replay_n = min(len(qa_train), max(len(missed) * 2, 120))
            replay = rnd_rep.sample(qa_train, replay_n)
            ref_items = missed * 2 + replay
            rnd_rep.shuffle(ref_items)

            s_tok, lm = _load_student_base(st_name, device=a.device, dtype_str="auto")
            for p in lm.parameters():
                p.requires_grad_(False)
            lora = _add_lora(lm)
            _restore_lora(lora, r1_snaps[st_name])

            enc_ref = _encode_qa_pairs(s_tok, sys_nospec, ref_items)
            enc_va = _encode_qa_pairs(s_tok, sys_nospec, qa_val)
            r2_info = _run_sft_epochs(
                lm, lora, enc_ref, enc_va, s_tok.pad_token_id,
                epochs=a.dagger_epochs, batch_size=a.batch, lr=a.dagger_lr,
                label_smoothing=a.label_smoothing, seed=a.seed + 55,
                tag=f"R2:{slug}", device=a.device,
            )
            r2_info["probe_strict_correct"] = round(probe_acc, 4)
            r2_info["n_missed_probes"] = len(missed)
            r2_infos[st_name] = r2_info

            tp_nospec = [render_chat(s_tok, sys_nospec, it["question"], True) for it in qa_test]
            all_test_preds[f"{slug}:Distilled-R2"] = generate_batch(
                lm, s_tok, tp_nospec, max_new_tokens=a.max_new_tokens,
                batch_size=a.gen_batch, do_sample=False, device=a.device,
            )

            # Save R2 as the default adapter bundle ONLY if R2 improved or matched dev val loss (zero test peeking!)
            st_dir = a.out if len(students) == 1 else os.path.join(a.out, slug)
            with open(os.path.join(st_dir, "meta.json")) as f:
                meta = json.load(f)
            meta["r2_train"] = r2_info
            if r2_info["best_val_loss"] <= r1_infos[st_name]["best_val_loss"] + 0.03:
                meta["selected_round"] = "R2"
                save_adapter_bundle(st_dir, lora, meta, export_peft=not a.no_peft)
                print(f"  [{slug}] saved R2 adapter (val_loss {r1_infos[st_name]['best_val_loss']:.4f} -> {r2_info['best_val_loss']:.4f})", flush=True)
            else:
                with open(os.path.join(st_dir, "meta.json"), "w") as f:
                    json.dump(meta, f, indent=2)
                print(f"  [{slug}] kept R1 adapter (R2 val_loss {r2_info['best_val_loss']:.4f} > R1 {r1_infos[st_name]['best_val_loss']:.4f})", flush=True)

            del lm, lora
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()

    # --- Stage 5: Final Strict Qwen3.5-9B Rubric Judge on ALL conditions ---
    print(f"\n=== Stage 5: Grading {len(all_test_preds)} conditions x {len(qa_test)} held-out items ({a.teacher}) ===", flush=True)
    t_lm = AutoModelForCausalLM.from_pretrained(a.teacher, dtype=torch.bfloat16).to(a.device)
    graded = judge_predictions(
        t_lm, t_tok, title, spec_text, qa_test, all_test_preds,
        batch_size=a.gen_batch, task_mode=task_mode, device=a.device,
    )
    summary = summarize_eval(qa_test, all_test_preds, graded)
    elapsed_s = round(time.time() - t_start, 1)

    # Save top-level evaluation report + update per-student meta.json
    eval_records = []
    for i, it in enumerate(qa_test):
        rec = dict(id=i, category=it["category"], question=it["question"], reference=it["answer"], models={})
        for mname in all_test_preds:
            rec["models"][mname] = dict(
                answer=all_test_preds[mname][i],
                token_f1=round(token_f1(all_test_preds[mname][i], it["answer"]), 4),
                **graded[mname][i],
            )
        eval_records.append(rec)

    top_meta = dict(
        version="theory2lora-v2",
        title=title,
        students=students,
        teacher_model=a.teacher,
        spec_sources=audit["sources"],
        spec_rules=audit["n_rules"],
        spec_tokens_saved_per_query=spec_tokens_saved,
        n_train=len(qa_train), n_val=len(qa_val), n_probe=len(qa_probe), n_test=len(qa_test),
        epochs=a.epochs, lr=a.lr, label_smoothing=a.label_smoothing,
        dagger_epochs=a.dagger_epochs, dagger_lr=a.dagger_lr,
        elapsed_s=elapsed_s,
    )
    with open(os.path.join(a.out, "eval_results.json"), "w") as f:
        json.dump(dict(meta=top_meta, summary=summary, items=eval_records), f, indent=2)

    for st_name in students:
        slug = model_slug(st_name)
        st_dir = a.out if len(students) == 1 else os.path.join(a.out, slug)
        mpath = os.path.join(st_dir, "meta.json")
        with open(mpath) as f:
            sm = json.load(f)
        sm["eval_summary"] = {k: v for k, v in summary.items() if k.startswith(f"{slug}:")}
        sm["elapsed_s"] = elapsed_s
        with open(mpath, "w") as f:
            json.dump(sm, f, indent=2)

    # Print final report table
    print("\n==================== HELD-OUT EVALUATION REPORT (v2) ====================", flush=True)
    print(f"Spec: {title} ({audit['n_rules']} rules, {spec_tokens_saved} spec tokens eliminated/query)", flush=True)
    print(f"Splits: train={len(qa_train)}, val={len(qa_val)}, probe={len(qa_probe)}, test={len(qa_test)}  |  Wall time: {elapsed_s}s\n", flush=True)
    hdr = f"{'Condition':28s} | {'SpecTok':>7s} | {'Rubric':>6s} | {'Strict':>6s} | {'TokF1':>5s} | {'lookup':>6s} | {'scenar':>6s} | {'except':>6s} | {'abst':>6s}"
    print(hdr, flush=True)
    print("-" * len(hdr), flush=True)
    for st_name in students:
        slug = model_slug(st_name)
        for suffix in ("Base-NoSpec", "Base-InContext", "Distilled-R1", "Distilled-R2"):
            key = f"{slug}:{suffix}"
            if key not in summary:
                continue
            s = summary[key]
            stoks = spec_tokens_saved if suffix == "Base-InContext" else 0
            bc = s["by_cat"]
            print(
                f"{key:28s} | {stoks:7d} | {s['rubric']:6.1%} | {s['strict_correct']:6.1%} | {s['token_f1']:5.3f} | "
                f"{bc.get('lookup', {}).get('rubric', 0):6.1%} | {bc.get('scenario', {}).get('rubric', 0):6.1%} | "
                f"{bc.get('exception', {}).get('rubric', 0):6.1%} | {bc.get('abstain', {}).get('rubric', 0):6.1%}",
                flush=True,
            )
        print("-" * len(hdr), flush=True)
    print("=========================================================================\n", flush=True)


# ============================================================================ 6. Local CPU Inference (ask / chat)

def _load_local_adapter(adapter_dir, device="cpu", dtype_str="auto", local_only=True):
    meta_path = os.path.join(adapter_dir, "meta.json")
    adapter_path = os.path.join(adapter_dir, "adapter.pt")
    if not os.path.isfile(meta_path) or not os.path.isfile(adapter_path):
        raise FileNotFoundError(f"Adapter bundle incomplete in {adapter_dir} (need meta.json + adapter.pt)")
    with open(meta_path) as f:
        meta = json.load(f)
    t0 = time.time()
    try:
        tok, lm = _load_student_base(meta["student_model"], device=device, dtype_str=dtype_str, local_only=local_only)
    except Exception:
        if local_only:
            tok, lm = _load_student_base(meta["student_model"], device=device, dtype_str=dtype_str, local_only=False)
        else:
            raise
    n_merged = merge_adapter_into_model(lm, adapter_path)
    lm.eval()
    return meta, tok, lm, n_merged, time.time() - t0


def _answer_one(lm, tok, system_prompt, question, max_new_tokens=140, device="cpu"):
    import torch
    prompt = render_chat(tok, system_prompt, question, add_generation_prompt=True)
    enc = tok([prompt], return_tensors="pt").to(device)
    n_prompt_tok = int(enc["input_ids"].shape[1])
    t0 = time.time()
    with torch.no_grad():
        out = lm.generate(
            **enc, max_new_tokens=max_new_tokens, do_sample=False,
            pad_token_id=tok.pad_token_id, eos_token_id=tok.eos_token_id,
        )
    dt = time.time() - t0
    gen_ids = out[0][n_prompt_tok:]
    ans = strip_think(tok.decode(gen_ids, skip_special_tokens=True))
    return ans, n_prompt_tok, len(gen_ids), dt


def cmd_ask(a):
    meta, tok, lm, n_merged, load_s = _load_local_adapter(
        a.adapter, device=a.device, dtype_str=a.dtype, local_only=not a.online
    )
    sys_p = meta["system_prompt"]
    q = " ".join(a.question).strip()
    ans, p_tok, g_tok, dt = _answer_one(lm, tok, sys_p, q, max_new_tokens=a.max_new_tokens, device=a.device)
    saved = meta.get("spec_tokens_saved_per_query", 0)
    rnd_tag = meta.get("selected_round", "LoRA")
    print(f"[{meta['title']} | {meta['student_model']} + {rnd_tag} ({n_merged} layers merged in {load_s:.1f}s)]")
    print(f"Prompt: {p_tok} tok (0 spec tok; saved {saved} tok/query)  |  Gen: {g_tok} tok in {dt:.2f}s ({g_tok / max(1e-3, dt):.1f} tok/s)\n")
    print(ans)

    if a.compare_base:
        _, base_lm = _load_student_base(meta["student_model"], device=a.device, dtype_str=a.dtype, local_only=not a.online)
        b_ans, _, bg_tok, bdt = _answer_one(base_lm, tok, sys_p, q, max_new_tokens=a.max_new_tokens, device=a.device)
        print(f"\n--- Base {meta['student_model']} (No LoRA, No Spec) [{bg_tok} tok in {bdt:.2f}s] ---")
        print(b_ans)


def cmd_chat(a):
    meta, tok, lm, n_merged, load_s = _load_local_adapter(
        a.adapter, device=a.device, dtype_str=a.dtype, local_only=not a.online
    )
    sys_p = meta["system_prompt"]
    saved = meta.get("spec_tokens_saved_per_query", 0)
    print(f"=== theory2lora chat: {meta['title']} ===")
    print(f"Model: {meta['student_model']} + merged LoRA ({n_merged} layers, loaded in {load_s:.1f}s on {a.device})")
    print(f"Spec tokens in prompt: 0 (saved {saved} tok/query). Type 'quit' or Ctrl-D to exit.\n")
    while True:
        try:
            q = input("You> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not q or q.lower() in ("quit", "exit", ":q"):
            break
        ans, p_tok, g_tok, dt = _answer_one(lm, tok, sys_p, q, max_new_tokens=a.max_new_tokens, device=a.device)
        print(f"Bot> {ans}")
        print(f"     ({p_tok} prompt tok, 0 spec tok | {g_tok} gen tok in {dt:.2f}s)\n")


# ============================================================================ 7. Pure-Local Selftest ($0)

def cmd_selftest():
    import tempfile

    md_doc = (
        "# Sample Security Policy\n\n"
        "## Access\n"
        "- Production SSH requires a hardware key.\n"
        "- Production SSH requires a hardware key.\n"
        "## Empty Heading\n"
        "## Audits\n"
        "- Logs are retained for 90 days.\n"
        "- Critical alerts require 15 minute response.\n"
    )
    with tempfile.TemporaryDirectory() as td:
        md_path = os.path.join(td, "sec.md")
        with open(md_path, "w") as f:
            f.write(md_doc)
        res_md = audit_specs([md_path])
        assert res_md["ok"] and res_md["mode"] == "text"
        assert res_md["title"] == "Sample Security Policy"
        assert res_md["n_rules"] == 4 and len(res_md["rules"]) == 4
        assert len(res_md["warnings"]) >= 2, res_md["warnings"]

        # Batched synthesis plan covers all 4 categories + contrastive pairs (both policy & coach modes)
        plan = build_synthesis_plan(res_md["title"], res_md["spec_text"], res_md["rules"], _category_counts(120), "pool", seed=0)
        cats_seen = {c for c, _ in plan}
        assert cats_seen == set(CATEGORIES), cats_seen
        assert any("Principle A:" in up and "Principle B:" in up for _, up in plan)
        plan_coach = build_synthesis_plan(res_md["title"], res_md["spec_text"], res_md["rules"], _category_counts(48, "coach"), "test", seed=0, task_mode="coach")
        assert len([c for c, _ in plan_coach if c == "scenario"]) >= 3, "test scenarios must span multiple shard calls"
        assert is_refusal_answer("The specification does not specify whether a manager should write a checklist.")
        assert not is_refusal_answer("No — give them guidance to build their own mechanical checks.")

        # Stratified split partitioning
        fake_pool = [dict(category=CATEGORIES[i % 4], question=f"Q{i}?", answer=f"A{i}.") for i in range(200)]
        tr, va, pr = _partition_pool(fake_pool, 140, 20, 40, seed=0)
        assert len(tr) + len(va) + len(pr) == 200
        assert len(va) >= 16 and len(pr) >= 32
        assert not ({x["question"] for x in tr} & {x["question"] for x in va})
        assert not ({x["question"] for x in tr} & {x["question"] for x in pr})

        # Single + multi-shard .thought audit & auto_repair
        th_ok = os.path.join(td, "ok.thought")
        with open(th_ok, "w") as f:
            f.write(
                "# Vault Spec\n"
                "s1 [seen]  UNLOCK +~pres :theme vault +~gen :condition HAVE +~pres :agent #vault :theme seal +amber ;\n"
                "s2 [seen]  UNLOCK +~pres +not :theme vault +~gen :condition HAVE +~pres :agent #vault :theme hinge +cracked ;\n"
            )
        res_ok = audit_specs([th_ok])
        assert res_ok["ok"] and res_ok["mode"] == "thought"

        th_bad = os.path.join(td, "bad.thought")
        with open(th_bad, "w") as f:
            f.write("s1 [assume]  UNLOCK +~pres :theme vault +~gen :condition HAVE +~pres :agent #vault :theme hinge +cracked ;\n")
        assert not audit_specs([th_ok, th_bad], auto_repair=False)["ok"]
        res_fix = audit_specs([th_ok, th_bad], auto_repair=True)
        assert res_fix["ok"] and len(res_fix["dropped"]) == 1

    # Query parser, scoring, PEFT keys, slug
    assert len(extract_queries_from_text('```json\n["What is the window?", "Can we drop a column?"]\n```')) == 2
    assert len(extract_queries_from_text('[{"question": "How many approvals?"}, {"q": "What is soak time?"}]')) == 2
    assert len(extract_queries_from_text("1. Is Sev-1 allowed on Friday?\n2. What about PTO?")) == 2
    assert strip_think("<think>x</think>\nYes.") == "Yes."
    assert token_f1("Require 2 approvals and green CI.", "2 approvals and a green CI build are required.") > 0.65
    assert parse_judge_verdict("CORRECT — exact.")[:2] == ("CORRECT", 1.0)
    assert parse_judge_verdict("PARTIAL: missing 5 min.")[:2] == ("PARTIAL", 0.5)
    assert parse_judge_verdict("WRONG: wrong number.")[:2] == ("WRONG", 0.0)
    assert peft_key_for_lora("12.self_attn.q_proj", "A") == "base_model.model.model.layers.12.self_attn.q_proj.lora_A.weight"
    assert model_slug("Qwen/Qwen3-0.6B") == "qwen3_0_6b"
    assert model_slug("Qwen/Qwen3-1.7B") == "qwen3_1_7b"

    print("theory2lora v2 selftest OK (audit, per-rule batched plan, stratified split, parser, judge/F1, PEFT map)")


# ============================================================================ 8. CLI

def main():
    ap = argparse.ArgumentParser(description="Compile verified specs into tiny local zero-prompt LoRA adapters (v2).")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("selftest", help="Run pure-local deterministic selftest ($0)")

    au = sub.add_parser("audit", help="Audit .md/.txt or .thought spec files before building")
    au.add_argument("--spec", nargs="+", required=True, help="One or more spec files (.md, .txt, or .thought)")
    au.add_argument("--auto_repair", action="store_true", help="Auto-drop lower-trust flawed claims on .thought merges")
    au.add_argument("--lenient", action="store_true", help="Relax epistemic tags on .thought files")
    au.add_argument("--title", default="", help="Override inferred spec title")
    au.add_argument("--show_compiled", action="store_true", help="Print compiled English spec text")

    bd = sub.add_parser("build", help="Batched synthesis, val-gated LoRA + DAgger refinement, and held-out eval (GPU)")
    bd.add_argument("--spec", nargs="+", required=True, help="One or more spec files (.md, .txt, or .thought)")
    bd.add_argument("--out", required=True, help="Output directory for adapter bundle(s)")
    bd.add_argument("--teacher", default=DEFAULT_TEACHER)
    bd.add_argument("--student", default=DEFAULT_STUDENT, help="Single student model (ignored if --students is set)")
    bd.add_argument("--students", nargs="+", default=[], help="1+ student models to distill & compare on identical splits")
    bd.add_argument("--reuse_data", default="", help="Reuse existing qa_{train,val,probe,test}.jsonl from directory")
    bd.add_argument("--title", default="", help="Override inferred spec title")
    bd.add_argument("--mode", default="policy", choices=("policy", "coach"),
                    help="policy: strict compliance/lookup | coach: apply principles to concrete real-world dilemmas")
    bd.add_argument("--n_train", type=int, default=480, help="Synthesized training Q&A pairs")
    bd.add_argument("--n_val", type=int, default=32, help="Internal dev validation split (early stopping, 0 test leak)")
    bd.add_argument("--n_probe", type=int, default=80, help="Unseen probe split for On-Policy DAgger mistake mining")
    bd.add_argument("--n_test", type=int, default=48, help="Strictly disjoint held-out evaluation Q&A pairs")
    bd.add_argument("--epochs", type=int, default=4, help="Max Round-1 epochs (best selected by dev val loss)")
    bd.add_argument("--dagger_epochs", type=int, default=2, help="Max Round-2 DAgger refinement epochs")
    bd.add_argument("--batch", type=int, default=8)
    bd.add_argument("--synth_batch", type=int, default=8, help="Parallel batch size for teacher query synthesis")
    bd.add_argument("--gen_batch", type=int, default=16, help="Parallel batch size for teacher answers & eval")
    bd.add_argument("--lr", type=float, default=1.5e-4)
    bd.add_argument("--dagger_lr", type=float, default=6e-5)
    bd.add_argument("--label_smoothing", type=float, default=0.05)
    bd.add_argument("--max_new_tokens", type=int, default=140)
    bd.add_argument("--seed", type=int, default=0)
    bd.add_argument("--device", default="cuda")
    bd.add_argument("--auto_repair", action="store_true")
    bd.add_argument("--lenient", action="store_true")
    bd.add_argument("--force", action="store_true")
    bd.add_argument("--no_dagger", action="store_true", help="Skip Round-2 on-policy DAgger refinement")
    bd.add_argument("--no_peft", action="store_true", help="Skip exporting PEFT safetensors folder")

    ak = sub.add_parser("ask", help="Ask a single question locally on CPU with 0 spec tokens")
    ak.add_argument("--adapter", required=True, help="Path to adapter bundle directory")
    ak.add_argument("--device", default="cpu")
    ak.add_argument("--dtype", default="auto", choices=("auto", "fp32", "bf16"))
    ak.add_argument("--max_new_tokens", type=int, default=140)
    ak.add_argument("--compare_base", action="store_true", help="Also run base student without LoRA for comparison")
    ak.add_argument("--online", action="store_true")
    ak.add_argument("question", nargs="+", help="Question to ask")

    ch = sub.add_parser("chat", help="Interactive local CPU chat with 0 spec tokens")
    ch.add_argument("--adapter", required=True, help="Path to adapter bundle directory")
    ch.add_argument("--device", default="cpu")
    ch.add_argument("--dtype", default="auto", choices=("auto", "fp32", "bf16"))
    ch.add_argument("--max_new_tokens", type=int, default=140)
    ch.add_argument("--online", action="store_true")

    a = ap.parse_args()
    if a.cmd == "selftest":
        cmd_selftest()
    elif a.cmd == "audit":
        res = audit_specs(a.spec, auto_repair=a.auto_repair, lenient=a.lenient, title_override=a.title)
        print_audit_report(res, show_compiled=a.show_compiled)
        if not res["ok"]:
            sys.exit(1)
    elif a.cmd == "build":
        cmd_build(a)
    elif a.cmd == "ask":
        cmd_ask(a)
    elif a.cmd == "chat":
        cmd_chat(a)


if __name__ == "__main__":
    main()
