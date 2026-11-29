"""Reference grammar: designed_grammar.md. Designed language V1 (language_experiment3.md, step 1): a deterministic, checkable code for the meaning structures
of plainspeak_decompose.py (entities, events, roles), with a lexicon of one symbol per lemma.

Grammar (tokens; every message has exactly one parse):

    message := item+
    item    := event | np                     top-level events (not used inside another event) in the
                                              decomposition's order, then entities no event uses
    event   := "(" VERB vmod* (ROLE arg)* ")" roles in the fixed order ROLES, each at most once
    np      := "[" HEAD emod* "]"
    arg     := np | event | REF               REF "#k" = the k-th item written so far (entities and events counted
                                              together, 1-based, in writing order); used when an entity or event
                                              occurs a second time
    ROLE    := ":agent" | ":patient" | ...    14 role markers
    VERB, HEAD, emod, vmod := lexicon entries (lemma strings, may contain spaces: "give up")

The structure is (entities, events) without ids and English phrases. canon() gives the canonical form of a
decomposition (ids renumbered in writing order, roles in fixed order); parse(encode(x)) == canon(x) is checked for
every sentence. A decomposition is rejected (not encodable) only if its events form a cycle.

    python designed_lang.py build --decomp plainspeak/decomp_haiku.jsonl --out plainspeak/designed_v1
    python designed_lang.py show --out plainspeak/designed_v1 --n 5
    python designed_lang.py selftest
"""
import argparse
import collections
import json
import os
import random
import re
import zlib

ROLES = ["agent", "experiencer", "patient", "theme", "recipient", "stimulus", "attribute", "topic", "instrument",
         "companion", "source", "goal", "location", "time",
         "cause", "condition", "purpose", "concession",   # V1.9c: subordinate clauses as roles (designed_scope_plan.md)
         "quote"]       # V1.9q: direct speech or thought; inside it i/me/my = the :agent, you/your = the :recipient
                        # (:topic stays indirect: deixis from the narrator)
OPEN_E, CLOSE_E, OPEN_N, CLOSE_N = "(", ")", "[", "]"
ROLE_TOK = {r: ":" + r for r in ROLES}
TOK_ROLE = {v: k for k, v in ROLE_TOK.items()}
MAX_REF = 64
STRUCT = [OPEN_E, CLOSE_E, OPEN_N, CLOSE_N] + [ROLE_TOK[r] for r in ROLES] + [f"#{k}" for k in range(1, MAX_REF + 1)]


class ParseError(ValueError):
    pass


QUOTE, UNQUOTE = "«", "»"                   # quotation: a proper name written as itself, «Gilbert»/N


def quote(name, cls="N"):
    return f"{QUOTE}{name.strip()}{UNQUOTE}/{cls}"


# V1.12 (designed_grammar.md §12): a quotation is either a NAME (capitalized: «Mia»/N, an individual) or a BORROWED
# word (lowercase, any class: «nutrient»/N, «scrub»/V, «stain-resistant»/M), copied from the English when the
# lexicon has no symbol for it. The writer opens a quote with the class's own mark (« for N, «V, «M), so the grammar
# mask and the decoder know the class.
QUOTE_OPEN = {"N": QUOTE, "V": QUOTE + "V", "M": QUOTE + "M"}


def is_name(t):
    """A quoted proper name (capitalized), not a borrowed word."""
    return is_quoted(t) and unquote(t)[:1].isupper()


def is_quoted(t):
    return t.startswith(QUOTE) and UNQUOTE in t


def unquote(t):
    return t[len(QUOTE):t.index(UNQUOTE)]


PARAM = "$"                                 # definitions: "$agent" = the argument the defined verb gets as its agent


def is_param(t):
    return isinstance(t, str) and t.startswith(PARAM) and t[1:] in ROLES


def lemma(s):
    """Lexicon form: lowercase, single spaces, no structural characters. A quotation is kept as it is."""
    s = re.sub(r"\s+", " ", str(s).strip())
    if s.startswith(QUOTE):
        return s
    s = s.lower()
    return re.sub(r"[()\[\]#:]", "", s).strip()


def is_lexeme(t):
    return bool(t) and t not in STRUCT and t[0] not in "()[]#:"


# ============================================================================ encode

def encode(d):
    """Decomposition (entities, events with ids) -> token list. Raises ValueError on a cycle."""
    ents = {e["id"]: e for e in d["entities"]}
    evs = {v["id"]: v for v in d["events"]}
    used = {t for v in d["events"] for t in v["roles"].values() if t in evs}
    out, written = [], {}                       # id -> its item number (1-based) once written

    def write_np(eid):
        e = ents[eid]
        written[eid] = len(written) + 1
        out.extend([OPEN_N, lemma(e["head"])] + [lemma(m) for m in e.get("mods", []) if lemma(m)] + [CLOSE_N])

    def write_event(vid, stack):
        if vid in stack:
            raise ValueError(f"cycle through {vid}")
        v = evs[vid]
        written[vid] = len(written) + 1
        out.extend([OPEN_E, lemma(v["verb"])] + [lemma(m) for m in v.get("mods", []) if lemma(m)])
        for r in ROLES:
            if r not in v["roles"]:
                continue
            t = v["roles"][r]
            out.append(ROLE_TOK[r])
            if t in written:
                if written[t] > MAX_REF:
                    raise ValueError("too many items for REF")
                out.append(f"#{written[t]}")
            elif t in evs:
                write_event(t, stack | {vid})
            else:
                write_np(t)
        out.append(CLOSE_E)

    for v in d["events"]:
        if v["id"] not in used and v["id"] not in written:
            write_event(v["id"], frozenset())
    for v in d["events"]:                       # events used only inside a cycle never get written as roots
        if v["id"] not in written:
            raise ValueError(f"cycle: {v['id']} unreachable from a top-level event")
    for e in d["entities"]:
        if e["id"] not in written:
            write_np(e["id"])
    return out


# ============================================================================ parse

def parse(toks):
    """Token list -> canonical structure {"entities": [...], "events": [...]} with ids e1.., v1.. in writing order.
    Raises ParseError with the position on any violation of the grammar."""
    toks = list(toks)
    pos = 0
    items = []                                  # ids in writing order
    ents, evs = [], []
    open_ev, top_ev = [], set()                 # events being written; events written at top level

    def peek():
        return toks[pos] if pos < len(toks) else None

    def take(what):
        nonlocal pos
        if pos >= len(toks):
            raise ParseError(f"end of message, expected {what}")
        pos += 1
        return toks[pos - 1]

    def lexeme(what):
        t = take(what)
        if not is_lexeme(t):
            raise ParseError(f"token {pos - 1} {t!r}: expected {what}")
        return t

    def np():
        take("[")
        head = lexeme("head")
        mods = []
        while peek() is not None and peek() != CLOSE_N:
            mods.append(lexeme("entity modifier or ]"))
        take("]")
        ents.append(dict(id=f"e{len(ents) + 1}", head=head, mods=mods))
        items.append(ents[-1]["id"])
        return ents[-1]["id"]

    def event():
        take("(")
        verb = lexeme("verb")
        vid = f"v{len(evs) + 1}"
        ev = dict(id=vid, verb=verb, mods=[], roles={})
        evs.append(ev)
        items.append(vid)
        open_ev.append(vid)
        while is_lexeme(peek()):
            ev["mods"].append(take("event modifier"))
        last = -1
        while peek() in TOK_ROLE:
            r = TOK_ROLE[take("role")]
            k = ROLES.index(r)
            if k <= last:
                raise ParseError(f"token {pos - 1} {ROLE_TOK[r]!r}: roles out of order or repeated")
            last = k
            ev["roles"][r] = arg()
        t = take(")")
        if t != CLOSE_E:
            raise ParseError(f"token {pos - 1} {t!r}: expected role or )")
        open_ev.pop()
        return vid

    def arg():
        t = peek()
        if t == OPEN_N:
            return np()
        if t == OPEN_E:
            return event()
        if t is not None and t.startswith("#") and t[1:].isdigit():
            take("ref")
            k = int(t[1:])
            if not 1 <= k <= len(items):
                raise ParseError(f"token {pos - 1} {t!r}: reference to item {k}, only {len(items)} written")
            x = items[k - 1]
            if x in open_ev:
                raise ParseError(f"token {pos - 1} {t!r}: an event cannot contain itself")
            if x in top_ev:      # canonical form: an event used by another one is written inside it, not at top
                raise ParseError(f"token {pos - 1} {t!r}: reference to a top-level event")
            return x
        raise ParseError(f"token {pos} {t!r}: expected [ ( or #k")

    if not toks:
        raise ParseError("empty message")
    seen_np = False
    while pos < len(toks):
        t = peek()
        if t == OPEN_E:
            if seen_np:
                raise ParseError(f"token {pos}: top-level event after an unused entity")
            top_ev.add(event())
        elif t == OPEN_N:
            np(); seen_np = True
        else:
            raise ParseError(f"token {pos} {t!r}: expected ( or [ at top level")
    return dict(entities=ents, events=evs)


def check(toks):
    """None if the message is well formed, else the error text."""
    try:
        parse(toks)
        return None
    except ParseError as e:
        return str(e)


def canon(d):
    """Canonical structure of a decomposition: the parse of its encoding is defined to be this. Computed
    independently of encode() (same writing-order rules), so the round trip actually tests both."""
    ents = {e["id"]: e for e in d["entities"]}
    evs = {v["id"]: v for v in d["events"]}
    used = {t for v in d["events"] for t in v["roles"].values() if t in evs} | \
        {e["that"] for e in d["entities"] if e.get("that")}            # relative clauses are not top level
    order = []

    def visit_ent(x):
        order.append(x)
        t = ents[x].get("name")                 # V1.9n: "girl :name «Mia»"
        if t is not None and t not in order:
            visit_ent(t)
        t = ents[x].get("that")                 # V1.9t: its relative clause
        if t is not None and t not in order:
            visit_event(t)
        t = ents[x].get("of")                   # V1.3 / V2.0o: "friend :name «Anne» :that ... ; :of «Kim»"
        if t is not None and t not in order:
            visit_ent(t)
        t = ents[x].get("and")                  # V1.9a: the next member of its group
        if t is not None and t not in order:
            visit_ent(t)

    def visit_event(vid):
        order.append(vid)
        for r in ROLES:
            t = evs[vid]["roles"].get(r)
            if t is None or t in order or is_param(t):
                continue
            if t in evs:
                visit_event(t)
            else:
                visit_ent(t)
    for v in d["events"]:
        if v["id"] not in used and v["id"] not in order:
            visit_event(v["id"])
    for e in d["entities"]:
        if e["id"] not in order:
            visit_ent(e["id"])
    eid = {x: f"e{k + 1}" for k, x in enumerate(x for x in order if x in ents)}
    vid = {x: f"v{k + 1}" for k, x in enumerate(x for x in order if x in evs)}
    new = eid | vid
    out_e = [dict(id=eid[x], head=lemma(ents[x]["head"]),
                  **({"coin": [lemma(m) for m in ents[x]["coin"]]} if ents[x].get("coin") else {}),
                  mods=[lemma(m) for m in ents[x].get("mods", []) if lemma(m)],
                  **({"of": new_of} if (new_of := eid.get(ents[x].get("of"))) else {}),
                  **({"name": new_nm} if (new_nm := eid.get(ents[x].get("name"))) else {}),
                  **({"that": new_th} if (new_th := vid.get(ents[x].get("that"))) else {}),
                  **({"and": new_and} if (new_and := eid.get(ents[x].get("and"))) else {}))
             for x in order if x in ents]
    out_v = [dict(id=vid[x], verb=lemma(evs[x]["verb"]), mods=[lemma(m) for m in evs[x].get("mods", []) if lemma(m)],
                  roles={r: (t if is_param(t) else new[t]) for r in ROLES if (t := evs[x]["roles"].get(r)) is not None},
                  **({"q": True} if evs[x].get("q") and x in used else {}))
             for x in order if x in evs]
    out = dict(entities=out_e, events=out_v)
    if d.get("mood") in MOODS:
        out["mood"] = d["mood"]
    return out


def same(a, b):
    return a["entities"] == b["entities"] and a["events"] == b["events"] and a.get("mood") == b.get("mood")



# ============================================================================ V1.1: no brackets

# Lexemes carry a word class: N (entity head), V (verb), M (modifier; after a verb it modifies the event, after a noun
# the entity). Tokens are "lemma/N", "lemma/V", "lemma/M"; a lemma used in two classes is two symbols ("her/M" the
# possessive, "her/N" the object pronoun). Grammar:
#
#     message := event* np*
#     event   := V M* (ROLE arg)* [END]
#     np      := N M*
#     arg     := np | event | REF
#
# The parser attaches a ROLE to the innermost open event that can still take it (roles in the fixed order ROLES);
# events it cannot take are closed implicitly, and a V or N outside an argument closes every open event. END (";")
# closes the innermost open event and is written only where the parse would otherwise differ (an elidable terminator,
# like Lojban's "vau"/"kei"). parse11 accepts superfluous ENDs; canonical11 also requires the minimal form.

END = ";"
OF = ":of"                                  # V1.3: entity -> entity relation, written after the entity's modifiers
AT = "@"                                    # V1.9r: "@ fox/N" = the fox already introduced in the story (discourse
                                            # registry, designed_discourse.py); entity head "@fox"
AND = ":and"                                # V1.9a: coordination, written last in a noun phrase: "X :and Y" is
                                            # the group {X, Y} (a list chains: X :and Y :and Z); members keep
                                            # their own modifiers, :name and :that
THAT = ":that"                              # V1.9t: relative clause of an entity, written last in its noun phrase;
                                            # the clause refers to the head with #k: "man :that RUN :agent #2"
NAME = ":name"                              # V1.9n: an entity's name, written after its modifiers (and :of):
                                            # "girl :name «Mia»", "sister +his :name «Lena»" (apposition, "named X")
MOODS = ("?", "!")                          # V1.4: sentence mood as the first token; a statement is unmarked
COIN = "~coin"                              # V1.8: closes a coined name: "fruit +yellow +curved ~coin +red"
LOOSE = "::"                                # V2.0: marks an entity no event uses (bare entities are arguments)
# V2.0 (compression): an argument without a role marker fills the default slot of the innermost open event that has
# one: agent if the event has no role yet, theme right after its agent. Role markers are written only where the
# default would read differently. Set per process from the lexicon version (set_version).
GRAMMAR = dict(defaults=False, boundary=False)


def set_version(v):
    GRAMMAR["defaults"] = str(v) >= "2"
    # V2.1: no unmarked argument directly after a noun phrase (the V2.0 listener read "V N N" as one phrase, e.g.
    # "FOLLOW bird king" -> "the king's bird"); the role marker stays there as the phrase boundary
    GRAMMAR["boundary"] = str(v) >= "2.1"
CLASSES = ("N", "V", "M")
STRUCT11 = [END] + [ROLE_TOK[r] for r in ROLES] + [f"#{k}" for k in range(1, MAX_REF + 1)] + [OF, *MOODS, LOOSE, COIN,
                                                                                                NAME, AT, THAT, AND]


def lex11(word, cls):
    return f"{lemma(word)}/{cls}"


def cls_of(t):
    if t and "/" in t and t.rsplit("/", 1)[1] in CLASSES and t[0] not in ":#;":
        return t.rsplit("/", 1)[1]
    return None


def encode11(d):
    """Structure -> V1.1 tokens: V1 order without brackets, END after every nested event, then each END dropped
    (left to right) when the message still parses to the same structure."""
    c = canon(d)
    ents = {e["id"]: e for e in c["entities"]}
    evs = {v["id"]: v for v in c["events"]}
    used = {t for v in c["events"] for t in v["roles"].values() if t in evs} | \
        {e["that"] for e in c["entities"] if e.get("that")}
    out, written = [], {}

    def np(eid):
        written[eid] = len(written) + 1
        h = ents[eid]["head"]
        if h.startswith(AT):
            out.append(AT)
            h = h[len(AT):]
        out.append(lex11(h, "N"))
        if ents[eid].get("coin"):
            out.extend([lex11(m, "M") for m in ents[eid]["coin"]] + [COIN])
        out.extend([lex11(m, "M") for m in ents[eid]["mods"]])
        t = ents[eid].get("name")
        if t is not None:
            out.append(NAME)
            if t in written:
                out.append(f"#{written[t]}")
            else:
                np(t)
        if ents[eid].get("that"):                # V1.9t: the relative clause, closed like a nested event
            out.append(THAT)
            event(ents[eid]["that"], True)
        t = ents[eid].get("of")
        if t is not None:
            out.append(OF)
            if t in written:
                out.append(f"#{written[t]}")
            else:
                np(t)
        if ents[eid].get("and"):                 # V1.9a: the next member (a new noun phrase)
            out.append(AND)
            np(ents[eid]["and"])

    def event(vid, nested):
        v = evs[vid]
        written[vid] = len(written) + 1
        out.extend([lex11(v["verb"], "V")] + [lex11(m, "M") for m in v["mods"]])
        for r, t in v["roles"].items():
            out.append(ROLE_TOK[r])
            if is_param(t):
                out.append(t)
            elif t in written:
                out.append(f"#{written[t]}")
            elif t in evs:
                if evs[t].get("q"):
                    out.append("?")             # V1.9w: embedded question
                event(t, True)
            else:
                np(t)
        if nested:
            out.append(END)
    if c.get("mood"):
        out.append(c["mood"])
    for v in c["events"]:
        if v["id"] not in used:
            event(v["id"], False)
    for e in c["entities"]:
        if e["id"] not in written:
            if GRAMMAR["defaults"]:
                out.append(LOOSE)
            np(e["id"])

    def reads_same(trial):
        try:
            return same(parse11(trial, params=True), c)
        except ParseError:
            return False
    if GRAMMAR["defaults"]:                     # drop role markers the default slots make redundant
        i = 0
        while i < len(out):
            if out[i] in (ROLE_TOK["agent"], ROLE_TOK["theme"]) and reads_same(out[:i] + out[i + 1:]):
                out = out[:i] + out[i + 1:]
                continue
            i += 1
    i = 0
    while i < len(out):
        if out[i] == END:
            trial = out[:i] + out[i + 1:]
            try:
                ok = same(parse11(trial, params=True), c)
            except ParseError:
                ok = False
            if ok:
                out = trial
                continue
        i += 1
    return out


def parse11(toks, partial=False, params=False):
    """partial=True: toks is a prefix; succeeds iff it can still be completed to a well-formed message (every
    prefix that passes can be: a missing argument takes any N, and no other rule looks ahead).
    params=True: the body of a verb definition, where "$role" may stand as an event argument (parse_def)."""
    toks = list(toks)
    if not toks and not partial:
        raise ParseError("empty message")
    ents, evs, items = [], [], []
    stack = []                                  # open events: [event dict, last role rank, still taking mods]
    top_ev, seen_np = set(), False
    cur_np, want = None, None                   # entity taking modifiers; (event, role) waiting for its argument

    def new_np(head):
        e = dict(id=f"e{len(ents) + 1}", head=head, mods=[])                     # "coin" key added by ~coin
        ents.append(e); items.append(e["id"])
        return e

    def new_event(verb, owner=None):
        v = dict(id=f"v{len(evs) + 1}", verb=verb, mods=[], roles={})
        evs.append(v); items.append(v["id"]); stack.append([v, -1, True, owner])
        return v
    mood, loose = None, False
    D = GRAMMAR["defaults"]

    def unmarked(i, t):                         # V2.0: attach an argument to the innermost open default slot
        while stack and stack[-1][1] not in (-1, 0):
            stack.pop()
        if not stack:
            raise ParseError(f"token {i} {t!r}: no open event has a free default slot")
        role = "agent" if stack[-1][1] == -1 else "theme"
        stack[-1][1], stack[-1][2] = ROLES.index(role), False
        return stack[-1][0], role

    def put(x):                                 # fill the waiting argument slot
        if want[1] in ("of", "name", "and"):
            want[0][want[1]] = x
        else:
            want[0]["roles"][want[1]] = x
    at = False                                  # V1.9r: '@' read, its noun comes next
    qnext = False                               # V1.9w: '?' read inside the message, a clause comes next
    for i, t in enumerate(toks):
        k = cls_of(t)
        if at and (k != "N" or is_name(t)):            # V1.12: a borrowed noun may be re-mentioned
            raise ParseError(f"token {i} {t!r}: '@' must be followed by a noun of the language")
        if t == AT and qnext:
            raise ParseError(f"token {i} '@': an embedded '?' must be followed by its clause's verb")
        if t == AT:                                 # wherever a noun may stand
            if want is not None and want[1] in ("name", "that"):
                raise ParseError(f"token {i} '@': not allowed after {want[1]}")
            if want is None and D and not loose and GRAMMAR["boundary"] and cur_np is not None:
                raise ParseError(f"token {i} '@': two noun phrases in a row need a role marker between them")
            if want is None and D and not loose:
                while stack and stack[-1][1] not in (-1, 0):
                    stack.pop()
                if not stack:
                    raise ParseError(f"token {i} '@': no open event has a free default slot")
            at = True
            continue
        if t in MOODS:
            if i == 0:
                mood = t
                continue
            if t == "?" and want is not None and want[1] in ROLES and not qnext:   # V1.9w: an embedded question
                qnext = True                        # ("she asked :quote ? COME :agent _"); its verb comes next
                continue
            raise ParseError(f"token {i} {t!r}: mood as the first token, or '?' right after a role marker")
        if qnext and k != "V":
            raise ParseError(f"token {i} {t!r}: an embedded '?' must be followed by its clause's verb")
        if loose and k != "N":
            raise ParseError(f"token {i} {t!r}: '::' must be followed by an entity")
        if t == LOOSE:
            if not D or want is not None:
                raise ParseError(f"token {i} '::': not allowed here")
            stack.clear(); cur_np = None; loose = True
            continue
        if want is not None and want[1] in ("of", "name", "and") and k == "V":
            raise ParseError(f"token {i} {t!r}: an entity relation takes an entity, not an event")
        if want is not None and want[1] == "that" and k != "V":
            raise ParseError(f"token {i} {t!r}: ':that' takes a clause (a verb)")
        if want is not None and not (k in ("N", "V") or (t.startswith("#") and t[1:].isdigit()) or is_param(t)):
            raise ParseError(f"token {i} {t!r}: expected the argument of {want[1]}")
        if t == COIN:
            if cur_np is None or "coin" in cur_np or not cur_np["mods"] or "of" in cur_np or "name" in cur_np or \
                    "that" in cur_np or "and" in cur_np:
                raise ParseError(f"token {i} '~coin': needs an entity with name modifiers before it")
            cur_np["coin"], cur_np["mods"] = cur_np["mods"], []
            continue
        if t == OF:
            if cur_np is None or "of" in cur_np or "and" in cur_np:
                raise ParseError(f"token {i} ':of': no entity to relate (or it already has one)")
            want = (cur_np, "of")
            cur_np = None
        elif t == AND:
            if cur_np is None or "and" in cur_np:
                raise ParseError(f"token {i} ':and': no entity to coordinate with (or it already has a next member)")
            want = (cur_np, "and")
            cur_np = None
        elif t == THAT:
            if cur_np is None or "that" in cur_np or "and" in cur_np:
                raise ParseError(f"token {i} ':that': no entity for a relative clause (or it already has one)")
            want = (cur_np, "that")
            cur_np = None
        elif t == NAME:
            if cur_np is None or "name" in cur_np or "that" in cur_np or "and" in cur_np:
                raise ParseError(f"token {i} ':name': no entity to name (or it already has a name)")
            want = (cur_np, "name")
            cur_np = None
        elif t in TOK_ROLE:
            r = ROLES.index(TOK_ROLE[t])
            cur_np = None
            while stack and stack[-1][1] >= r:
                stack.pop()                         # implicit close: this event cannot take the role
            if not stack:
                raise ParseError(f"token {i} {t!r}: no open event can take this role")
            stack[-1][1], stack[-1][2] = r, False
            want = (stack[-1][0], TOK_ROLE[t])
        elif t == END:
            if not stack:
                raise ParseError(f"token {i} ';': no open event")
            cur_np = stack.pop()[3]             # closing a :that clause restores its head entity (for :of / :and)
        elif t.startswith("#") and t[1:].isdigit():
            if want is None and D:
                if GRAMMAR["boundary"] and cur_np is not None:
                    raise ParseError(f"token {i} {t!r}: a noun phrase and a reference in a row need a role marker")
                want = unmarked(i, t)
            if want is None:
                raise ParseError(f"token {i} {t!r}: reference outside an argument")
            n = int(t[1:])
            if not 1 <= n <= len(items):
                raise ParseError(f"token {i} {t!r}: reference to item {n}, only {len(items)} written")
            x = items[n - 1]
            if x in top_ev or any(s[0]["id"] == x for s in stack):
                raise ParseError(f"token {i} {t!r}: reference to a top-level or open event")
            if want[1] == "and":
                raise ParseError(f"token {i} {t!r}: a group member is a new noun phrase")
            if want[1] in ("of", "name") and not x.startswith("e"):
                raise ParseError(f"token {i} {t!r}: an entity relation takes an entity")
            if want[1] in ("of", "name") and x == want[0]["id"]:
                raise ParseError(f"token {i} {t!r}: an entity cannot relate to itself")
            put(x)
            want, cur_np = None, None
        elif is_param(t):
            if not params:
                raise ParseError(f"token {i} {t!r}: a parameter only in the body of a verb definition")
            if want is None and D:
                if GRAMMAR["boundary"] and cur_np is not None:
                    raise ParseError(f"token {i} {t!r}: a noun phrase and a parameter in a row need a role marker")
                want = unmarked(i, t)
            if want is None:
                raise ParseError(f"token {i} {t!r}: parameter outside an argument")
            if want[1] in ("of", "name", "and"):
                raise ParseError(f"token {i} {t!r}: a parameter fills an event role, not an entity relation")
            put(t)
            want, cur_np = None, None
        elif k == "V":
            w = t.rsplit("/", 1)[0]
            if want is not None:
                parent, role = want
                if role == "that":                  # V1.9t: the relative clause of an entity
                    parent["that"] = new_event(w, owner=parent)["id"]
                else:
                    parent["roles"][role] = new_event(w)["id"]
                if qnext:
                    evs[-1]["q"] = True
                    qnext = False
                want = None
            else:
                if seen_np:
                    raise ParseError(f"token {i} {t!r}: top-level event after an unused entity")
                stack.clear()
                top_ev.add(new_event(w)["id"])
            cur_np = None
        elif k == "N":
            w = t.rsplit("/", 1)[0]
            if at:
                w, at = AT + w, False
            if want is None and D and not loose:
                if GRAMMAR["boundary"] and cur_np is not None:
                    raise ParseError(f"token {i} {t!r}: two noun phrases in a row need a role marker between them")
                want = unmarked(i, t)
            if want is not None:
                named = want[0] if want[1] == "name" else None
                cur_np = new_np(w)
                put(cur_np["id"])
                want = None
                if named is not None:               # a name closes: the noun phrase goes on as the named entity
                    cur_np = named
            else:
                stack.clear()
                cur_np = new_np(w); seen_np = True
                loose = False
        elif k == "M":
            w = t.rsplit("/", 1)[0]
            if cur_np is not None and "that" not in cur_np:
                cur_np["mods"].append(w)
            elif stack and stack[-1][2]:
                stack[-1][0]["mods"].append(w)
            else:
                raise ParseError(f"token {i} {t!r}: modifier with nothing to modify")
        else:
            raise ParseError(f"token {i} {t!r}: unknown token")
    if at and not partial:
        raise ParseError("end of message: '@' has no noun")
    if qnext and not partial:
        raise ParseError("end of message: '?' has no clause")
    if (want is not None or loose) and not partial:
        raise ParseError(f"end of message: {want[1] if want else '::'} has no argument")
    if not ents and not evs and not partial:
        raise ParseError("empty message")
    out = dict(entities=ents, events=evs)
    if mood:
        out["mood"] = mood
    return out


def symbol_kind(t):
    """Grammar category of a token: the class of a lexeme ("N", "V", "M"), else the token itself (roles, ";", #k).
    Whether a token may come next depends only on its kind."""
    return cls_of(t) or t


def allowed_next(prefix, kinds):
    """Which of the given kinds may follow the prefix (and "STOP" if the prefix is a complete message)."""
    out = set()
    for k in kinds:
        t = {"N": "x/N", "V": "x/V", "M": "x/M"}.get(k, k)
        try:
            parse11(list(prefix) + [t], partial=True)
            out.add(k)
        except ParseError:
            pass
    try:
        parse11(prefix)
        out.add("STOP")
    except ParseError:
        pass
    return out


def check11(toks):
    try:
        parse11(toks)
        return None
    except ParseError as e:
        return str(e)


def canonical11(toks):
    """Well formed and in minimal form (no superfluous END)."""
    try:
        return encode11(parse11(toks)) == list(toks)
    except ParseError:
        return False


def show11(toks):
    """Readable form: VERBS in capitals, nouns plain, +modifiers, roles as :role, ';' = END."""
    out = []
    for t in toks:
        k = cls_of(t)
        w = t.rsplit("/", 1)[0].replace(" ", "_") if k else t
        out.append(w.upper() if k == "V" else "+" + w if k == "M" else w)
    return " ".join(out)


# ============================================================================ definitions (designed_grammar.md §7)
#
# The language can extend its own lexicon. A definition is a message of its own:
#
#     definition := "=" WORD body
#     WORD       := «w»/N | «w»/M | «w»/V      a new word, written as a quotation (it is in no symbol table)
#     body       := np                           for N: "N M*" (no :of); the new noun NAMES the description
#                 | M+                           for M: the modifiers it stands for
#                 | event                        for V: one top-level event (nested events and entities allowed);
#                                                "$role" marks where the defined verb's own arguments go
#
#     = «banana»/N fruit/N yellow/M curved/M
#     = «soggy»/M wet/M soft/M
#     = «feed»/V give/V :agent $agent :theme food/N :recipient $theme
#
# Meaning = deterministic expansion into base words. «banana»/N expands to "fruit +yellow +curved ~coin" (a defined
# noun is a coined name, V1.8, with a name of its own); «soggy»/M is replaced by its modifiers; an event with the verb
# «feed» becomes the body's event with each "$role" replaced by the argument «feed» got for that role ("FEED :agent
# «Mia» :theme cat" -> "GIVE :agent «Mia» :theme food :recipient cat"). The $roles used in the body are the verb's
# slots: a use with any other role is rejected, a slot left empty drops the role that would have received it.
# Definitions are checked and stored already expanded, so the body may use earlier definitions but never the word
# itself (no recursion, no cycles). A quoted V or M must be defined; a quoted N that is not defined is a name.

DEF = "="
DEF_STRUCT = [DEF] + [PARAM + r for r in ROLES]


def parse_def(toks):
    """Definition tokens -> dict(word, cls, body, slots). body: list of modifier lemmas (M), a one-entity structure
    (N), or a structure whose first event is the top-level one, with "$role" strings as arguments (V)."""
    toks = list(toks)
    if len(toks) < 3 or toks[0] != DEF:
        raise ParseError("a definition is '=' WORD body")
    w, body = toks[1], toks[2:]
    k = cls_of(w)
    if not (is_quoted(w) and k):
        raise ParseError(f"token 1 {w!r}: the defined word is a quotation with a word class («w»/N, /M or /V)")
    if DEF in body:
        raise ParseError("one definition per message")
    out = dict(word=w.rsplit("/", 1)[0], cls=k)
    if k == "M":
        if any(cls_of(t) != "M" for t in body):
            raise ParseError("the body of a modifier definition is modifiers only")
        return dict(out, body=[t.rsplit("/", 1)[0] for t in body], slots=[])
    st = parse11(body, params=(k == "V"))
    if st.get("mood"):
        raise ParseError("a definition body has no mood")
    if k == "N":
        if st["events"] or len(st["entities"]) != 1 or "of" in st["entities"][0] or "name" in st["entities"][0]:
            raise ParseError("the body of a noun definition is one noun phrase without :of")
        return dict(out, body=st, slots=[])
    used = {t for v in st["events"] for t in v["roles"].values()} | {e.get(k) for e in st["entities"] for k in ("of", "name")}
    if not st["events"] or any(v["id"] in used for v in st["events"][:1]) or \
            any(x["id"] not in used for x in st["events"][1:] + st["entities"]):
        raise ParseError("the body of a verb definition is one event (everything else inside it)")
    slots = sorted({t[1:] for v in st["events"] for t in v["roles"].values() if is_param(t)}, key=ROLES.index)
    return dict(out, body=st, slots=slots)


def encode_def(d):
    w = f"{d['word']}/{d['cls']}"
    if d["cls"] == "M":
        return [DEF, w] + [lex11(m, "M") for m in d["body"]]
    return [DEF, w] + encode11(d["body"])


class Dictionary:
    """Definitions in force, in the order given. define() checks a definition and stores it expanded; check() and
    expand() take an ordinary message."""

    def __init__(self):
        self.defs = {}                          # "«w»/K" -> parse_def dict with the body expanded

    def define(self, toks):
        d = parse_def(toks)
        key = f"{d['word']}/{d['cls']}"
        if key in self.defs:
            raise ParseError(f"{key} is already defined")
        if d["cls"] == "M":
            d["body"] = self._mods(d["body"])
        else:
            self._check_uses(d["body"])
            d["body"] = self._expand(d["body"])
        d["written"] = list(toks)
        self.defs[key] = d
        return d

    def _check_uses(self, st):
        for v in st["events"]:
            key = v["verb"] + "/V"
            if is_quoted(key) and key not in self.defs:
                raise ParseError(f"{key}: undefined verb")
            if key in self.defs:
                extra = [r for r in v["roles"] if r not in self.defs[key]["slots"]]
                if extra:
                    raise ParseError(f"{key} takes {' '.join(':' + r for r in self.defs[key]['slots']) or 'no roles'}, "
                                     f"not :{extra[0]}")
        for m in [m for x in st["entities"] + st["events"] for m in x["mods"] + x.get("coin", [])]:
            if is_quoted(m + "/M") and m + "/M" not in self.defs:
                raise ParseError(f"{m}/M: undefined modifier")

    def check(self, toks):
        """None if the message is well formed and uses defined words correctly, else the error text."""
        try:
            self._check_uses(parse11(toks))
            return None
        except ParseError as e:
            return str(e)

    def _mods(self, ms):
        out = []
        for m in ms:
            out += self.defs[m + "/M"]["body"] if m + "/M" in self.defs else [m]
        return out

    def _expand(self, st):
        import copy
        st = copy.deepcopy(st)
        for x in st["entities"] + st["events"]:
            x["mods"] = self._mods(x["mods"])
            if "coin" in x:
                x["coin"] = self._mods(x["coin"])
        for e in st["entities"]:
            d = self.defs.get(e["head"] + "/N")
            if d:                               # a defined noun is the coined name of its (expanded) body
                b = d["body"]["entities"][0]
                parts = b.get("coin", []) + b["mods"] + e.get("coin", [])
                e["head"] = b["head"]
                if parts:
                    e["coin"] = parts
        n = 0
        for v in list(st["events"]):
            d = self.defs.get(v["verb"] + "/V")
            if not d:
                continue
            n += 1
            b = copy.deepcopy(d["body"])
            ren = {x["id"]: f"{x['id']}.{n}.{v['id']}" for x in b["entities"] + b["events"]}
            ren[b["events"][0]["id"]] = v["id"]   # the body's event takes the place of the defined verb's event
            sub = {PARAM + r: t for r, t in v["roles"].items()}
            for x in b["entities"]:
                x["id"] = ren[x["id"]]
                for k in ("of", "name", "and"):
                    if k in x:
                        x[k] = ren[x[k]]
            for x in b["events"]:
                x["id"] = ren[x["id"]]
                x["roles"] = {r: (sub[t] if is_param(t) else ren[t]) for r, t in x["roles"].items()
                              if not is_param(t) or t in sub}
            top = b["events"][0]
            v.update(verb=top["verb"], mods=top["mods"] + v["mods"], roles=top["roles"])
            st["events"] += b["events"][1:]
            st["entities"] += b["entities"]
        return st

    def expand(self, toks):
        """A message with defined words -> the same message in base words (canonical form)."""
        st = parse11(toks)
        self._check_uses(st)
        return encode11(self._expand(st))

    def entry(self, word):
        """Dictionary entry: the definition as written and in base words."""
        d = self.defs[word]
        return dict(word=word, slots=d["slots"], written=show11(d["written"]), base=show11(encode_def(d)))


# ============================================================================ lexicon and build

# V1.2: proto-roles (Dowty 1991). Experiencer -> agent (proto-agent), patient and stimulus -> theme (proto-patient).
# The verb already says which kind of participant it is ("feel" vs "throw"); Haiku's choice between these labels was
# inconsistent (step 2). Where two roles of one event would merge into the same label (1.7 % of events), the one
# that is not already that label keeps its original name.
UNIFY = {"experiencer": "agent", "patient": "theme", "stimulus": "theme"}


def unify_roles(d):
    for v in d["events"]:
        new = {}
        for r in sorted(v["roles"], key=lambda r: r in UNIFY):     # roles already canonical first
            t = UNIFY.get(r, r)
            new[t if t not in new else r] = v["roles"][r]
        v["roles"] = new
    return d


# V1.3-1.6: meaning fields from designed_annotate.py (dependency parse), each version adds one on top of V1.2:
# 1.3 entity relations (:of), 1.4 sentence mood (? !), 1.5 tense (~pres, ~fut; past unmarked) and modal auxiliaries
# as event modifiers, 1.6 connectives (but, because, ...) as event modifiers.
LEVEL = {"1.3": 1, "1.4": 2, "1.5": 3, "1.6": 4, "2.0": 4, "2.1": 4, "1.7": 5, "1.8": 5}
# V1.7 (lexicon normalization, after the V1.6 error analysis): an entity head becomes its singular lemma with the
# number as a modifier (+~pl); object/oblique pronouns become the subject form (the role says the case); a
# multiword verb "light up" becomes the verb "light" with the particle as a modifier (+up), as Haiku already wrote
# most of them.
PRON = {"him": "he", "her": "she", "them": "they", "me": "i", "us": "we"}


def enrich(d, an, version):
    lv = LEVEL.get(version, 0)
    if lv >= 1:
        ents = {e["id"]: e for e in d["entities"]}
        for h, t in an.get("of", []):
            if h not in ents or t not in ents or "of" in ents[h]:
                continue
            x, seen = t, set()                  # no cycles: t's chain must not reach h
            while x is not None and x not in seen:
                seen.add(x); x = ents[x].get("of")
            if h not in seen:
                ents[h]["of"] = t
    if lv >= 2:
        d["mood"] = an.get("mood", ".")
    if lv >= 5:
        info = an.get("ents", {})
        for e in d["entities"]:
            h = lemma(e["head"])
            x = info.get(e["id"])
            mods = list(e.get("mods", []))
            if x and x["pos"] in ("NOUN", "PROPN") and x["lemma"].isalpha():
                if x["plural"] and "~pl" not in mods:
                    mods = ["~pl"] + mods
                h = x["lemma"]
            h = PRON.get(h, h)
            e["head"], e["mods"] = h, mods
        for v in d["events"]:
            parts = lemma(v["verb"]).split(" ")
            if len(parts) > 1:
                v["verb"] = parts[0]
                v["mods"] = [m for m in parts[1:] if m not in v.get("mods", [])] + list(v.get("mods", []))
    for v in d["events"]:
        mods = list(v.get("mods", []))
        add = []
        if lv >= 3:
            if v["id"] in an.get("tense", {}):
                add.append("~" + an["tense"][v["id"]])
            add += [m for m in an.get("modal", {}).get(v["id"], []) if m not in mods]
        if lv >= 4:
            add += [c for c in an.get("conn", {}).get(v["id"], []) if c not in mods]
        v["mods"] = add + mods
    return d


def split_of(sid, val_share=0.05):
    """Split by story (sid = "story.sentence"), stable across runs and data growth."""
    story = sid.split(".")[0]
    return "val" if zlib.crc32(story.encode()) % 1000 < val_share * 1000 else "train"


CONN_WORDS = {"and", "but", "or", "so", "yet", "because", "if", "when", "while", "as", "until", "before", "after",
              "though", "although", "since", "unless", "once", "whenever"}


def phrases_of(d, split):
    """Event-less and single-event messages from one decomposed sentence: each entity alone (with its :of chain),
    text = Haiku's noun phrase; each event with everything it reaches, text = Haiku's event clause (connectives
    dropped: they link to the rest of the sentence)."""
    ents = {e["id"]: e for e in d["entities"]}
    evs = {v["id"]: v for v in d["events"]}
    out = []

    def reach_ent(x, acc):
        acc.add(x)
        for t in (ents[x].get("of"), ents[x].get("name"), ents[x].get("and")):
            if t in ents and t not in acc:
                reach_ent(t, acc)

    def reach_ev(x, acc):
        acc.add(x)
        for t in evs[x]["roles"].values():
            if t in acc:
                continue
            if t in evs:
                reach_ev(t, acc)
            elif t in ents:
                reach_ent(t, acc)
    for e in d["entities"]:
        if not e.get("phrase"):
            continue
        acc = set(); reach_ent(e["id"], acc)
        sub = dict(entities=[x for x in d["entities"] if x["id"] in acc], events=[])
        out.append(dict(sid=f"phr:{d['sid']}:{e['id']}", split=split, text=e["phrase"], code=encode11(sub),
                        phrase="entity"))
    for v in d["events"]:
        if not v.get("phrase"):
            continue
        acc = set(); reach_ev(v["id"], acc)
        es = [dict(x, mods=[m for m in x.get("mods", []) if m not in CONN_WORDS]) if x["id"] in evs else x
              for x in d["events"] if x["id"] in acc]
        sub = dict(entities=[x for x in d["entities"] if x["id"] in acc], events=es)
        try:
            out.append(dict(sid=f"phr:{d['sid']}:{v['id']}", split=split, text=v["phrase"], code=encode11(sub),
                            phrase="event"))
        except ValueError:
            pass
    return out


def coined_set(desc, rows_heads, share, seed=0):
    """V1.8: the nouns written as coined names everywhere (train and val): a stable share of the nouns that have a
    description and occur as heads."""
    cand = sorted(w for w in desc if w in rows_heads)
    return {w for w in cand if zlib.crc32(f"{seed}:{w}".encode()) % 1000 < share * 1000}


def build(a):
    set_version(a.version)
    rows, rejected = [], collections.Counter()
    phrase_rows = []
    annot = {}
    if a.version in LEVEL:
        annot = {json.loads(l)["sid"]: json.loads(l) for l in open(a.annot)}
    coined, coin_desc = set(), {}
    if a.version == "1.8":                      # which heads occur (after V1.7 normalization), then the coined set
        coin_desc = json.load(open(a.coin_desc))
        heads = set()
        for line in open(a.decomp):
            try:
                d0 = json.loads(line)
            except json.JSONDecodeError:
                continue
            unify_roles(d0)
            enrich(d0, annot.get(d0["sid"], {}), "1.7")
            heads |= {lemma(e["head"]) for e in d0["entities"]}
        coined = coined_set(coin_desc, heads, a.coin_share)
        print(f"  coined names: {len(coined)} nouns of {len(coin_desc)} described", flush=True)
    coin_test = set()
    if coined and a.coin_holdout:              # productive test: these words never occur in training at all
        coin_test = {w for w in coined if zlib.crc32(f"t:{w}".encode()) % 1000 < a.coin_holdout * 1000}
        print(f"  productive test: {len(coin_test)} coined nouns held out of training", flush=True)
    for line in open(a.decomp):
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        for e in d["entities"]:
            if not lemma(e.get("head", "")):
                e["head"] = "thing"                     # an empty head would be unwritable
        for v in d["events"]:
            if not lemma(v.get("verb", "")):
                v["verb"] = "be"
        if a.version not in ("1", "1.1"):
            unify_roles(d)
        if a.version in LEVEL:
            enrich(d, annot.get(d["sid"], {}), a.version)
        if coined:
            if coin_test and split_of(d["sid"]) == "train" and any(lemma(e["head"]) in coin_test
                                                                   for e in d["entities"]):
                rejected["coin_test_in_train"] += 1
                continue
            for e in d["entities"]:
                h = lemma(e["head"])
                if h in coined:
                    e["head"], e["coin"] = coin_desc[h][0], coin_desc[h][1:]
        try:
            toks = encode(d)                    # V1 also rejects cycles for V1.1 (canon assumes none)
            if a.version != "1":
                toks = encode11(d)
        except ValueError as e:
            rejected[str(e).split(" ")[0]] += 1
            continue
        p = parse(toks) if a.version == "1" else parse11(toks)
        if not same(p, canon(d)) or (a.version != "1" and not canonical11(toks)):
            rejected["roundtrip"] += 1
            continue
        rows.append(dict(sid=d["sid"], split=split_of(d["sid"]), text=d["text"], code=toks))
        if a.phrases:
            phrase_rows.extend(phrases_of(d, rows[-1]["split"]))
    # lexicon: one symbol per lemma, counted by use; structural symbols first, then lexemes by frequency
    use = collections.defaultdict(collections.Counter)
    for r in rows:
        if a.version != "1":                    # a symbol is a classed token; count its uses
            for t in r["code"]:
                if cls_of(t):
                    use[t][t.rsplit("/", 1)[1]] += 1
            continue
        p = parse(r["code"])
        for e in p["entities"]:
            use[e["head"]]["head"] += 1
            for m in e["mods"]:
                use[m]["entity_mod"] += 1
        for v in p["events"]:
            use[v["verb"]]["verb"] += 1
            for m in v["mods"]:
                use[m]["event_mod"] += 1
    lex = sorted(use, key=lambda w: (-sum(use[w].values()), w))
    struct = STRUCT if a.version == "1" else STRUCT11
    if a.version != "1.1":                      # 1.1 keeps its original table (trained models depend on it)
        used = {t for r in rows for t in r["code"]}
        struct = [t for t in STRUCT11 if (t not in TOK_ROLE and t not in (OF, *MOODS, LOOSE, COIN)) or t in used]
    else:
        struct = [t for t in STRUCT11 if t not in (OF, *MOODS, LOOSE, COIN)]
    symbols = [dict(sym=k, form=t, kind="structure") for k, t in enumerate(struct)]
    symbols += [dict(sym=len(struct) + k, form=w, kind="lexeme", uses=dict(use[w])) for k, w in enumerate(lex)]
    os.makedirs(a.out, exist_ok=True)
    if a.open_lexicon:                          # 2b: open lexicon, untrained symbols for every other lemma
        known = {s["form"] for s in symbols}
        skip_n = {"her", "his", "their", "its", "my", "our", "your", "whose"}       # possessives are modifiers
        modal = {"could", "would", "must", "might", "should", "can", "may", "will", "shall"}
        extra = []
        for w, k, n in json.load(open(a.open_lexicon)):
            if n < a.open_min or (k == "N" and w in skip_n) or (k == "V" and w in modal):
                continue
            w = PRON.get(w, w) if k == "N" else w
            f = lex11(w, k)
            if f not in known:
                known.add(f); extra.append(dict(form=f, kind="lexeme", uses={}, open=n))
        for e in extra:
            symbols.append(dict(sym=len(symbols), **e))
        print(f"  open lexicon: +{len(extra)} untrained symbols from {a.open_lexicon} (>= {a.open_min} uses)")
    json.dump(dict(version=a.version, structure=len(struct), lexemes=len(symbols) - len(struct), symbols=symbols,
                   **({"coined": {w: coin_desc[w] for w in sorted(coined)}} if coined else {}),
                   **({"coin_test": sorted(coin_test)} if coin_test else {})),
              open(f"{a.out}/lexicon.json", "w"), indent=0, ensure_ascii=False)
    sym_of = {s["form"]: s["sym"] for s in symbols}
    with open(f"{a.out}/codes.jsonl", "w") as f:
        for r in rows:
            f.write(json.dumps(dict(r, ids=[sym_of[t] for t in r["code"]]), ensure_ascii=False) + "\n")
    if a.phrases:                               # train phrases (sampled), val phrases kept apart as a test
        rng = random.Random(0)
        tr = [r for r in phrase_rows if r["split"] == "train"]
        va = [r for r in phrase_rows if r["split"] == "val"]
        tr = rng.sample(tr, min(a.phrases, len(tr)))
        with open(f"{a.out}/phrases.jsonl", "w") as f:
            for r in tr:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        json.dump([dict(text=r["text"], code=r["code"], kind=r["phrase"], oov=[]) for r in rng.sample(va, min(400, len(va)))],
                  open(f"{a.out}/phrase_test.json", "w"), indent=0, ensure_ascii=False)
        print(f"  phrases: {len(tr)} train ({collections.Counter(r['phrase'] for r in tr)}), {len(va)} val -> "
              f"phrase_test.json (400)", flush=True)
    n = collections.Counter(r["split"] for r in rows)
    L = [len(r["code"]) for r in rows]
    struct_share = sum(t in sym_of and sym_of[t] < len(struct) for r in rows for t in r["code"]) / max(1, sum(L))
    print(f"encoded {len(rows)} sentences ({n['train']} train, {n['val']} val), rejected {dict(rejected)}; "
          f"lexicon {len(lex)} lexemes + {len(struct)} structure symbols; code length mean {sum(L) / len(L):.1f} "
          f"(structure symbols {struct_share:.0%})", flush=True)
    once = sum(1 for w in lex if sum(use[w].values()) == 1)
    print(f"  lexemes used once: {once} ({once / len(lex):.0%})", flush=True)
    if a.tokenizer:
        try:
            from transformers import AutoTokenizer
            tok = AutoTokenizer.from_pretrained(a.tokenizer)
            q = [len(tok.encode(r["text"], add_special_tokens=False)) for r in rows]
            print(f"  English: {sum(q) / len(q):.1f} Qwen tokens per sentence vs {sum(L) / len(L):.1f} code symbols "
                  f"(ratio {sum(L) / sum(q):.2f})", flush=True)
        except Exception as e:  # noqa: BLE001  (tokenizer not available offline: skip the comparison)
            print(f"  (no tokenizer comparison: {e})", flush=True)


def quote_names(a):
    """Consolidation: proper names as quotations in an existing code set (--src: lexicon.json, codes.jsonl). A noun
    lemma counts as a name if spaCy tagged it PROPN in >= 80 % of its aligned uses (designed_annotate ents)."""
    pos = collections.defaultdict(collections.Counter)
    for line in open(a.annot):
        for x in json.loads(line).get("ents", {}).values():
            pos[x["lemma"]][x["pos"]] += 1
    names = {w for w, c in pos.items() if c["PROPN"] >= 0.8 * sum(c.values()) and sum(c.values()) >= 2 and w.isalpha()}
    lex = json.load(open(f"{a.src}/lexicon.json"))
    forms = [s_["form"] for s_ in lex["symbols"]]
    for q in (QUOTE, UNQUOTE):
        if q not in forms:
            lex["symbols"].append(dict(sym=len(lex["symbols"]), form=q, kind="structure"))
    os.makedirs(a.out, exist_ok=True)
    json.dump(lex, open(f"{a.out}/lexicon.json", "w"), indent=0, ensure_ascii=False)
    n = q_n = 0
    with open(f"{a.out}/codes.jsonl", "w") as f:
        for line in open(f"{a.src}/codes.jsonl"):
            r = json.loads(line)
            code = []
            for t in r["code"]:
                if t.endswith("/N") and t[:-2] in names:
                    code.append(quote(t[:-2].capitalize())); q_n += 1
                else:
                    code.append(t)
            r["code"] = code
            r.pop("ids", None)
            f.write(json.dumps(r, ensure_ascii=False) + "\n"); n += 1
    print(f"quote_names: {len(names)} names, {q_n} name tokens quoted in {n} codes -> {a.out}")


def show(a):
    rows = [json.loads(l) for l in open(f"{a.out}/codes.jsonl")]
    for r in random.Random(a.seed).sample(rows, min(a.n, len(rows))):
        print(r["text"])
        if any(cls_of(t) for t in r["code"]):
            print("   " + show11(r["code"]))
        else:
            print("   " + " ".join(t if " " not in t else t.replace(" ", "_") for t in r["code"]))
        print("   " + " ".join(map(str, r["ids"])))


# ============================================================================ selftest

def selftest():
    d = {"sid": "1.2", "text": "Maybe I can help you find it!",
         "entities": [{"id": "e1", "head": "I", "mods": []}, {"id": "e2", "head": "you", "mods": []},
                      {"id": "e3", "head": "it", "mods": []}],
         "events": [{"id": "v1", "verb": "find", "roles": {"theme": "e3", "agent": "e2"}, "mods": []},
                    {"id": "v2", "verb": "help", "roles": {"agent": "e1", "recipient": "e2", "theme": "v1"},
                     "mods": ["maybe"]}]}
    t = encode(d)
    assert t == ["(", "help", "maybe", ":agent", "[", "i", "]", ":theme", "(", "find", ":agent", "[", "you", "]",
                 ":theme", "[", "it", "]", ")", ":recipient", "#4", ")"], t
    assert same(parse(t), canon(d))
    # shared entity across two top-level events, an unused entity, a multiword verb
    d2 = {"entities": [{"id": "a", "head": "girl", "mods": ["little"]}, {"id": "b", "head": "day", "mods": []}],
          "events": [{"id": "x", "verb": "give up", "roles": {"agent": "a"}, "mods": ["not"]},
                     {"id": "y", "verb": "smile", "roles": {"agent": "a"}, "mods": []}]}
    t2 = encode(d2)
    assert t2 == ["(", "give up", "not", ":agent", "[", "girl", "little", "]", ")", "(", "smile", ":agent", "#2", ")",
                  "[", "day", "]"], t2
    assert same(parse(t2), canon(d2))
    # cycle rejected
    d3 = {"entities": [], "events": [{"id": "x", "verb": "a", "roles": {"theme": "y"}},
                                     {"id": "y", "verb": "b", "roles": {"theme": "x"}}]}
    try:
        encode(d3)
        raise AssertionError("cycle accepted")
    except ValueError:
        pass
    # the checker rejects malformed messages
    bad = [[], ["(", "see"], ["(", "see", ":theme", "[", "x", "]", ":agent", "[", "y", "]", ")"],
           ["(", "see", ":agent", "#5", ")"], ["[", "x", "]", "(", "see", ")"], ["(", ":agent", "[", "x", "]", ")"],
           ["[", "]"], ["see"], ["(", "see", ":agent", ")"], ["(", "see", ":theme", "#1", ")"],
           ["(", "a", ")", "(", "b", ":theme", "#1", ")"]]
    for b in bad:
        assert check(b) is not None, b
    assert check(t) is None and check(t2) is None
    # V1.1: no brackets; END only where needed
    u = encode11(d)
    assert u == ["help/V", "maybe/M", ":agent", "i/N", ":theme", "find/V", ":agent", "you/N", ":theme", "it/N", ";",
                 ":recipient", "#4"], u          # ':recipient' would attach to 'find' without the ';'
    assert same(parse11(u), canon(d)) and canonical11(u)
    u2 = encode11(d2)
    assert u2 == ["give up/V", "not/M", ":agent", "girl/N", "little/M", "smile/V", ":agent", "#2", "day/N"], u2
    assert same(parse11(u2), canon(d2)) and canonical11(u2)
    # an END that is not needed: still parses, but is not canonical
    d4 = {"entities": [{"id": "a", "head": "she", "mods": []}],
          "events": [{"id": "x", "verb": "want", "roles": {"agent": "a", "theme": "y"}, "mods": []},
                     {"id": "y", "verb": "fly", "roles": {"agent": "a"}, "mods": []}]}
    u4 = encode11(d4)
    assert u4 == ["want/V", ":agent", "she/N", ":theme", "fly/V", ":agent", "#2"], u4
    assert check11(u4 + [";"]) is None and not canonical11(u4 + [";"])
    bad11 = [[], ["see/V", ":agent"], [":agent", "x/N"], ["see/V", ":agent", "#5"], ["x/N", "see/V"],
             ["red/M"], ["see/V", ":agent", ";"], ["see/V", ":theme", "#1"], ["a/V", "b/V", ":theme", "#1"],
             ["x/N", ":agent", "y/N"], ["see/V", "zz"]]
    for b in bad11:
        assert check11(b) is not None, b
    # constrained decoding: every prefix the allowed set admits stays completable, and complete messages may stop
    kinds = sorted({symbol_kind(t) for t in STRUCT11} | set(CLASSES))
    assert allowed_next([], kinds) == {"V", "N", "?", "!", AT}
    assert allowed_next(["see/V", ":agent"], kinds) >= {"N", "V"} and "STOP" not in allowed_next(["see/V", ":agent"], kinds)
    assert "STOP" in allowed_next(["see/V"], kinds) and "#1" not in allowed_next(["see/V", ":agent"], kinds)
    rng = random.Random(1)
    for _ in range(300):
        pre = []
        for _ in range(rng.randint(1, 20)):
            al = sorted(allowed_next(pre, kinds) - {"STOP"})
            k = rng.choice(al)
            pre.append({"N": "a/N", "V": "p/V", "M": "x/M"}.get(k, k))
        while "STOP" not in (al := allowed_next(pre, kinds)):
            pre.append("a/N" if "N" in al else "p/V")         # after ':that' only a clause fits
        assert check11(pre) is None, pre
    # random structures: round trip and canonical form
    rng = random.Random(0)
    for _ in range(3000):
        ne, nv = rng.randint(0, 4), rng.randint(1, 4)
        es = [dict(id=f"e{i}", head=rng.choice("ab"), mods=rng.sample(["x", "y"], rng.randint(0, 2))) for i in range(ne)]
        vs = []
        for j in range(nv):
            roles = {}
            for r in rng.sample(ROLES[:5], rng.randint(0, 3)):
                pool = [e["id"] for e in es] + [f"v{k}" for k in range(j)]     # only earlier events: no cycles
                if pool:
                    roles[r] = rng.choice(pool)
            vs.append(dict(id=f"v{j}", verb=rng.choice("pq"), mods=rng.sample(["x", "z"], rng.randint(0, 1)),
                           roles=roles))
        for i_, e_ in enumerate(es):                 # acyclic entity relations: only to later entities
            if i_ + 1 < len(es) and rng.random() < 0.3:
                e_["of"] = f"e{rng.randint(i_ + 1, len(es) - 1)}"
        dd = dict(entities=es, events=vs, mood=rng.choice([".", "?", "!"]))
        try:
            encode(dd)
        except ValueError:
            continue
        uu = encode11(dd)
        assert same(parse11(uu), canon(dd)) and canonical11(uu), (dd, uu)
    dd = unify_roles(dict(events=[dict(roles=dict(experiencer="a", stimulus="b")), dict(roles=dict(patient="a", theme="b"))]))
    assert dd["events"][0]["roles"] == dict(agent="a", theme="b") and dd["events"][1]["roles"] == dict(theme="b", patient="a")
    # V1.3/1.4: entity relations and mood round trip
    d5 = {"mood": "?", "entities": [{"id": "a", "head": "he", "mods": []}, {"id": "b", "head": "chill", "mods": [], "of": "c"},
                                    {"id": "c", "head": "water", "mods": []}, {"id": "s", "head": "smile", "mods": ["his"], "of": "t"},
                                    {"id": "t", "head": "sister", "mods": []}],
          "events": [{"id": "x", "verb": "feel", "roles": {"agent": "a", "theme": "b"}, "mods": []},
                     {"id": "y", "verb": "dream", "roles": {"agent": "a", "topic": "s"}, "mods": []}]}
    u5 = encode11(d5)
    assert u5 == ["?", "feel/V", ":agent", "he/N", ":theme", "chill/N", ":of", "water/N", "dream/V", ":agent", "#2",
                  ":topic", "smile/N", "his/M", ":of", "sister/N"], u5
    assert same(parse11(u5), canon(d5)) and canonical11(u5)
    for b in (["see/V", ":of", "x/N"], ["x/N", ":of", "see/V"], ["x/N", ":of", "#1"], ["see/V", "?"], ["?"]):
        assert check11(b) is not None, b
    # V2.0: default slots; the same structures round trip with fewer role markers
    set_version("2.0")
    u = encode11(d)
    assert u == ["help/V", "maybe/M", "i/N", ":theme", "find/V", "you/N", "it/N", ";", ":recipient", "#4"], u
    assert same(parse11(u), canon(d)) and canonical11(u)
    u2 = encode11(d2)
    assert u2 == ["give up/V", "not/M", "girl/N", "little/M", "smile/V", "#2", "::", "day/N"], u2
    assert same(parse11(u2), canon(d2))
    for b in (["x/N"], ["see/V", "a/N", "b/N", "c/N"], ["::", "see/V"], ["see/V", "::"]):
        assert check11(b) is not None, b
    rng = random.Random(2)
    n_ok = 0
    for _ in range(3000):
        ne, nv = rng.randint(0, 4), rng.randint(1, 4)
        es = [dict(id=f"e{i}", head=rng.choice("ab"), mods=rng.sample(["x", "y"], rng.randint(0, 2))) for i in range(ne)]
        vs = []
        for j in range(nv):
            roles = {}
            for r in rng.sample(ROLES[:6], rng.randint(0, 3)):
                pool = [e["id"] for e in es] + [f"v{k}" for k in range(j)]
                if pool:
                    roles[r] = rng.choice(pool)
            vs.append(dict(id=f"v{j}", verb=rng.choice("pq"), mods=rng.sample(["x", "z"], rng.randint(0, 1)),
                           roles=roles))
        for i_, e_ in enumerate(es):
            if i_ + 1 < len(es) and rng.random() < 0.3:
                e_["of"] = f"e{rng.randint(i_ + 1, len(es) - 1)}"
        dd = dict(entities=es, events=vs, mood=rng.choice([".", "?"]))
        try:
            encode(dd)
        except ValueError:
            continue
        uu = encode11(dd)
        assert same(parse11(uu), canon(dd)) and canonical11(uu), (dd, uu)
        n_ok += 1
        pre = []                                # constrained walk under the defaults grammar
    kinds2 = sorted({symbol_kind(t) for t in STRUCT11} | set(CLASSES))
    for _ in range(300):
        pre = []
        for _ in range(rng.randint(1, 20)):
            al = sorted(allowed_next(pre, kinds2) - {"STOP"})
            k = rng.choice(al)
            pre.append({"N": "a/N", "V": "p/V", "M": "x/M"}.get(k, k))
        while "STOP" not in allowed_next(pre, kinds2):
            pre.append("a/N" if "N" in allowed_next(pre, kinds2) else "p/V")
        assert check11(pre) is None, pre
    set_version("1.8")
    d6 = {"entities": [{"id": "a", "head": "she", "mods": []},
                       {"id": "b", "head": "fruit", "coin": ["yellow", "curved"], "mods": ["red"]}],
          "events": [{"id": "x", "verb": "eat", "roles": {"agent": "a", "theme": "b"}, "mods": []}]}
    u6 = encode11(d6)
    assert u6 == ["eat/V", ":agent", "she/N", ":theme", "fruit/N", "yellow/M", "curved/M", "~coin", "red/M"], u6
    assert same(parse11(u6), canon(d6)) and canonical11(u6)
    for b in (["eat/V", ":agent", "she/N", "~coin"], ["~coin"], ["x/N", "a/M", "~coin", "b/M", "~coin"]):
        assert check11(b) is not None, b
    # definitions (designed_grammar.md section 7)
    D_ = Dictionary()
    banana = ["=", "«banana»/N", "fruit/N", "yellow/M", "curved/M"]
    D_.define(banana)
    assert encode_def(parse_def(banana)) == banana
    assert D_.expand(["eat/V", ":agent", "she/N", ":theme", "«banana»/N", "red/M"]) == u6    # = the V1.8 coined name
    D_.define(["=", "«soggy»/M", "wet/M", "soft/M"])
    D_.define(["=", "«snack»/N", "«banana»/N", "small/M", "«soggy»/M"])                     # uses earlier definitions
    assert D_.expand(["«snack»/N"]) == ["fruit/N", "yellow/M", "curved/M", "small/M", "wet/M", "soft/M", "~coin"]
    feed = ["=", "«feed»/V", "give/V", ":agent", "$agent", ":theme", "food/N", ":recipient", "$theme"]
    dfeed = D_.define(feed)
    assert dfeed["slots"] == ["agent", "theme"] and encode_def(parse_def(feed)) == feed
    assert D_.expand(["«feed»/V", "~pres/M", ":agent", "«Mia»/N", ":theme", "cat/N"]) == \
        ["give/V", "~pres/M", ":agent", "«Mia»/N", ":theme", "food/N", ":recipient", "cat/N"]
    assert D_.expand(["«feed»/V", ":agent", "«Mia»/N"]) == ["give/V", ":agent", "«Mia»/N", ":theme", "food/N"]  # empty slot
    nested = ["see/V", ":agent", "i/N", ":theme", "«feed»/V", ":agent", "«Mia»/N", ":theme", "#2"]       # Mia feeds me
    assert D_.expand(nested) == ["see/V", ":agent", "i/N", ":theme", "give/V", ":agent", "«Mia»/N", ":theme", "food/N",
                                 ":recipient", "#2"], D_.expand(nested)
    D_.define(["=", "«feast»/V", "eat/V", "together/M", ":agent", "$agent", ":theme", "«snack»/N",
               ":companion", "$companion"])
    assert D_.expand(["«feast»/V", ":agent", "we/N"]) == ["eat/V", "together/M", ":agent", "we/N", ":theme", "fruit/N",
                                                         "yellow/M", "curved/M", "small/M", "wet/M", "soft/M", "~coin"]
    assert "base" in D_.entry("«feed»/V") and D_.entry("«feed»/V")["slots"] == ["agent", "theme"]
    bad_def = [["=", "«banana»/N", "fruit/N"],                                      # already defined
               ["=", "«loop»/V", "«loop»/V", ":agent", "$agent"],                   # recursion: the word is undefined
               ["=", "«x»/V", "go/V", ":agent", "$agent", "come/V"],                # two top-level events
               ["=", "«x»/V", "go/V", ":agent", "a/N", ":of", "$theme"],            # parameter in an entity relation
               ["=", "«x»/N", "go/V", ":agent", "a/N"],                             # noun defined as an event
               ["=", "«x»/N", "a/N", ":of", "b/N"], ["=", "«x»/M", "a/N"], ["=", "x/N", "a/N"],
               ["=", "«x»/N"], ["=", "«x»/N", "a/N", "=", "«y»/N", "b/N"], ["=", "«x»/V", "go/V", "«nope»/M"]]
    for b in bad_def:
        try:
            D_.define(b)
            raise AssertionError(f"definition accepted: {b}")
        except ParseError:
            pass
    for b in (["«feed»/V", ":agent", "a/N", ":goal", "b/N"],              # «feed» has no goal slot
              ["«fly»/V", ":agent", "a/N"], ["a/N", "«shiny»/M"]):        # undefined quoted verb / modifier
        assert D_.check(b) is not None, b
    assert check11(["go/V", ":agent", "$agent"]) is not None              # parameters only inside a definition
    assert D_.check(["see/V", ":agent", "«Gilbert»/N"]) is None           # an undefined quoted noun is a name
    set_version("2.1")
    assert encode_def(parse_def(feed)) == ["=", "«feed»/V", "give/V", "$agent", "food/N", ":recipient", "$theme"], encode_def(parse_def(feed))
    f2 = encode_def(parse_def(feed))
    assert encode_def(parse_def(f2)) == f2
    u = encode11(d2)
    assert u == ["give up/V", "not/M", "girl/N", "little/M", "smile/V", "#2", "::", "day/N"], u
    st = dict(entities=[dict(id="a", head="bird", mods=[]), dict(id="b", head="king", mods=[])],
              events=[dict(id="v", verb="follow", mods=[], roles=dict(agent="a", theme="b"))])
    assert encode11(st) == ["follow/V", "bird/N", ":theme", "king/N"], encode11(st)
    assert check11(["follow/V", "bird/N", "king/N"]) is not None
    for _ in range(1000):                       # random structures round trip under the boundary rule
        es = [dict(id=f"e{i}", head=rng.choice("ab"), mods=rng.sample(["x"], rng.randint(0, 1))) for i in range(3)]
        vs = [dict(id="v0", verb="p", mods=[], roles={r: rng.choice(["e0", "e1", "e2"])
                                                     for r in rng.sample(ROLES[:6], rng.randint(0, 3))})]
        dd = dict(entities=es, events=vs)
        uu = encode11(dd)
        assert same(parse11(uu), canon(dd)) and canonical11(uu), (dd, uu)
    set_version("1.7")
    # :of after :name and after a closed :that clause (N :name «Anne» :that ... ; :of X)
    c_to = ["see/V", ":agent", "«Kim»/N", ":theme", "friend/N", ":that", "be/V", "sad/M", ":theme", "#3", ";", ":of", "#2"]
    assert check11(c_to) is None and canonical11(c_to), c_to
    st_to = parse11(c_to)
    assert st_to["entities"][1]["of"] == st_to["entities"][0]["id"] and st_to["entities"][1]["that"] == st_to["events"][1]["id"]
    assert encode11(st_to) == c_to, encode11(st_to)
    c_no = ["see/V", ":agent", "«Kim»/N", ":theme", "friend/N", ":name", "«Anne»/N", ":of", "#2"]
    assert check11(c_no) is None and canonical11(c_no) and encode11(parse11(c_no)) == c_no
    c_nto = ["see/V", ":agent", "«Kim»/N", ":theme", "friend/N", ":name", "«Anne»/N", ":that", "be/V", "sad/M", ":theme", "#3", ";", ":of", "#2"]
    assert check11(c_nto) is None and canonical11(c_nto) and encode11(parse11(c_nto)) == c_nto
    c_ta = ["see/V", ":agent", "«Kim»/N", ":theme", "friend/N", ":that", "be/V", "sad/M", ":theme", "#3", ";", ":and", "dog/N"]
    assert check11(c_ta) is None and canonical11(c_ta) and encode11(parse11(c_ta)) == c_ta
    assert check11(["friend/N", ":that", "be/V", ":theme", "#1", ";", "big/M"]) is not None
    assert check11(["friend/N", ":that", "be/V", ":theme", "#1", ";", ":name", "«Anne»/N"]) is not None
    set_version("1.1")
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["build", "show", "quote_names", "selftest"])
    ap.add_argument("--src", default="plainspeak/designed_v17s")
    ap.add_argument("--decomp", default="plainspeak/decomp_haiku.jsonl")
    ap.add_argument("--out", default="", help="default plainspeak/designed_v1 or plainspeak/designed_v11")
    ap.add_argument("--version", default="1.1", choices=["1", "1.1", "1.2", "1.3", "1.4", "1.5", "1.6", "1.7", "1.8", "2.0", "2.1"])
    ap.add_argument("--annot", default="plainspeak/decomp_annot.jsonl")
    ap.add_argument("--open_lexicon", default="", help="lemma inventory JSON ([lemma, class, uses]) to add as symbols")
    ap.add_argument("--open_min", type=int, default=3)
    ap.add_argument("--coin_desc", default="plainspeak/coin_descriptions.json")
    ap.add_argument("--phrases", type=int, default=0, help="also write this many train phrase rows (phrases.jsonl)")
    ap.add_argument("--coin_share", type=float, default=0.1)
    ap.add_argument("--coin_holdout", type=float, default=0.0, help="share of coined nouns removed from training")
    ap.add_argument("--tokenizer", default="Qwen/Qwen3-0.6B")
    ap.add_argument("--n", type=int, default=5)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    if a.cmd == "selftest":
        return selftest()
    a.out = a.out or "plainspeak/designed_v" + a.version.replace(".", "")
    {"build": build, "show": show, "quote_names": quote_names}[a.cmd](a)


if __name__ == "__main__":
    main()
