# `projects/theory2lora` — Antigravity Guide

## Core Modules

- `designed_lang.py` — Canonical AST parser, checker (`check11`), and encoder (`encode11`).
- `designed_drs.py` — Discourse Representation Structure scope/accessibility checks.
- `designed_discourse.py` — Multi-sentence `@` coreference and addressee resolution.
- `designed_surface.py` — V3 native surface layer (roots, scales, particles, gloss).
- `designed_nounmap.py` / `designed_verbmap.py` — Polysemy and synonym maps.
- `designed_lint.py` — Deterministic semantic linter (`E01`–`W19`), multi-shard `merge`, Mermaid export, and `compile_ast_to_english()`.
- `theory2lora.py` — End-to-end `audit` / `build` / `ask` / `chat` CLI for compiling `.md`/`.txt`/`.thought` specs into zero-spec-token LoRA adapters.

## Quick Verification

Run from `/home/henri/llm`:

```bash
python3 projects/theory2lora/designed_lint.py selftest
python3 projects/theory2lora/theory2lora.py selftest
python3 projects/theory2lora/theory2lora.py audit --spec projects/theory2lora/examples/deploy_policy.md
```

## Specs & Artifacts

- `examples/` — Sample policy specs (e.g. `deploy_policy.md`).
- `thoughts/` — Hand-authored `.thought` theories (including the 12-shard Lean Philosophy shards `lean_*.thought`).
- `adapters/` (at repo root) — Built LoRA adapters and eval results.
