"""Standalone Modal GPU runner for theory2lora.

Runs theory2lora.py commands (build, audit, selftest) on a Modal GPU using a
persistent volume for cached Hugging Face weights (hf/) and output adapters.

Setup:
    pip install modal
    modal setup

Examples (run from inside the theory2lora repository):
    modal run modal_t2lora.py --args "selftest"
    modal run modal_t2lora.py --gpu L40S --online --args \
        "build --spec examples/deploy_policy.md --out adapters/deploy_v2 --students Qwen/Qwen3-0.6B Qwen/Qwen3-1.7B"
    modal run modal_t2lora.py --gpu L40S --args \
        "build --spec thoughts/lean_*.thought --mode coach --out adapters/lean_coach_v2 --students Qwen/Qwen3-0.6B Qwen/Qwen3-1.7B"
    modal volume get rllm adapters/deploy_v2 ./adapters/
"""
import glob
import os
import shlex
import subprocess
import sys

import modal

HERE = os.path.dirname(os.path.abspath(__file__))
CORE_FILES = (
    "theory2lora.py",
    "designed_lint.py",
    "designed_lang.py",
    "designed_drs.py",
    "designed_discourse.py",
    "designed_surface.py",
    "designed_nounmap.py",
    "designed_verbmap.py",
)

app = modal.App("theory2lora")
image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install("torch", "transformers", "accelerate", "safetensors")
    .env({"HF_HOME": "/vol/hf"})
)
for fname in CORE_FILES:
    image = image.add_local_file(os.path.join(HERE, fname), f"/root/{fname}")

vol = modal.Volume.from_name("rllm", create_if_missing=True)


@app.function(image=image, volumes={"/vol": vol}, timeout=6 * 3600)
def run(argv: list[str], online: bool = False, local_specs: dict[str, bytes] | None = None):
    os.makedirs("/vol/logs", exist_ok=True)
    if local_specs:
        for rel, data in local_specs.items():
            dst = os.path.join("/vol", rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, "wb") as fh:
                fh.write(data)

    name = argv[argv.index("--out") + 1] if "--out" in argv else argv[0]
    log_path = f"/vol/logs/t2lora_{os.path.splitext(os.path.basename(name))[0]}.log"
    cmd = [sys.executable, "-u", "/root/theory2lora.py", *argv]
    print("$", shlex.join(cmd), flush=True)

    env = dict(os.environ, **({} if online else {"HF_HUB_OFFLINE": "1"}))
    with open(log_path, "a") as log:
        p = subprocess.Popen(cmd, cwd="/vol", stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
        for line in p.stdout:
            print(line, end="", flush=True)
            log.write(line)
            log.flush()
        p.wait()
    vol.commit()
    if p.returncode:
        raise SystemExit(p.returncode)


@app.local_entrypoint()
def main(args: str = "selftest", gpu: str = "L40S", online: bool = False):
    """Upload local spec files passed to --spec (expanding local globs) and run theory2lora.py."""
    argv = shlex.split(args)
    local_specs = {}
    if "--spec" in argv:
        idx = argv.index("--spec") + 1
        end = idx
        while end < len(argv) and not argv[end].startswith("--"):
            end += 1
        expanded = []
        for pat in argv[idx:end]:
            matches = sorted(glob.glob(pat)) or sorted(glob.glob(os.path.join(HERE, pat))) or [pat]
            for p in matches:
                if os.path.isfile(p):
                    rel = os.path.relpath(os.path.abspath(p), HERE)
                    if not rel.startswith(".."):
                        with open(p, "rb") as fh:
                            local_specs[rel] = fh.read()
                        expanded.append(rel)
                        continue
                expanded.append(p)
        argv = argv[:idx] + expanded + argv[end:]
    opts = dict(cpu=4, memory=16384) if gpu == "cpu" else dict(gpu=gpu)
    run.with_options(**opts).remote(argv, online=online, local_specs=local_specs or None)
