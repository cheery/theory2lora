# theory2lora

Compile verified `.thought` logic shards or Markdown/text specifications into compact LoRA adapters (`Qwen3-0.6B` / `Qwen3-1.7B`) that run locally on CPU with **zero spec tokens in the prompt**.

```text
  .thought shards / .md spec
        │
        ▼
  designed_lint.py (0 GPU)   ──▶ catches contradictions (E08), unmet conditions (E15),
        │                        role swaps (E14), quantifier leaps (E16), scope/ref errors
        ▼
  compile_ast_to_english()   ──▶ deterministic structured English (or raw .md rules)
        │
        ▼
  theory2lora.py build       ──▶ Qwen3.5-9B teacher synthesizes train/val/probe/test Q&A
        │                        and distills into 0.6B / 1.7B LoRA (~$0.45 on Modal L40S)
        ▼
  theory2lora.py ask / chat  ──▶ merges LoRA at load time on CPU; 0 spec tokens at runtime
```

This is an independent research project and working CLI tool, shared with both the positive results and the failure modes found along the way.

---

## What a `.thought` check looks like

A multi-shard theory (here, 12 Lean-for-work shards in `thoughts/lean_*.thought`, 96 claims total) is verified and merged deterministically without calling an LLM. For example, Shard 4 (`thoughts/lean_defect_caller.thought`):

```text
# Lean for Human & AI Work — Shard 4: Defect Is a Caller, Not a Verdict (Jidoka / Andon)
# Principle: "Defect is a caller, not a verdict."
s1 [seen]  BE +~pres :theme «defect» +~gen :attribute «caller»
s2 [seen]  BE +~pres +not :theme «defect» +~gen :attribute «verdict»
s3 [seen]  REPEAT +~fut :theme «defect» +~gen :condition HIDE +~pres :agent team +~the :theme #«defect» ;
s4 [seen]  REPEAT +~fut :theme «defect» +~gen :condition BLAME +~pres :agent team +~the :theme worker +~the ;
s5 [seen]  EXPOSE +~pres :agent team +~the :theme cause +~the +«systemic» :condition STOP +~pres :agent #team :theme line +~the :cause FIND +~pres :agent #team :theme «defect» +~gen ;
s6 [seen]  FIX +~pres :agent team +~the :theme system +~the :condition EXPOSE +~pres :agent #team :theme cause +~the +«systemic» ;
s7 [goal]  PREVENT +~advise :agent team +~the :theme @s3
s8 [inf <- s1, s3, s4, s5, s6, s7]  STOP +~advise +~so :agent team +~the :theme line +~the :purpose FIX :agent #team :theme system +~the :condition FIND +~pres :agent #team :theme «defect» +~gen ;
```

Running `python3 theory2lora.py audit --spec thoughts/lean_defect_caller.thought --show_compiled` checks syntax, DRS scope, coreference, epistemic hierarchy (`seen > inf > told > assume`), circularity, contradictions, and logical fallacies (`E01`–`W19`), then renders deterministic rules:

```text
=== theory2lora audit [PASS] ===
  Title     : Lean for Human & AI Work — Shard 4: Defect Is a Caller, Not a Verdict (Jidoka / Andon)
  Mode      : thought (1 file(s): thoughts/lean_defect_caller.thought)
  Rules     : 8 (8 extracted clauses)  |  Size: 513 chars, 105 words (~142 tok/query overhead)
  Spec Hash : 64ac6b5c6ce1
  Warnings (2):
    ~ [W12] s8: polysemous noun(s) ['line'] bridge premises and conclusion
    ~ [W12] s8: polysemous verb(s) ['find'] bridge premises and conclusion

--- Compiled Spec Text ---
## Core Principles
- "Defect is a caller, not a verdict."

## Verified Causal Rules
- A defect repeats if the team hides a defect.
- A defect repeats if the team blames the worker.
- The team exposes the systemic cause if the team stops the line.
- The team fixes the system if the team exposes the systemic cause.
- The team should stop the line if the team finds a defect.
```

---

## Results

All distilled models are evaluated **with zero specification tokens in the prompt** on strictly disjoint held-out questions, graded by a `Qwen/Qwen3.5-9B` rubric judge (`CORRECT = 1.0`, `PARTIAL = 0.5`, `WRONG = 0.0`).

### 1. 12-Shard `.thought` Coaching Theory (`thoughts/lean_*.thought`, 96 claims)

Merging 12 shards (`designed_lint.py merge` → `0` errors; `1,662` tokens if placed in-context), distilling on `480` synthesized Q&A pairs (`--mode coach`, `32` dev-val, `48` held-out test, L40S `881 s`, ~$0.48):

| Condition (48 held-out questions) | Spec tokens | Judge score | Strict correct | Token F1 | `lookup` | `scenario` | `exception` | `abstain` |
| --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `0.6B:Base-NoSpec` | 0 | 44.8% | 37.5% | 0.301 | 37.5% | 76.5% | 28.6% | 0.0% |
| `0.6B:Base-InContext` (full 12 shards) | 1,662 | 61.5% | 54.2% | 0.333 | 75.0% | 82.3% | 46.4% | 0.0% |
| **`0.6B:Distilled`** | **0** | **90.6%** | **87.5%** | **0.473** | **91.7%** | **91.2%** | **100.0%** | **60.0%** |
| `1.7B:Base-NoSpec` | 0 | 66.7% | 62.5% | 0.325 | 66.7% | 76.5% | 78.6% | 0.0% |
| `1.7B:Base-InContext` (full 12 shards) | 1,662 | 82.3% | 79.2% | 0.392 | 79.2% | 88.2% | 100.0% | 20.0% |
| **`1.7B:Distilled`** | **0** | **96.9%** | **95.8%** | **0.486** | **100.0%** | **97.1%** | **92.9%** | **100.0%** |

* **Local CPU check on 7 everyday dilemmas (`0` spec tokens, saving `1,662` tokens/query):** Both distilled models (`0.6B` ~6 s/answer, `1.7B` ~17 s/answer) answered **7/7** dilemmas correctly (with occasional minor terminology slips such as writing `mura` instead of `muri`).
* **Why v1 failed first:** An earlier 11-shard run with `--mode policy` scored only **50.0%** (`0.6B`) / **41.7%** (`1.7B`), because strict policy prompting induced over-refusal on everyday dilemma questions and numbered rule bullets (`Rule 1..42`) made evaluation depend on arbitrary rule indices. Switching to `--mode coach`, unnumbered AST bullets, and balanced all-shard test sampling produced the jump above.

### 2. Markdown Policy Spec (`examples/deploy_policy.md`, 13 rules)

Synthesized `480` train / `32` dev-val / `80` probe / `48` held-out test questions (`486` spec tokens/query saved, L40S `833 s`, ~$0.45):

| Condition (48 held-out questions) | Spec tokens | Judge score | Strict correct | Token F1 | `lookup` | `scenario` | `exception` | `abstain` |
| --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `0.6B:Base-NoSpec` | 0 | 25.0% | 25.0% | 0.424 | 25.0% | 14.3% | 14.3% | 62.5% |
| `0.6B:Base-InContext` | 486 | 58.3% | 56.2% | 0.461 | **70.8%** | 50.0% | 39.3% | 87.5% |
| **`0.6B:Distilled`** | **0** | **60.4%** | **60.4%** | **0.553** | 50.0% | **64.3%** | **50.0%** | **87.5%** |
| `1.7B:Base-NoSpec` | 0 | 25.0% | 25.0% | 0.433 | 0.0% | 14.3% | 35.7% | 62.5% |
| `1.7B:Base-InContext` | 486 | **78.1%** | **77.1%** | 0.517 | **79.2%** | **64.3%** | **78.6%** | **100.0%** |
| `1.7B:Distilled` | 0 | 53.1% | 52.1% | **0.596** | 33.3% | 57.1% | 39.3% | **100.0%** |

* **Why `1.7B:Distilled` lagged `1.7B:Base-InContext` on `lookup`:** Inspecting raw answers showed `1.7B` frequently gave the right answer in sentence 1, then appended an unasked-for summary of another rule (e.g., deployment hours), which the strict rubric judge marked wrong.

### 3. Controlled Linter-Gated Merge Benchmark (`report_linter_distill.md`)

In a separate 3-world × 3-shard benchmark (`720` test items, `270` flaw-targeted traps; zero-example KL distillation from `Qwen3.5-9B` → `Qwen3-0.6B` on `400` unlabeled inputs, see [report_linter_distill.md](report_linter_distill.md)):

* `designed_lint.py merge` + deterministic repair caught **12/12 planted cross-shard flaws** (`E08`, `E14`, `E15`, `E16`) with **0/57 false drops** and **0 LLM calls**.
* With deterministic AST→English rendering (`Thought-Lint-DetRender`), distilled `0.6B` LoRA hit **270/270 (100.0%) on flaw traps** (**+11.8%** `[+8.2%, +15.9%]` over 2-pass `Qwen3.5-9B` English merge at `88.1%`) and **480/480 (100.0%)** on two of the three worlds.
* **What didn't hold:** Preregistered H1/H2 were **not** met in the main neural-listener run (`91.0%` vs `94.4%` English merge) due to `0.6B` listener paraphrasing, and even in `det_ablation`, overall accuracy (`88.7%` vs `94.2%`) dropped on `sable_harbor` because repetitive `"BLOCKING / NEGATIVE"` boilerplate shifted the zero-shot teacher's prior to `"No"` (`pos_1hop = 0.00`).

---

## Honest Limitations

* **Prose → `.thought` compilation is not solved:** In `report_linter_distill.md`, an automated story-trained writer (`v3n_write`) flipped negation polarity on unseen multi-clause concessive safety rules (`trap_e08 = 0.00` across all 3 worlds). Reliable `.thought` specs currently mean hand-written `.thought` shards (or passing `.md`/`.txt` directly).
* **Evaluation scope:** Tested on small rulesets (13–96 claims) using `Qwen3.5-9B` as an automated judge plus 7 manual CPU checks—not large enterprise rulebooks or human evaluations.
* **Teacher phrasing sensitivity:** Small distilled LoRAs reproduce whatever framing biases the teacher or AST renderer introduces (`policy` vs `coach`, `deploy_v2` `1.7B` verbosity, `sable_harbor` negative boilerplate).

---

## Files

* `theory2lora.py` — CLI (`selftest`, `audit`, `build`, `ask`, `chat`) and distillation pipeline.
* `designed_lint.py` — Deterministic semantic linter (`E01`–`W19`), multi-shard `merge`, Mermaid export, and `compile_ast_to_english()`.
* `designed_lang.py`, `designed_drs.py`, `designed_discourse.py`, `designed_surface.py`, `designed_nounmap.py`, `designed_verbmap.py` — `.thought` parser, DRS scope checker, coreference resolver, and V3 surface layer.
* `modal_t2lora.py` — Standalone Modal GPU runner for `build`.
* `examples/` & `thoughts/` — Sample policy spec (`deploy_policy.md`) and `.thought` shards (`lean_*.thought`, `ai_crisis_*.thought`).
* Docs: [report_linter_distill.md](report_linter_distill.md), [designed_cheatsheet.md](designed_cheatsheet.md), [designed_grammar.md](designed_grammar.md), [designed_surface.md](designed_surface.md).

---

## Quickstart

Run from inside the `theory2lora` directory (or from `/home/henri/llm` with `projects/theory2lora/` prefixes and `adapters/` at the repo root):

```bash
# 1. Pure-local deterministic checks ($0, no GPU)
python3 designed_lint.py selftest
python3 theory2lora.py selftest

# 2. Audit a Markdown policy or merge .thought shards
python3 theory2lora.py audit --spec examples/deploy_policy.md
python3 theory2lora.py audit --spec thoughts/lean_defect_caller.thought --show_compiled
python3 designed_lint.py merge thoughts/lean_*.thought

# 3. Build distilled LoRA adapters on Modal L40S (~$0.45-$0.48)
modal run modal_t2lora.py --gpu L40S --online --args \
  "build --spec examples/deploy_policy.md --out adapters/deploy_v2 --students Qwen/Qwen3-0.6B Qwen/Qwen3-1.7B"

# Fetch built adapters locally
modal volume get rllm adapters/deploy_v2 ./adapters/

# 4. Run locally on CPU with 0 spec tokens in the prompt
python3 theory2lora.py ask --adapter adapters/deploy_v2/qwen3_0.6b \
  "Can we drop a column during a Sev-1?"
python3 theory2lora.py chat --adapter adapters/deploy_v2/qwen3_1.7b
```
