# theory2lora

Compile verified `.thought` logic shards or Markdown/text specifications into compact, portable LoRA adapters (`Qwen3-0.6B` / `Qwen3-1.7B`) that run locally on CPU with **zero spec tokens in the prompt**.

## Components

- `theory2lora.py` — CLI (`selftest`, `audit`, `build`, `ask`, `chat`).
- `designed_lint.py` — Deterministic semantic linter (`E01`–`W19`), multi-shard `merge`, epistemic repair, and deterministic AST-to-English compiler (`compile_ast_to_english`).
- `designed_lang.py`, `designed_drs.py`, `designed_discourse.py`, `designed_surface.py`, `designed_nounmap.py`, `designed_verbmap.py` — Core `.thought` parser, DRS scope checker, coreference resolver, and V3 surface layer.
- `examples/` & `thoughts/` — Example policy specs and `.thought` theory shards.
- Docs: `designed_cheatsheet.md`, `designed_grammar.md`, `designed_surface.md`, `report_linter_distill.md`.

## Quickstart (from `/home/henri/llm`)

```bash
# Run deterministic selftests
python3 projects/theory2lora/designed_lint.py selftest
python3 projects/theory2lora/theory2lora.py selftest

# Audit a spec or merge .thought shards
python3 projects/theory2lora/theory2lora.py audit --spec projects/theory2lora/examples/deploy_policy.md
python3 projects/theory2lora/designed_lint.py merge projects/theory2lora/thoughts/lean_*.thought

# Build LoRA adapters on Modal L40S
modal run modal_rllm.py --script t2lora --gpu L40S --args \
  "build --spec projects/theory2lora/examples/deploy_policy.md --out adapters/deploy_v2 --students Qwen/Qwen3-0.6B Qwen/Qwen3-1.7B"

# Query locally on CPU (0 spec tokens)
.venv/bin/python projects/theory2lora/theory2lora.py ask --adapter adapters/deploy_v2/qwen3_0.6b \
  "Can we drop a column during a Sev-1?"
```
