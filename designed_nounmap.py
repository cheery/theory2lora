"""V3 nouns: approved sense splits, POS-leak cleanup, curated synonyms, and ~coin dictionary.

Approved by Henri (2026-11-28) from plainspeak/lexicon2/noun_senses.json and plainspeak/noun_dictionary_review.md:
  N1  Dominant concrete sense keeps the noun's symbol.
  N2  Other senses map to an existing core noun/modifier/construction (no English leakage at the seams).
  N3  Noun idioms map to the event they mean (join forces -> WORK +together, come to life -> BECOME +alive).
  N4  Words that leaked into /N from other word classes are removed from core500_v3.json.
  N5  Agreed everyday synonyms and hand-curated ~coin compositions live in plainspeak/lexicon2/noun_dict_v3.json
      (applied only to agreed entries, never blind vector hits).

Commands:
    python3 designed_nounmap.py check       verify every target exists in plainspeak/designed_v200ca/lexicon.json
    python3 designed_nounmap.py export      write noun_dict_v3.json and core500_v3.json
    python3 designed_nounmap.py sample      sample the 16 polysemous nouns -> plainspeak/lexicon2/noun_sense_items.jsonl
    python3 designed_nounmap.py label       run Claude Haiku sense labeling (resumable; user-run)
    python3 designed_nounmap.py selftest    run deterministic validation checks
"""
import argparse
import collections
import concurrent.futures as cf
import json
import os
import random
import re
import subprocess
import sys

# (noun, english sense or idiom, kind, target)   kind: keep | core | idiom | pos_fix
MAP = [
    # --- sense splits (concrete vs abstract / homonymous senses) ---
    ("kind", "kind of = category / type", "keep", "kind"),
    ("kind", "being kind = gentle / caring (adj leak)", "pos_fix", "+kind"),
    ("turn", "change / bend (turn of the wind)", "keep", "turn"),
    ("turn", "someone's turn = opportunity in sequence", "core", "chance"),
    ("base", "bottom part (base of the tree)", "keep", "bottom"),
    ("base", "headquarters / camp (secret base)", "core", "camp"),
    ("space", "open area / room (quiet space)", "keep", "space"),
    ("space", "outer space (adventure in space)", "core", "universe"),
    ("sign", "physical signboard (sign that read...)", "keep", "sign"),
    ("sign", "omen / indicator (sign of hope)", "core", "clue"),
    ("right", "legal or moral entitlement (have a right to)", "keep", "right"),
    ("right", "moral correctness (right and wrong)", "core", "good"),
    ("right", "directly / immediately (right behind, right there)", "pos_fix", "+just"),
    ("time", "duration / passing time (time ran out)", "keep", "time"),
    ("time", "occasion / instance (every time)", "core", "moment"),
    ("way", "path / route (way home, along the way)", "keep", "path"),
    ("way", "method / means (a way to use it)", "core", "method"),
    ("way", "manner (the way the sky changed)", "core", "manner"),
    ("wave", "ocean / water wave (a wave crashed)", "keep", "wave"),
    ("wave", "hand / wand gesture (a wave of his hand)", "idiom", "WAVE :agent $agent"),
    ("wave", "sudden surge of feeling (a wave of joy)", "idiom", "FEEL +sudden :agent $experiencer :theme $emotion"),
    ("line", "line of text / verse (each line spoke)", "keep", "line"),
    ("line", "boundary / finish line (crossed the finish line)", "core", "edge"),
    ("spirit", "supernatural being (spirit of the river)", "keep", "spirit"),
    ("spirit", "morale / inner courage (her spirit would not break)", "core", "courage"),
    ("back", "body part (climbed onto his back)", "keep", "back"),
    ("back", "rear location (in the back of the room)", "core", "part +behind"),
    ("key", "metal key for a lock (rusted key)", "keep", "key"),
    ("key", "essential means (key to understanding)", "core", "secret"),
    ("power", "strength / effect (power of friendship)", "keep", "strength"),
    ("power", "authority / rule (sought power)", "core", "control"),
    ("force", "physical or magical force (dark force)", "keep", "force"),
    ("force", "join forces = cooperate", "idiom", "WORK +together :agent $agent"),
    ("life", "existence / biography (told of her life)", "keep", "life"),
    ("life", "come to life = become alive", "idiom", "BECOME +alive :theme $theme"),
]

# Non-noun words leaked into core500.json (adverbs, interjections, determiners, predicate adjectives)
POS_LEAKS = [
    "yes", "then", "now", "today", "tonight", "tomorrow", "while", "another", "first",
    "inside", "outside", "above", "here", "there", "proud", "lost", "brave", "dark",
    "free", "heavy", "cold", "good", "quiet", "sweet", "wrong", "special", "goodbye",
]

# Lowercased proper names leaked into earlier core noun tables
NAME_LEAKS = ["leo", "samuel", "lily", "lena", "maria", "jean", "anne", "peter"]

# Approved everyday synonym merges (rarer noun -> frequent core noun in designed_v200ca/lexicon.json)
SYNONYMS = {
    "mom": "mother",
    "dad": "father",
    "lady": "woman",
    "bunny": "rabbit",
    "rage": "anger",
    "terror": "fear",
    "trip": "journey",
    "pathway": "path",
    "coast": "shore",
    "doorway": "entrance",
    "cavern": "cave",
    "smirk": "grin",
    "scream": "shout",
    "chat": "conversation",
    "tug": "pull",
    "hurt": "pain",
    "regret": "guilt",
    "worth": "value",
    "aim": "goal",
    "decision": "choice",
    "effort": "work",
    "support": "help",
    "instant": "moment",
    "stack": "pile",
    "litter": "trash",
    "chart": "map",
    "quiz": "test",
    "failing": "failure",
    "solace": "comfort",
    "fairness": "justice",
    "soil": "earth",
}

# Approved hand-curated ~coin compositions (rare/specific noun -> [core_head, core_mod] +~coin)
COINS = {
    # Size / age / gender
    "puppy": ["dog", "young"],
    "duckling": ["duck", "young"],
    "baby": ["child", "young"],
    "daughter": ["child", "female"],
    "maiden": ["girl", "young"],
    "pebble": ["rock", "small"],
    "boulder": ["rock", "big"],
    "twig": ["branch", "small"],
    "cottage": ["house", "small"],
    "mansion": ["house", "big"],
    "creek": ["stream", "small"],
    "brook": ["stream", "small"],
    "droplet": ["drop", "small"],
    "cupcake": ["cake", "small"],
    "fragment": ["piece", "small"],
    "scrap": ["piece", "small"],
    "feast": ["meal", "big"],
    # Physical / weather / material
    "breeze": ["wind", "soft"],
    "frost": ["ice", "thin"],
    "snowstorm": ["storm", "cold"],
    "mist": ["cloud", "low"],
    "fog": ["cloud", "low"],
    "mud": ["dirt", "wet"],
    "weed": ["plant", "bad"],
    "cardboard": ["paper", "thick"],
    "silk": ["fabric", "smooth"],
    "velvet": ["fabric", "soft"],
    # Intensity / manner / time
    "stare": ["look", "long"],
    "peek": ["look", "short"],
    "glance": ["look", "short"],
    "whisper": ["voice", "quiet"],
    "roar": ["sound", "loud"],
    "giggle": ["laugh", "quiet"],
    "chuckle": ["laugh", "quiet"],
    "dread": ["fear", "strong"],
    "wrath": ["anger", "strong"],
    "misfortune": ["luck", "bad"],
    "nightmare": ["dream", "bad"],
    "shortcut": ["path", "short"],
    "alley": ["street", "narrow"],
    "haven": ["shelter", "safe"],
    "sanctuary": ["shelter", "safe"],
    "foe": ["rival", "bad"],
    "wanderer": ["traveler", "free"],
}

ITEMS_OUT = "plainspeak/lexicon2/noun_sense_items.jsonl"
HAIKU_OUT = "plainspeak/lexicon2/noun_sense_haiku.jsonl"
DICT_OUT = "plainspeak/lexicon2/noun_dict_v3.json"
CORE_OUT = "plainspeak/lexicon2/core500_v3.json"

PROMPT = (
    "You label the meaning of one English noun in story and text sentences. You get the noun, a numbered list "
    "of its possible uses, and numbered sentences in which it occurs (singular or plural). For every sentence "
    'answer with one line "<sentence number>: <use number>", choosing the use that fits best in that sentence. '
    'Choose the last option ("other") only if none fits. Output nothing else.'
)


def check(lex_path="plainspeak/designed_v200ca/lexicon.json"):
    lex = json.load(open(lex_path))
    F = {s["form"] for s in lex["symbols"]}
    bad = []
    for n, e, k, t in MAP:
        if f"{n}/N" not in F:
            bad.append(("MAP", n, e, f"{n}/N (source missing)"))
        for w in t.split():
            if w[0] in ":$~?«":
                continue
            form = f"{w[1:]}/M" if w[0] == "+" else f"{w.lower()}/V" if w.isupper() else f"{w}/N"
            if form not in F:
                bad.append(("MAP", n, e, form))
    for src, dst in SYNONYMS.items():
        if f"{dst}/N" not in F:
            bad.append(("SYNONYM", src, dst, f"{dst}/N missing"))
        if dst in SYNONYMS:
            bad.append(("SYNONYM", src, dst, "chained synonym target"))
    for src, (head, mod) in COINS.items():
        if f"{head}/N" not in F:
            bad.append(("COIN", src, head, f"{head}/N missing"))
        if f"{mod}/M" not in F:
            bad.append(("COIN", src, mod, f"{mod}/M missing"))
        if src in SYNONYMS:
            bad.append(("CONFLICT", src, "in both SYNONYMS and COINS", ""))
    kinds = collections.Counter(k for _, _, k, _ in MAP)
    nouns = sorted({n for n, _, _, _ in MAP})
    print(f"{len(MAP)} noun sense mappings over {len(nouns)} nouns: {dict(kinds)}")
    print(f"{len(POS_LEAKS)} POS leaks + {len(NAME_LEAKS)} name leaks flagged")
    print(f"{len(SYNONYMS)} approved synonyms, {len(COINS)} approved ~coin compositions")
    for b in bad:
        print("  ERROR:", b)
    return not bad


def export_dict(a):
    assert check(a.lexicon), "lexicon check failed"
    core = json.load(open(a.core_in))
    drop = set(POS_LEAKS) | set(NAME_LEAKS)
    clean_core = [w for w in core if w not in drop]
    os.makedirs(os.path.dirname(a.dict_out), exist_ok=True)
    payload = dict(
        version="V3-approved-2026-11-28",
        sense_map=[dict(noun=n, sense=e, kind=k, target=t) for n, e, k, t in MAP],
        pos_leaks=POS_LEAKS,
        name_leaks=NAME_LEAKS,
        synonyms=SYNONYMS,
        coins=COINS,
    )
    json.dump(payload, open(a.dict_out, "w"), indent=2, ensure_ascii=False)
    json.dump(clean_core, open(a.core_out, "w"), indent=2, ensure_ascii=False)
    print(f"Wrote {a.dict_out} and {a.core_out} ({len(core)} -> {len(clean_core)} clean core nouns)")


def noun_options(noun):
    opts, keys = [], []
    for n, e, k, t in MAP:
        if n == noun:
            opts.append(f"{e} [{k} -> {t}]")
            keys.append("keep" if k == "keep" else f"{k}:{e}")
    opts.append("other / none of these")
    keys.append("other")
    return opts, keys


def sample(a):
    nouns = sorted({n for n, _, _, _ in MAP})
    noun_set = set(nouns)
    occ = {s: collections.defaultdict(list) for s in ("train", "val")}
    seen = set()
    for l in open(a.codes):
        r = json.loads(l)
        sp = "val" if r.get("split") == "val" else "train"
        if r["text"] in seen:
            continue
        seen.add(r["text"])
        ns = {t[:-2] for t in r["code"] if t.endswith("/N")}
        for n in ns & noun_set:
            occ[sp][n].append(dict(sid=r["sid"], text=r["text"]))
    os.makedirs(os.path.dirname(a.items), exist_ok=True)
    tot = 0
    with open(a.items, "w") as f:
        for n in nouns:
            rnd = random.Random(f"{a.seed}:{n}")
            opts, keys = noun_options(n)
            for sp, k in (("train", a.per), ("val", a.per_val)):
                pool = occ[sp][n]
                for o in rnd.sample(pool, min(k, len(pool))):
                    f.write(json.dumps(dict(
                        id=f"{n}|{o['sid']}", noun=n, split=sp, sid=o["sid"], text=o["text"],
                        options=opts, keys=keys,
                    ), ensure_ascii=False) + "\n")
                    tot += 1
    n_calls = sum((min(a.per, len(occ["train"][n])) + min(a.per_val, len(occ["val"][n])) + a.batch - 1) // a.batch
                  for n in nouns)
    print(f"Sampled {tot} items across {len(nouns)} polysemous nouns (~{n_calls} Haiku calls @ batch={a.batch}) -> {a.items}")
    for n in nouns:
        print(f"  {n:8s}: train={len(occ['train'][n]):4d} (take {min(a.per, len(occ['train'][n])):3d}), "
              f"val={len(occ['val'][n]):3d} (take {min(a.per_val, len(occ['val'][n])):2d})")


def call_haiku(noun, opts, batch, model):
    inp = (f"Noun: {noun}\nUses:\n" + "\n".join(f"{i + 1}. {o}" for i, o in enumerate(opts)) + "\n\nSentences:\n" +
           "\n".join(f"{i + 1}. {it['text']}" for i, it in enumerate(batch)))
    cmd = ["claude", "-p", "--model", model, "--tools", "", "--system-prompt", PROMPT, "--no-session-persistence",
           "--output-format", "json"]
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
    p = subprocess.run(cmd, input=inp, capture_output=True, text=True, timeout=600, env=env)
    if p.returncode != 0:
        raise RuntimeError(p.stderr[-300:] or p.stdout[-300:])
    env_res = json.loads(p.stdout)
    out = {}
    for line in env_res.get("result", "").splitlines():
        m = re.match(r"\s*(\d+)\s*[:.)-]\s*(\d+)", line)
        if m:
            i, k = int(m.group(1)) - 1, int(m.group(2)) - 1
            if 0 <= i < len(batch) and 0 <= k < len(opts):
                out[i] = k
    return out, env_res.get("total_cost_usd") or 0.0


def label(a):
    items = [json.loads(l) for l in open(a.items)]
    done = {json.loads(l)["id"] for l in open(a.out)} if os.path.exists(a.out) else set()
    by = collections.defaultdict(list)
    for it in items:
        if it["id"] not in done:
            by[it["noun"]].append(it)
    batches = [(n, L[i:i + a.batch]) for n, L in by.items() for i in range(0, len(L), a.batch)]
    print(f"{sum(len(b) for _, b in batches)} to label in {len(batches)} calls ({len(done)} done)", flush=True)
    cost, ok, bad = 0.0, 0, 0
    with open(a.out, "a") as f, cf.ThreadPoolExecutor(a.workers) as ex:
        futs = {ex.submit(call_haiku, n, b[0]["options"], b, a.model): b for n, b in batches}
        for i, fu in enumerate(cf.as_completed(futs)):
            b = futs[fu]
            try:
                res, c = fu.result()
            except Exception as e:
                print("  call failed:", str(e)[:200], file=sys.stderr, flush=True)
                bad += len(b)
                continue
            cost += c
            for j, it in enumerate(b):
                if j in res:
                    f.write(json.dumps(dict(
                        id=it["id"], noun=it["noun"], split=it["split"], sid=it["sid"],
                        label=it["keys"][res[j]],
                    ), ensure_ascii=False) + "\n")
                    ok += 1
                else:
                    bad += 1
            f.flush()
            if i % 10 == 0:
                print(f"  {ok} labelled, {bad} missing, ${cost:.2f}", flush=True)
    print(f"done: {ok} labelled, {bad} missing (rerun to retry), ${cost:.2f}")


def selftest():
    assert check(), "check() failed"
    assert len({n for n, _, _, _ in MAP}) == 16
    assert not (set(SYNONYMS) & set(COINS))
    for n in sorted({n for n, _, _, _ in MAP}):
        opts, keys = noun_options(n)
        assert "keep" in keys and keys[-1] == "other", (n, keys)
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["check", "export", "sample", "label", "selftest"])
    ap.add_argument("--lexicon", default="plainspeak/designed_v200ca/lexicon.json")
    ap.add_argument("--codes", default="plainspeak/designed_v200ca/codes.jsonl")
    ap.add_argument("--core_in", default="plainspeak/lexicon2/core500.json")
    ap.add_argument("--dict_out", default=DICT_OUT)
    ap.add_argument("--core_out", default=CORE_OUT)
    ap.add_argument("--items", default=ITEMS_OUT)
    ap.add_argument("--out", default=HAIKU_OUT)
    ap.add_argument("--per", type=int, default=150)
    ap.add_argument("--per_val", type=int, default=20)
    ap.add_argument("--batch", type=int, default=30)
    ap.add_argument("--model", default="haiku")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    if a.cmd == "check":
        sys.exit(0 if check(a.lexicon) else 1)
    elif a.cmd == "export":
        export_dict(a)
    elif a.cmd == "sample":
        sample(a)
    elif a.cmd == "label":
        label(a)
    elif a.cmd == "selftest":
        selftest()


if __name__ == "__main__":
    main()
