"""Surface syntax for people (designed_surface.md, V3 native layer).
Models keep symbol tokens (the code); people read, speak, and write this surface, and render / parse convert
between them losslessly: parse(render(code)) == code for EVERY message (both native and placeholder modes).

One code token = one surface word (names may contain spaces inside «...»):
    structure     short CV (or V) particles (roles, ';', '@', '#k', ':of', ':that', ':and', ~marks,
                  plus V3 function particles: ni=not, me=I, do=you, mu=we, lo=he, la=she, ki=it, pa=they)
    native word   root + class ending WITHOUT hyphen: -o noun, -i verb, -e modifier (gosi, nave, ritabo)
                  Loaded from plainspeak/lexicon2/roots_v3.json (1,000 core lemmas, ~89% token coverage).
                  42 polar adjective scales share consonant frames with a/u ablaut (nave/nuve = big/small).
    placeholder   unrooted lemma + '-' + class ending (parser-o, cache-o); spaces become '_' (at_last-e)
    name          capitalized single word as itself (Mia); any other name in «...» («Mr. Brown»)
    borrowed      copied word outside lexicon: «...» + class ending («scrub»-i, «vinyl»-e)

Commands:
    python3 designed_surface.py test [codes.jsonl ...]      verify lossless round-trip (native + placeholder)
    python3 designed_surface.py show <codes.jsonl> [n]      English / code / native surface / gloss
    python3 designed_surface.py check "<surface text>"      validate hand-written surface with word-level errors
    python3 designed_surface.py lookup <word_or_root>       bidirectional English <-> native root dictionary
    python3 designed_surface.py selftest                    run deterministic round-trip, gloss, & check tests
"""
import json
import os
import re
import sys

PARTICLES = {
    # roles (designed_grammar.md §4.1) and clause roles
    ":agent": "fa", ":theme": "fe", ":experiencer": "ke", ":patient": "pu", ":stimulus": "si", ":recipient": "ru",
    ":attribute": "ta", ":topic": "to", ":instrument": "mi", ":companion": "ko", ":source": "da", ":goal": "gu",
    ":location": "ne", ":time": "ti", ":cause": "sa", ":condition": "ve", ":purpose": "po", ":concession": "ze",
    ":quote": "li", ":name": "na", ":that": "zu", ":and": "e", ":of": "de",
    # structure
    ";": "ku", "@": "le", "_/N": "ma",
    # grammatical marks
    "~the/M": "ja", "~pl/M": "su", "~pres/M": "ca", "~fut/M": "ba", "~every/M": "ro", "~no/M": "no",
    "~some/M": "pi", "~gen/M": "ge", "~wh/M": "mo", "~coin/M": "zi",
    # V1.11 (designed_grammar.md §10-§11): modality, conclusion, imperative, evidentials, scale degrees
    "~advise/M": "di", "~oblig/M": "bi", "~able/M": "ka", "~so/M": "lu", "~imp/M": "ga",
    "~seen/M": "za", "~told/M": "te", "~inf/M": "jo", "~assume/M": "re",
    "~lo/M": "vi", "~hi/M": "gi", "~max/M": "vu",
    # V2.0: derivation marks (designed_grammar.md §9.3), comparison
    "~state/M": "nu", "~doer/M": "bo", "~result/M": "pe", "~more/M": "zo",
    # V3 (2026-11-28): high-frequency function words promoted to CV particles
    "not/M": "ni",
    "i/N": "me", "you/N": "do", "we/N": "mu", "he/N": "lo", "she/N": "la", "it/N": "ki", "they/N": "pa",
}
REF = "ri"                      # '#k' -> 'ri2'
CLAIM_REF = "se"                # '@s2' («@s2»/N) -> 'se2' (inter-claim event anaphora)
CLAIM_TOK_RE = re.compile(r"^«@(s\d+)»/N$")
MOODS = {"?", "!"}
CLASS_END = {"N": "o", "V": "i", "M": "e"}
END_CLASS = {v: k for k, v in CLASS_END.items()}
WORD = {v: k for k, v in PARTICLES.items()}
assert len(WORD) == len(PARTICLES), "particles must be distinct"
NAME_PLAIN = re.compile(r"^[A-Z][A-Za-z]*$")

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOTS_CANDIDATES = (
    os.path.join(_HERE, "plainspeak", "lexicon2", "roots_v3.json"),
    os.path.join(_HERE, "..", "..", "plainspeak", "lexicon2", "roots_v3.json"),
    os.path.join("plainspeak", "lexicon2", "roots_v3.json"),
)
ROOTS_PATH = next((p for p in _ROOTS_CANDIDATES if os.path.exists(p)), _ROOTS_CANDIDATES[0])
_ROOTS_CACHE = None


def load_roots(path=ROOTS_PATH):
    """Load bijective V3 native root tables: (lemma->root, root->lemma, scales_list)."""
    global _ROOTS_CACHE
    if _ROOTS_CACHE is not None and path == ROOTS_PATH:
        return _ROOTS_CACHE
    if os.path.exists(path):
        data = json.load(open(path))
        l2r = dict(data.get("roots", {}))
        r2l = {r: w for w, r in l2r.items()}
        scales = list(data.get("scales", []))
    else:
        l2r, r2l, scales = {}, {}, []
    res = (l2r, r2l, scales)
    if path == ROOTS_PATH:
        _ROOTS_CACHE = res
    return res


def is_native_word(w):
    """True if w is a valid hyphen-free V3 native content word (root + o/i/e)."""
    if len(w) < 4 or "-" in w or w[-1] not in END_CLASS or not w.islower():
        return False
    _, r2l, _ = load_roots()
    return w[:-1] in r2l


def is_surface_token(w):
    """True if w looks like a valid surface token (particle, ref, claim-ref, native word, placeholder -o/-i/-e, mood)."""
    if w in WORD or w in MOODS or re.fullmatch(rf"(?:{REF}|{CLAIM_REF})\d+", w):
        return True
    if is_native_word(w):
        return True
    if re.search(r"-[oie]$", w):
        return True
    return False


def render_token(t, native=True):
    if t in PARTICLES:
        return PARTICLES[t]
    if t in MOODS:
        return t
    if re.fullmatch(r"#\d+", t):
        return f"{REF}{t[1:]}"
    cm = CLAIM_TOK_RE.match(t)
    if cm:
        return f"{CLAIM_REF}{cm.group(1)[1:]}"
    if t.startswith("«") and "»" in t:
        name, c = t[1:t.index("»")], t.rsplit("/", 1)[1]
        if c == "N" and name[:1].isupper():     # a name
            return name if NAME_PLAIN.match(name) and name not in WORD else f"«{name}»"
        return f"«{name}»-{CLASS_END[c]}"       # a borrowed word keeps its class ending: «scrub»-i
    if "/" in t:
        w, c = t.rsplit("/", 1)
        if c in CLASS_END and w:
            if native:
                l2r, _, _ = load_roots()
                if w in l2r:
                    return f"{l2r[w]}{CLASS_END[c]}"
            return f"{w.replace(' ', '_')}-{CLASS_END[c]}"
    raise ValueError(f"no surface form for token {t!r}")


def render(code, native=True):
    return " ".join(render_token(t, native=native) for t in code) + "."


GLOSS_ABBREV = {
    ":agent": ":agt", ":theme": ":thm", ":experiencer": ":exp", ":patient": ":pat",
    ":stimulus": ":stm", ":recipient": ":rec", ":attribute": ":att", ":topic": ":top",
    ":instrument": ":ins", ":companion": ":com", ":source": ":src", ":goal": ":gol",
    ":location": ":loc", ":time": ":tim", ":cause": ":cau", ":condition": ":cnd",
    ":purpose": ":pur", ":concession": ":cnc", ":quote": ":quo",
    ":name": ":nam", ":that": ":tht", ":and": ":and", ":of": ":of",
    ";": ";", "@": "@", "_/N": "_",
}


def gloss_token(t, item_heads=None):
    if t in GLOSS_ABBREV:
        return GLOSS_ABBREV[t]
    cm = CLAIM_TOK_RE.match(t)
    if cm:
        return f"@{cm.group(1)}"
    if re.fullmatch(r"#\d+", t):
        k = int(t[1:])
        if item_heads and 1 <= k <= len(item_heads):
            return f"{t}={item_heads[k - 1]}"
        return t
    if t in MOODS:
        return t
    if "/" in t:
        w, c = t.rsplit("/", 1)
        if c == "V":
            return w.upper()
        return w
    return t


def gloss(code, native=True):
    """Two-line vertically aligned interlinear gloss: spoken surface over semantic meanings."""
    item_heads = []
    for t in code:
        if t.endswith("/V"):
            item_heads.append(t[:-2].upper())
        elif t.endswith("/N"):
            cm = CLAIM_TOK_RE.match(t)
            item_heads.append(f"@{cm.group(1)}" if cm else t[:-2].strip("«»"))
    surf = [render_token(t, native=native) for t in code]
    if surf:
        surf[-1] = surf[-1] + "."
    sem = [gloss_token(t, item_heads) for t in code]
    widths = [max(len(a), len(b)) for a, b in zip(surf, sem)]
    line1 = "  ".join(a.ljust(w) for a, w in zip(surf, widths)).rstrip()
    line2 = "  ".join(b.ljust(w) for b, w in zip(sem, widths)).rstrip()
    return f"{line1}\n{line2}"


def lex(text):
    """Surface words of one or more messages: list of messages, each a list of words."""
    msgs, cur, i, n = [], [], 0, len(text)
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
        elif ch == "«":
            if "»" not in text[i:]:
                raise ValueError(f"unclosed quotation at position {i}: {text[i:i+20]!r}")
            j = text.index("»", i) + 1
            while j < n and not text[j].isspace() and not (text[j] == "." and (j + 1 == n or text[j + 1].isspace())):
                j += 1                              # a borrowed word's class ending: «scrub»-i
            cur.append(text[i:j])
            i = j
        elif ch == "." and (i + 1 == n or text[i + 1].isspace()):
            msgs.append(cur)
            cur = []
            i += 1
        else:
            j = i
            while j < n and not text[j].isspace() and not (text[j] == "." and (j + 1 == n or text[j + 1].isspace())):
                j += 1
            cur.append(text[i:j])
            i = j
    if cur:
        msgs.append(cur)
    return msgs


def _suggest_word(w):
    """Find close valid particle or native root (edit distance <= 1) for helpful human-writing errors."""
    if len(w) <= 2:
        cands = [p for p in WORD if len(p) == len(w) and sum(a != b for a, b in zip(p, w)) == 1]
        return cands[:4]
    if w[-1] in END_CLASS:
        stem, end = w[:-1], w[-1]
        _, r2l, _ = load_roots()
        near = []
        for r, lem in r2l.items():
            if abs(len(r) - len(stem)) <= 1:
                if len(r) == len(stem) and sum(a != b for a, b in zip(r, stem)) == 1:
                    near.append(f"{r}{end} ({lem})")
                elif abs(len(r) - len(stem)) == 1:
                    sh, lg = (r, stem) if len(r) < len(stem) else (stem, r)
                    i = j = diff = 0
                    while i < len(sh) and j < len(lg):
                        if sh[i] == lg[j]:
                            i += 1; j += 1
                        else:
                            diff += 1; j += 1
                            if diff > 1:
                                break
                    if diff <= 1:
                        near.append(f"{r}{end} ({lem})")
        return near[:4]
    return []


def parse_word(w):
    if w in WORD:
        return WORD[w]
    if w in MOODS:
        return w
    if re.fullmatch(rf"{REF}\d+", w):
        return f"#{w[len(REF):]}"
    if re.fullmatch(rf"{CLAIM_REF}\d+", w):
        return f"«@s{w[len(CLAIM_REF):]}»/N"
    if w.startswith("«") and w.endswith("»"):
        return f"{w}/N"
    if w.startswith("«") and "»-" in w and w.rsplit("-", 1)[1] in END_CLASS:
        return f"{w.rsplit('-', 1)[0]}/{END_CLASS[w.rsplit('-', 1)[1]]}"
    if NAME_PLAIN.match(w):
        return f"«{w}»/N"
    if "-" in w:
        root, end = w.rsplit("-", 1)
        if end in END_CLASS and root:
            return f"{root.replace('_', ' ')}/{END_CLASS[end]}"
    if len(w) >= 4 and w[-1] in END_CLASS and w.islower():
        _, r2l, _ = load_roots()
        stem = w[:-1]
        if stem in r2l:
            return f"{r2l[stem]}/{END_CLASS[w[-1]]}"
    hint = _suggest_word(w)
    extra = f" (did you mean: {', '.join(hint)}?)" if hint else ""
    raise ValueError(f"not a surface word: {w!r}{extra}")


def parse(text):
    """One message's surface (native or placeholder) -> code tokens."""
    msgs = lex(text)
    if len(msgs) != 1:
        raise ValueError(f"expected one message, got {len(msgs)}")
    return [parse_word(w) for w in msgs[0]]


def check_surface(text, version="1.10por"):
    """Validate one or more hand-written surface messages, reporting errors in terms of surface words."""
    import designed_lang as dl
    dl.set_version(version)
    results = []
    try:
        msgs = lex(text)
    except ValueError as e:
        return [dict(index=0, ok=False, error=str(e), code=[], words=[])]
    for i, words in enumerate(msgs):
        code = []
        err = None
        for pos, w in enumerate(words):
            try:
                code.append(parse_word(w))
            except ValueError as e:
                err = f"word {pos + 1} ({w!r}): {e}"
                break
        if err is None:
            gerr = dl.check11(code)
            if gerr is not None:
                m = re.search(r"token (\d+)", gerr)
                if m and int(m.group(1)) < len(words):
                    idx = int(m.group(1))
                    gerr = f"word {idx + 1} ({words[idx]!r}): {gerr}"
                err = gerr
        results.append(dict(index=i, ok=(err is None), error=err, code=code, words=words))
    return results


def lookup(query):
    """Bidirectional lookup: English lemma, native root, native word, or CV particle."""
    q = query.strip()
    l2r, r2l, scales = load_roots()
    scale_by = {}
    for s in scales:
        scale_by[s["pos"]] = ("upper", s["neg"], s["neg_root"])
        scale_by[s["neg"]] = ("lower", s["pos"], s["pos_root"])
    ql = q.lower()
    out = []
    if ql in WORD:
        out.append(f"particle '{ql}' -> {WORD[ql]}")
    for tok, p in PARTICLES.items():
        if tok == q or tok.split("/")[0] == ql or tok.lstrip(":~").split("/")[0] == ql:
            out.append(f"code '{tok}' -> particle '{p}'")
    if ql in l2r:
        r = l2r[ql]
        line = f"lemma '{ql}' -> root '{r}': noun {r}o | verb {r}i | mod {r}e"
        if ql in scale_by:
            side, opp, opp_r = scale_by[ql]
            line += f"  [polar {side}, opposite: '{opp}' = {opp_r}e]"
        out.append(line)
    if ql in r2l:
        lem = r2l[ql]
        out.append(f"root '{ql}' -> lemma '{lem}': {ql}o (N) | {ql}i (V) | {ql}e (M)")
    elif len(ql) >= 4 and ql[-1] in END_CLASS and ql[:-1] in r2l:
        r = ql[:-1]
        lem = r2l[r]
        cls = END_CLASS[ql[-1]]
        line = f"word '{ql}' -> {lem}/{cls} (root '{r}': {r}o N | {r}i V | {r}e M)"
        if lem in scale_by:
            side, opp, opp_r = scale_by[lem]
            line += f"  [polar {side}, opposite: '{opp}' = {opp_r}e]"
        out.append(line)
    return out


def codes_in(path):
    for l in open(path):
        r = json.loads(l)
        if "sentences" in r:
            for s in r["sentences"]:
                yield s["text"], s["code"]
        elif "code" in r:
            yield r.get("text", ""), r["code"]


def test(paths):
    for mode_name, nat in (("native", True), ("placeholder", False)):
        n = bad = 0
        for p in paths:
            for _, c in codes_in(p):
                n += 1
                try:
                    ok = parse(render(c, native=nat)) == c
                except ValueError as e:
                    ok = False
                    if bad < 5:
                        print(f"  [{mode_name}] error:", e, c)
                if not ok:
                    bad += 1
                    if bad <= 5:
                        print(f"  [{mode_name}] mismatch:", c)
        print(f"round trip ({mode_name:11s}): {n - bad}/{n} messages")
        if bad:
            return False
    return True


def selftest():
    import designed_lang as dl
    dl.set_version("1.10por")
    l2r, r2l, scales = load_roots()
    assert len(l2r) >= 950 and len(l2r) == len(r2l) and len(scales) == 42
    samples = [
        ["have/V", "~pres/M", ":agent", "project/N", "~the/M", ":theme", "parser/N", "fast/M"],
        ["reduce/V", "~fut/M", "not/M", ":agent", "parser/N", "fast/M", ":theme", "bug/N", "~pl/M"],
        ["adopt/V", "~oblig/M", "~so/M", ":agent", "we/N", ":theme", "it/N"],
        ["be/V", "~pres/M", "happy/M", ":theme", "«Mia»/N"],
    ]
    for code in samples:
        s_nat = render(code, native=True)
        s_plc = render(code, native=False)
        assert parse(s_nat) == code, (code, s_nat)
        assert parse(s_plc) == code, (code, s_plc)
        res = check_surface(s_nat)
        assert len(res) == 1 and res[0]["ok"], (s_nat, res)
    # Check word-level grammar error reporting on invalid surface
    bad_g = check_surface(f"{l2r['be']}i ca fe Mia ta {l2r['happy']}e.")
    assert not bad_g[0]["ok"] and f"word 6 ('{l2r['happy']}e')" in bad_g[0]["error"], bad_g
    # Check function particles
    assert render(["adopt/V", "~oblig/M", "not/M", ":agent", "we/N", ":theme", "it/N"], native=True) == \
        f"{l2r['adopt']}i bi ni fa mu fe ki."
    # Check helpful typo suggestion in check_surface
    bad_word = l2r["big"] + "x"
    bad_s = f"{l2r['be']}i ca fe Mia ta {l2r['big'][:-1]}ke."
    # Corrupt one letter of a valid 5-letter root
    r5 = next(r for r in r2l if len(r) == 5)
    typo = ("a" if r5[0] != "a" else "e") + r5[1:] + "o"
    chk = check_surface(f"{l2r['be']}i ca fe {typo}.")
    assert not chk[0]["ok"] and "did you mean" in chk[0]["error"], chk
    # Check gloss produces 2 lines
    g = gloss(samples[0], native=True)
    assert len(g.splitlines()) == 2 and "HAVE" in g, g
    print("selftest ok (native + placeholder round-trip, function particles, gloss, & surface checker verified)")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "test"
    if cmd == "selftest":
        selftest()
    elif cmd == "test":
        paths = sys.argv[2:] or ["plainspeak/designed_v3n/codes.jsonl"]
        sys.exit(0 if test(paths) else 1)
    elif cmd == "show":
        k = int(sys.argv[3]) if len(sys.argv) > 3 else 5
        for i, (t, c) in enumerate(codes_in(sys.argv[2])):
            if i >= k:
                break
            print(t)
            print("  code:  ", " ".join(c))
            print("  native:", render(c, native=True))
            for gl in gloss(c, native=True).splitlines():
                print("  gloss: ", gl)
    elif cmd == "check":
        txt = " ".join(sys.argv[2:])
        res = check_surface(txt)
        ok_all = True
        for r in res:
            if r["ok"]:
                print(f"msg {r['index'] + 1}: OK")
                print(gloss(r["code"], native=True))
            else:
                ok_all = False
                print(f"msg {r['index'] + 1}: ERROR — {r['error']}")
        sys.exit(0 if ok_all else 1)
    elif cmd == "lookup":
        for q in sys.argv[2:]:
            hits = lookup(q)
            print("\n".join(hits) if hits else f"no match for {q!r}")
