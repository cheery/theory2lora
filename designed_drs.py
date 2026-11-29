"""Meaning of a designed-language message as a DRS (discourse representation structure; Kamp & Reyle 1993),
designed_scope_plan.md step 1. No grammar change: this is what V1.9 already says.

A DRS is a box: discourse referents (entities x1.., events e1..) and conditions on them. Negation opens a sub-box.
    N M* (first mention)   new referent x: N(x), M(x) for each modifier; ~pl -> plural(x); a coined name
                           "fruit +yellow +curved ~coin" -> the one predicate fruit~yellow~curved(x)
    V M*                   new event e: V(e), M(e); ~pres / ~fut -> tense(e, pres|fut), otherwise tense(e, past)
    :role arg              role(e, arg)
    X :of Y                of(x, y)
    #k                     the same referent as the k-th item written
    +not / +never on e     not[ e and everything first mentioned inside e's arguments ]   (scope by writing order:
                           what is introduced inside a negated event exists only inside the negation)
    ? / !                  mood of the whole message

Accessibility: a referent introduced inside a negation can be referred to (#k) only from inside that negation.
    "She did not see a dragon. It was red." in one message -> the reference to the dragon is an error.
check() returns these semantic errors; the syntactic check is designed_lang.check11.

    python designed_drs.py selftest
    python designed_drs.py show --codes plainspeak/designed_v19/codes.jsonl --n 5
    python designed_drs.py stats --codes plainspeak/designed_v19/codes.jsonl
"""
import argparse
import collections
import json

import designed_lang as dl

NEG = ("not", "never", "nowhere")         # negation modifiers on an event
NEG_Q = {"no", "~no", "none", "nobody", "nothing", "noone", "no_one", "neither"}
UNIV_Q = {"~every", "everyone", "everything", "everybody"}     # V1.9u: universal (mark or lexical head)


def universal(e):
    return e["head"] in UNIV_Q or "~every" in e["mods"]   # negative quantifiers (head or modifier)
CORE = ("agent", "experiencer", "patient", "theme", "stimulus")
SPEAKER = {"i", "me", "myself"}
ADDRESSEE = {"you", "yourself"}


def neg_quantified(e):
    return e["head"] in NEG_Q or any(m in NEG_Q for m in e["mods"])


def is_negated(st, vid):
    """Negative concord (V1.9q): a clause is negated when its event has +not/+never/+nowhere OR a core argument is a
    negative quantifier ("no one", "nothing", "no" + noun); several marks in one clause are ONE negation
    ("RETURN +not :agent none" = none returned). A double negation is said otherwise (everyone came)."""
    ents = {e["id"]: e for e in st["entities"]}
    v = next(v for v in st["events"] if v["id"] == vid)
    return any(m in NEG for m in v["mods"]) or any(r in CORE and t in ents and neg_quantified(ents[t])
                                                 for r, t in v["roles"].items())


def quote_links(st):
    """Deixis in direct speech (V1.9q): inside a :quote argument, i/me = the speech event's :agent and you = its
    :recipient (innermost quote wins). Returns [(entity id, entity id)]."""
    ents = {e["id"]: e for e in st["entities"]}
    evs = {v["id"]: v for v in st["events"]}
    out = []

    def walk(vid, spk, adr, seen):
        if vid in seen:
            return
        seen.add(vid)
        for r, t in evs[vid]["roles"].items():
            if t in evs:
                if r == "quote":
                    walk(t, evs[vid]["roles"].get("agent"), evs[vid]["roles"].get("recipient"), seen)
                else:
                    walk(t, spk, adr, seen)
            elif t in ents:
                for x in (t, ents[t].get("of")):        # V2.0o: "treasure :of i" inside the quote too
                    if x not in ents:
                        continue
                    h = ents[x]["head"]
                    if h in SPEAKER and spk in ents and spk != x:
                        out.append((x, spk))
                    elif h in ADDRESSEE and adr in ents and adr != x:
                        out.append((x, adr))
    used = {t for v in st["events"] for t in v["roles"].values()}
    for v in st["events"]:
        if v["id"] not in used:
            walk(v["id"], None, None, set())
    return list(dict.fromkeys(out))
PRON = {"he", "she", "it", "they", "i", "you", "we", "me", "him", "her", "us", "them", "this", "that", "these", "those",
        "everyone", "everything", "someone", "something"}
DEF = {"the", "~the", "his", "her", "my", "your", "our", "their", "its", "this", "that", "these", "those"}
TENSE = {"~pres": "pres", "~fut": "fut"}


def writing_order(st):
    """Items (entity and event ids) in writing order, and for each event the items first written inside it."""
    ents = {e["id"]: e for e in st["entities"]}
    evs = {v["id"]: v for v in st["events"]}
    used = {t for v in st["events"] for t in v["roles"].values()} | \
        {e.get(k) for e in st["entities"] for k in ("of", "name", "that", "and")}
    order, inside = [], collections.defaultdict(list)
    stack = []

    def note(x):
        order.append(x)
        for s in stack:
            inside[s].append(x)

    def ent(x):
        note(x)
        for rel in ("of", "name"):
            t = ents[x].get(rel)
            if t is not None and t not in order:
                ent(t)
        t = ents[x].get("and")                  # V1.9a: the next group member
        if t is not None and t not in order:
            ent(t)
        t = ents[x].get("that")                 # V1.9t: the relative clause right after its head
        if t is not None and t not in order:
            event(t)

    def event(vid):
        note(vid)
        stack.append(vid)
        for r in dl.ROLES:
            t = evs[vid]["roles"].get(r)
            if t is None or t in order or dl.is_param(t):
                continue
            event(t) if t in evs else ent(t)
        stack.pop()
    for v in st["events"]:
        if v["id"] not in used and v["id"] not in order:
            event(v["id"])
    for e in st["entities"]:
        if e["id"] not in order:
            ent(e["id"])
    return order, inside


def drs(st):
    """Structure (designed_lang.parse11) -> DRS: {"refs": [...], "conds": [...], "mood": ...}; a condition is a tuple,
    ("not", box) for a negation."""
    ents = {e["id"]: e for e in st["entities"]}
    evs = {v["id"]: v for v in st["events"]}
    order, inside = writing_order(st)
    name = {}
    for x in order:
        name[x] = (f"x{sum(1 for y in name if y in ents) + 1}" if x in ents else
                   f"e{sum(1 for y in name if y in evs) + 1}")

    used = {t for v in st["events"] for t in v["roles"].values()}
    handled = set()                         # items already placed (inside an argument proposition)
    top_items = []                          # presupposed referents, accommodated globally (in writing order)

    def negated(x):
        return x in evs and is_negated(st, x)

    def presupposed(x):
        """Pronouns, names and definite or possessed noun phrases presuppose their referent: it exists even when
        mentioned inside a negation ("It wasn't perfect" - there is an it). Projected to the top box."""
        if x not in ents:
            return False
        e = ents[x]
        if universal(e) or neg_quantified(e):
            return False                        # quantified: no referent of its own to presuppose
        return e["head"] in PRON or dl.is_name(e["head"] + "/N") or any(m in DEF or m.endswith("'s") for m in e["mods"])

    def conds_of(x):
        out = []
        if x in ents:
            e = ents[x]
            head = e["head"] + ("~" + "~".join(e["coin"]) if e.get("coin") else "")
            out.append(("pred", head, name[x]))
            for m in e["mods"]:
                out.append(("plural", name[x]) if m == "~pl" else ("pred", m, name[x]))
            if e.get("of"):
                out.append(("of", name[x], name[e["of"]]))
            if e.get("name"):                                   # V1.9n: x :name «N» -> x is N
                out.append(("eq", name[x], name[e["name"]]))
            if e.get("and"):                                    # V1.9a: x :and y -> the group x + y fills x's role
                out.append(("and", name[x], name[e["and"]]))
        else:
            v = evs[x]
            out.append(("pred", v["verb"], name[x]))
            if v.get("q"):                                      # V1.9w: an embedded question
                out.append(("q", name[x]))
            tense = "past"
            for m in v["mods"]:
                if m in TENSE:
                    tense = TENSE[m]
                elif m not in NEG:
                    out.append(("pred", m, name[x]))
            out.append(("tense", name[x], tense))
            for r in dl.ROLES:
                t = v["roles"].get(r)
                if t is None:
                    continue
                if negated(t) and t not in handled:      # a negated clause as an argument is a proposition
                    nb = negbox(t)
                    handled.update([t, *inside[t]])
                    out.append(("role", r, name[x], ("not", nb)))
                else:
                    out.append(("role", r, name[x], name.get(t, t)))
        return out

    def put(b, x):
        if presupposed(x):
            top_items.append((order.index(x), name[x], conds_of(x)))
        else:
            b["refs"].append(name[x])
            b["conds"].extend(conds_of(x))

    def negbox(x):
        b = dict(refs=[], conds=[])
        put(b, x)
        inner = box_after(inside[x])
        b["refs"] += inner["refs"]
        b["conds"] += inner["conds"]
        return b

    def univ_arg(x):
        """The first universally quantified argument of event x (V1.9u), if any."""
        if x not in evs:
            return None
        for r in dl.ROLES:
            t = evs[x]["roles"].get(r)
            if t in ents and universal(ents[t]) and t not in handled:
                return t
        return None

    def univ_box(x, u):
        """'Every N that P Vs' -> [u | N(u), P] => [e | V(e), ...]: the restrictor holds u, its modifiers and its
        relative clause; the scope holds the event and everything else first written inside it."""
        restr = [u] + ([ents[u]["that"], *inside[ents[u]["that"]]] if ents[u].get("that") else [])
        A = dict(refs=[], conds=[])
        for y in restr:
            A["refs"].append(name[y])
            A["conds"].extend(conds_of(y))
        handled.update(restr)
        C = box_after([x] + [y for y in inside[x] if y not in restr])
        return ("imp", A, C)

    def box_after(items):
        b = dict(refs=[], conds=[])
        skip = set()
        for x in items:
            if x in skip or x in handled:
                continue
            if negated(x) and x not in used:
                skip |= {x, *inside[x]}
                b["conds"].append(("not", negbox(x)))
            elif (u := univ_arg(x)) is not None and x not in used:
                skip |= {x, *inside[x]}
                b["conds"].append(univ_box(x, u))
            else:
                put(b, x)
        return b
    out = box_after(order)
    top_items.sort()
    out = dict(refs=[r for _, r, _ in top_items] + out["refs"], conds=[c for _, _, cs in top_items for c in cs] + out["conds"])
    out["conds"] += [("eq", name[a], name[b]) for a, b in quote_links(st) if a in name and b in name]
    if st.get("mood"):
        out["mood"] = st["mood"]
    out["names"] = name
    return out


def show(d, indent=""):
    """Readable form: [refs | conditions], negation as ¬[...]."""
    parts = []
    for c in d["conds"]:
        if c[0] == "pred":
            parts.append(f"{c[1].replace(' ', '_')}({c[2]})")
        elif c[0] == "plural":
            parts.append(f"plural({c[1]})")
        elif c[0] == "tense":
            parts.append(f"{c[2]}({c[1]})")
        elif c[0] == "role":
            arg = "¬" + show(c[3][1]) if isinstance(c[3], tuple) else c[3]
            parts.append(f"{c[1]}({c[2]},{arg})")
        elif c[0] == "of":
            parts.append(f"of({c[1]},{c[2]})")
        elif c[0] == "not":
            parts.append("¬" + show(c[1]))
        elif c[0] == "eq":
            parts.append(f"{c[1]}={c[2]}")
        elif c[0] == "and":
            parts.append(f"and({c[1]},{c[2]})")
        elif c[0] == "q":
            parts.append(f"?({c[1]})")
        elif c[0] == "imp":
            parts.append(show(c[1]) + " ⇒ " + show(c[2]))
    mood = {"?": "? ", "!": "! "}.get(d.get("mood"), "")
    return f"{mood}[{' '.join(d['refs'])} | {', '.join(parts)}]"


def check(st):
    """Semantic errors: references to a referent that is not accessible (introduced inside a negation, referred to
    from outside it). Returns a list of strings (empty = fine)."""
    d = drs(st)
    errs = []

    def walk(b, acc):
        here = acc | set(b["refs"])
        for c in b["conds"]:
            if c[0] == "not":
                walk(c[1], here)
            else:
                for arg in c[2:] if c[0] in ("role", "of") else ():
                    if isinstance(arg, tuple):          # an argument proposition: its referents live inside it
                        walk(arg[1], here)
                        continue
                    if arg not in here and not str(arg).startswith("$"):
                        errs.append(f"{c[0]}({', '.join(map(str, c[1:]))}): {arg} is not accessible here (introduced inside a negation)")
    walk(d, set())
    return errs


def selftest():
    P = dl.parse11
    s1 = P(["see/V", "not/M", ":agent", "she/N", ":theme", "dragon/N"])
    # she is presupposed (a pronoun: exists anyway), the dragon is introduced inside the negation
    assert show(drs(s1)) == "[x1 | she(x1), ¬[e1 x2 | see(e1), past(e1), agent(e1,x1), theme(e1,x2), dragon(x2)]]", show(drs(s1))
    assert check(s1) == []
    # the dragon referred to from outside the negation: not accessible
    s2 = P(["see/V", "not/M", ":agent", "she/N", ":theme", "dragon/N", "be/V", ":theme", "#3", ":attribute", "red/N"])
    assert check(s2) and "x2" in check(s2)[0], check(s2)
    # the dragon introduced first, in a positive event: fine
    s3 = P(["be/V", ":theme", "dragon/N", "see/V", "not/M", ":agent", "she/N", ":theme", "#2"])
    assert check(s3) == [], check(s3)
    assert show(drs(s3)) == "[x2 e1 x1 | she(x2), be(e1), past(e1), theme(e1,x1), dragon(x1), ¬[e2 | see(e2), past(e2), agent(e2,x2), theme(e2,x1)]]", show(drs(s3))
    # a definite noun phrase is presupposed too ("it wasn't perfect, but it was theirs")
    s3b = P(["be/V", "not/M", ":theme", "ship/N", "the/M", ":attribute", "perfect/N", "be/V", ":theme", "#2", ":attribute", "his/N"])
    assert check(s3b) == [], check(s3b)
    # a negated clause as an argument is a proposition: shout(e1, topic: not[give up])
    s3c = P(["shout/V", ":agent", "they/N", ":topic", "give/V", "~fut/M", "up/M", "not/M", ":agent", "we/N"])
    assert show(drs(s3c)) == "[x1 x2 e1 | they(x1), we(x2), shout(e1), past(e1), agent(e1,x1), topic(e1,¬[e2 | give(e2), up(e2), fut(e2), agent(e2,x2)])]", show(drs(s3c))
    assert check(s3c) == [], check(s3c)
    # tense, plural, coined name, :of, mood
    s4 = P(["?", "eat/V", "~fut/M", ":agent", "«Mia»/N", ":theme", "fruit/N", "yellow/M", "~coin", "~pl/M", ":of", "tree/N"])
    t = show(drs(s4))
    assert t == "? [x1 e1 x2 x3 | «Mia»(x1), eat(e1), fut(e1), agent(e1,x1), theme(e1,x2), fruit~yellow(x2), plural(x2), of(x2,x3), tree(x3)]", t
    # a nested event inside a negated one belongs to the negation
    s5 = P(["want/V", "not/M", ":agent", "she/N", ":theme", "go/V", ":agent", "#2", ":goal", "school/N"])
    assert show(drs(s5)).startswith("[x1 | she(x1), ¬[e1 e2 x2 |"), show(drs(s5))
    # V1.9q: negative concord - "none returned" written with +not and a negative quantifier is ONE negation
    s6 = P(["return/V", "not/M", ":agent", "none/N"])
    assert is_negated(s6, s6["events"][0]["id"])
    assert show(drs(s6)).count("¬") == 1, show(drs(s6))
    s7 = P(["stop/V", "~fut/M", ":agent", "nothing/N", ":theme", "i/N"])
    assert is_negated(s7, s7["events"][0]["id"])
    s7b = P(["begin/V", ":agent", "he/N", ":instrument", "money/N", "no/M"])       # "with no money": not the clause
    assert not is_negated(s7b, s7b["events"][0]["id"])
    # V1.9q: direct speech - i inside :quote is the speaker, you the addressee; :topic keeps the narrator's i
    s8 = P(["say/V", ":agent", "dragon/N", ":recipient", "girl/N", ":quote", "take/V", ":agent", "i/N", ":theme", "you/N"])
    assert ("eq", "x3", "x1") in drs(s8)["conds"] and ("eq", "x4", "x2") in drs(s8)["conds"], show(drs(s8))
    s9 = P(["remind/V", ":agent", "shadow/N", ":topic", "be/V", ":theme", "i/N", ":attribute", "shape/N"])
    assert not quote_links(s9)
    # V1.9t: "the man who ran smiled": the relative clause restricts the man; "the man who did not come" is negated
    s10 = P(["smile/V", ":agent", "man/N", ":that", "run/V", ":agent", "#2", ";"])
    assert show(drs(s10)) == "[e1 x1 e2 | smile(e1), past(e1), agent(e1,x1), man(x1), run(e2), past(e2), agent(e2,x1)]", show(drs(s10))
    s11 = P(["smile/V", ":agent", "man/N", ":that", "come/V", "not/M", ":agent", "#2", ";"])
    assert "¬[e2 | come(e2)" in show(drs(s11)), show(drs(s11))
    # V1.9u: "every cat that purred slept" -> [x | cat(x), purr(e2), agent(e2,x)] => [e1 | sleep(e1), agent(e1,x)]
    s12 = P(["sleep/V", ":agent", "cat/N", "~every/M", ":that", "purr/V", ":agent", "#2", ";"])
    t12 = show(drs(s12))
    assert t12 == "[ | [x1 e2 | cat(x1), ~every(x1), purr(e2), past(e2), agent(e2,x1)] ⇒ [e1 | sleep(e1), past(e1), agent(e1,x1)]]", t12
    s13 = P(["bark/V", ":agent", "dog/N", "~no/M"])           # "no dog barked": negation by concord
    assert show(drs(s13)).startswith("[ | ¬["), show(drs(s13))
    print("selftest ok")


def stats(a):
    n = neg = bad = 0
    ex = []
    for line in open(a.codes):
        r = json.loads(line)
        if a.split and r.get("split") != a.split:
            continue
        try:
            st = dl.parse11(r["code"])
        except dl.ParseError:
            continue
        n += 1
        d = drs(st)
        neg += any(c[0] == "not" for c in d["conds"]) or "not" in json.dumps(d["conds"])
        errs = check(st)
        if errs:
            bad += 1
            if len(ex) < a.n:
                ex.append((r["text"], dl.show11(r["code"]), errs[0]))
    print(f"{n} messages; with a negation {neg} ({neg / n:.1%}); accessibility errors {bad} ({bad / n:.2%})")
    for t, c, e in ex:
        print(f"  {t}\n    {c}\n    {e}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["selftest", "show", "stats"])
    ap.add_argument("--codes", default="plainspeak/designed_v19/codes.jsonl")
    ap.add_argument("--split", default="")
    ap.add_argument("--n", type=int, default=8)
    a = ap.parse_args()
    dl.set_version("1.9")
    if a.cmd == "selftest":
        return selftest()
    if a.cmd == "stats":
        return stats(a)
    for i, line in enumerate(open(a.codes)):
        if i >= a.n:
            break
        r = json.loads(line)
        print(r["text"], "\n  ", dl.show11(r["code"]), "\n  ", show(drs(dl.parse11(r["code"]))))


if __name__ == "__main__":
    main()
