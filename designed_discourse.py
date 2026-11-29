"""Discourse registry for V1.9r (designed_scope_plan.md §4.2, seam 1 in language_experiment3.md "Saumat"):
reference across the messages of a story.

"@ fox/N" (head "@fox" after parsing) refers to a referent already introduced in the story. The harness keeps a
registry of referents in story order: every entity a message introduces (first mention, not a pronoun, not a
quantifier like "nothing/everyone", not a predicate (:attribute only: "he was curious"), not introduced inside a
negation - DRS accessibility) gets an entry with its head,
its modifiers and its name (:name «N», or a quoted head). Resolution of "@ N M*": the referents whose head is N (or
whose name is N); if several, those whose modifiers include all of M* (otherwise M* is new information); exactly one
must remain (the user's choice 2026-11-24: readable
handles "@ girl", "@ fox +red", disambiguated by the language's own nouns and modifiers, not numbers). A name
mentioned again («Mia») is the same referent as before. Pronouns stay words: unresolved.

    python designed_discourse.py selftest
    python designed_discourse.py stats --stories plainspeak/stories_v19r/val/stories.jsonl
"""
import argparse
import collections
import json

import designed_drs as dd
import designed_lang as dl

QUANT = {"nothing", "everything", "something", "anything", "everyone", "someone", "anyone", "nobody", "none",
         "everybody", "somebody", "no_one", "noone", "one", "other", "another", "each", "all", "many", "some"}


class Referent:
    def __init__(self, rid, head, mods, name, at, owner=None):
        self.id, self.head, self.mods, self.name, self.at = rid, head, set(mods), name, at   # at = (message, entity)
        self.owner = owner      # V2.0o: the referent of its ":of" (a Referent, or "pron:she" for an open pronoun)

    def words(self):
        return {self.head} | ({dl.unquote(self.name + "/N").lower()} if self.name else set())

    def __repr__(self):
        return f"R{self.id}({self.head}{'+' + '+'.join(sorted(self.mods)) if self.mods else ''}" \
               f"{' «' + dl.unquote(self.name + '/N') + '»' if self.name else ''})"


def name_word(name):
    """The name as a word; tolerates a writer's malformed name (unclosed «Anne, or unquoted ':name it')."""
    t = name + "/N"
    if t.startswith(dl.QUOTE) and dl.UNQUOTE in t:
        return dl.unquote(t).lower()
    return t[len(dl.QUOTE) if t.startswith(dl.QUOTE) else 0:].split("/")[0].lower()


class Registry:
    def __init__(self):
        self.refs = []

    def match(self, head, mods, owner=None):
        """Referents an "@ head mods" can mean: those with the head (or name); modifiers narrow only when the head
        alone is ambiguous (otherwise they are new information about the referent). V2.0o: so does the owner
        ("@ heart :of «Rita»": Rita's heart), as the possessive modifier "+her" did before."""
        out = [r for r in self.refs if r.head == head or (r.name and name_word(r.name) == head)]
        if len(out) > 1:                        # '~the' is grammar, not a description: it does not narrow
            out = [r for r in out if set(m for m in mods if m != "~the") <= r.mods]
        if len(out) > 1 and owner is not None:
            own = [r for r in out if r.owner is owner or (isinstance(owner, str) and r.owner == owner)]
            out = own or out                    # an open pronoun owner ("pron:she") may be any of them
        return out

    def by_name(self, q):
        return [r for r in self.refs if r.name == q or r.head == q]

    def add(self, head, mods, name, at, owner=None):
        r = Referent(len(self.refs) + 1, head, mods, name, at, owner)
        self.refs.append(r)
        return r


def introduced_in_negation(st):
    """Entities first written inside a negated event's arguments (they do not exist outside the negation)."""
    order, inside = dd.writing_order(st)
    out = set()
    for v in st["events"]:
        if dd.is_negated(st, v["id"]):
            out |= set(inside[v["id"]])
    return out


def resolve_story(codes):
    """codes: the messages of a story in order. Returns (per message {entity id: Referent or None}, errors, registry).
    errors: (message index, text) for an @-reference with no or several referents, or an unparsable message."""
    reg = Registry()
    per, errs = [], []
    for k, code in enumerate(codes):
        try:
            st = dl.parse11(code)
        except dl.ParseError as e:
            per.append({})
            errs.append((k, f"not well formed: {e}"))
            continue
        ents = {e["id"]: e for e in st["entities"]}
        names = {e["id"]: ents[e["name"]]["head"] for e in st["entities"] if e.get("name") in ents}
        name_ents = {e["name"] for e in st["entities"] if e.get("name")}
        neg = introduced_in_negation(st)
        pred = {t for v in st["events"] for r, t in v["roles"].items() if r == "attribute"} - \
            {t for v in st["events"] for r, t in v["roles"].items() if r != "attribute"}   # predicates, not things
        order, _ = dd.writing_order(st)
        seq = []                                    # V2.0o: an entity's :of target first (it narrows "@ N :of X")
        for y in [y for y in order if y in ents]:
            t = ents[y].get("of")
            if t in ents and t not in seq and t != y:
                seq.append(t)
            if y not in seq:
                seq.append(y)
        m = {}

        def owner_of(e):
            t = e.get("of")
            if t not in ents:
                return None
            if m.get(t) is not None:
                return m[t]
            return "pron:" + ents[t]["head"] if ents[t]["head"] in dd.PRON else None
        for x in seq:
            e = ents[x]
            h = e["head"]
            if x in name_ents:                      # the name entity itself: same referent as its bearer
                continue
            if h.startswith(dl.AT):
                ow = owner_of(e)
                c = reg.match(h[len(dl.AT):], e["mods"], ow)
                if len(c) == 1:
                    m[x] = c[0]
                    c[0].mods |= set(e["mods"])
                    if c[0].owner is None and ow is not None:
                        c[0].owner = ow
                else:
                    m[x] = None
                    errs.append((k, f"@{h[len(dl.AT):]} {'+'.join(e['mods'])}: "
                                    f"{'no referent' if not c else 'ambiguous: ' + ', '.join(map(repr, c))}"))
                continue
            q = names.get(x) or (h if dl.is_name(h + "/N") else None)   # borrowed words are not names
            if q:                                   # a name: the same referent wherever it is mentioned
                old = reg.by_name(q)
                if old:
                    m[x] = old[0]
                    if not dl.is_name(h + "/N") and old[0].head.startswith(dl.QUOTE):
                        old[0].head = h             # «Mia» first, "girl :name «Mia»" later: learn the noun
                    continue
                m[x] = None if x in neg else reg.add(h, e["mods"], q, (k, x))
                continue
            if h in dd.PRON or h in QUANT or x in neg or x in pred or dd.neg_quantified(e) or "~gen" in e["mods"] \
                    or dd.universal(e) or h == "_":         # generics, universals and question gaps: no referent
                m[x] = None
                continue
            m[x] = reg.add(h, e["mods"], None, (k, x), owner_of(e))
        per.append(m)
    return per, errs, reg


def stats(a):
    S = [json.loads(l) for l in open(a.stories)]
    n = n_at = n_pron = 0
    errs = collections.Counter()
    ex = []
    for st in S:
        codes = [s["code"] for s in st["sentences"]]
        per, er, _ = resolve_story(codes)
        for k, c in enumerate(codes):
            n += 1
            n_at += sum(t == dl.AT for t in c)
            n_pron += sum(t.endswith("/N") and t[:-2] in dd.PRON for t in c)
        for k, e in er:
            errs[e.split(":")[0] if e.startswith("not") else ("ambiguous" if "ambiguous" in e else "no referent")] += 1
            if len(ex) < a.n:
                ex.append((st["sentences"][k]["text"], dl.show11(codes[k]), e))
    print(f"{len(S)} stories, {n} messages: @-references {n_at}, pronouns left {n_pron}; errors {dict(errs)}")
    for t, c, e in ex:
        print(f"  {t}\n    {c}\n    {e}")


def selftest():
    dl.set_version("1.7")
    story = [["find/V", ":agent", "girl/N", ":name", "«Mia»/N", ":theme", "fox/N", "red/M"],
             ["give/V", ":agent", "@", "girl/N", ":theme", "apple/N", ":recipient", "@", "fox/N"],
             ["see/V", ":agent", "«Mia»/N", ":theme", "fox/N", "grey/M"],
             ["eat/V", ":agent", "@", "fox/N", ":theme", "@", "apple/N"],
             ["eat/V", ":agent", "@", "fox/N", "grey/M"],
             ["see/V", "not/M", ":agent", "she/N", ":theme", "dragon/N"],
             ["fly/V", ":agent", "@", "dragon/N"]]
    per, errs, reg = resolve_story(story)
    assert [r.head for r in reg.refs] == ["girl", "fox", "apple", "fox"], reg.refs
    assert per[1]["e1"].head == "girl" and per[1]["e3"] is reg.refs[1], per[1]
    assert per[2]["e1"] is reg.refs[0]                      # «Mia» again = the girl
    assert [k for k, _ in errs] == [3, 6], errs             # two foxes: "@ fox" ambiguous; the dragon was negated
    assert per[3]["e2"] is reg.refs[2]                      # @ apple
    assert per[4]["e1"] is reg.refs[3]                      # @ fox +grey: unique
    # V2.0o: the owner narrows like a modifier
    st2 = [["see/V", ":agent", "«Rita»/N", ":theme", "heart/N", ":of", "#2"],
           ["see/V", ":agent", "«Leo»/N", ":theme", "heart/N", ":of", "#2"],
           ["beat/V", ":agent", "@", "heart/N", ":of", "«Rita»/N"],
           ["beat/V", ":agent", "@", "heart/N"]]
    per, errs, reg = resolve_story(st2)
    assert per[2]["e1"] is reg.refs[1] and [k for k, _ in errs] == [3], (per[2], errs)
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["selftest", "stats"])
    ap.add_argument("--stories", default="plainspeak/stories_v19r/val/stories.jsonl")
    ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--version", default="1.7")
    a = ap.parse_args()
    dl.set_version(a.version)
    selftest() if a.cmd == "selftest" else stats(a)


if __name__ == "__main__":
    main()
