"""Thought Compiler & Semantic Linter (V3 / Goal A + C).

Compiles structured thought documents between:
  - Canonical semantic form:  s4 [inf <- s2, s3] REQUIRE +~pres +~so :agent animal +~gen :theme vitamin +~pl
  - Spoken conlang surface:   s4 [jo <- s2, s3] require-i ca lu fa animal-o ge fe vitamin-o su.
  - Designed-language AST:    designed_lang.parse11 / designed_drs / designed_discourse

Deterministic clarity checks (zero GPU, explainable diagnostics):
  E01 syntax             designed_lang.check11 grammatical validity
  E02 drs-scope          designed_drs.check scope/accessibility violations (e.g. #k out of negation)
  E03 ref-error          designed_discourse.resolve_story dangling/ambiguous '@' references
  W03 unresolved-pronoun bare 3rd-person/demonstrative pronoun left unresolved
  E04 epistemic-missing  claim lacks epistemic tag (seen | told | assume | goal | inf)
  E05 certainty-leak     unmarked/high-certainty inference depends on 'assume' or '~lo' ancestor
  E06 is-ought           inferred normative (~oblig / ~advise) has no 'goal' / normative ancestor
  E07 circular           cycle in the ':from' justification graph
  E08 contradiction      direct P vs not-P conflict on matching predicate and core arguments
  E09 negated-bridge     negated premise directly involves or contradicts concepts of a conclusion
  E10 ungrounded-concept conclusion introduces content concepts absent from positive premises
  E11 disconnected-proof conclusion concepts are not connected through the positive premise graph
  W12 polysemous-term    polysemous core noun/verb (designed_nounmap / designed_verbmap) used across chain
  E14 role-swap          illicit argument reversal (A->B concluded from B->A) or causal/taxonomic inversion
  E15 conditional-fallacy affirming consequent, denying antecedent, or detaching unmet ':condition'
  E16 quantifier-leap    universal (~every/~no) or generic (~gen) conclusion smuggled from weaker premises
  W17 compound-claim     single claim packs multiple unlinked top-level events (needs split or :cause/:condition)
  W18 exclusivity-claim  unargued 'only' exclusivity claim (what rules out alternative mechanisms?)
  W19 necessity-only     conclusion derived from 'if not P then failure' (necessary, not yet proven sufficient)

Commands:
    python3 designed_lint.py selftest
    python3 designed_lint.py check <doc.thought> [--surface] [--canonical]
    python3 designed_lint.py merge <a.thought> <b.thought> [...] [--out merged.thought] [--mermaid [graph.mmd]]
    python3 designed_lint.py mermaid <doc.thought> [--out graph.mmd] [--surface] [--lr]
    python3 designed_lint.py ebank [--data plainspeak/clarity_ebank_gold/val.jsonl ...]
    python3 designed_lint.py demo [--mermaid]
"""
import argparse
import collections
import json
import math
import os
import re
import sys

import designed_discourse as dd
import designed_drs as drs
import designed_lang as dl
import designed_surface as dsf

try:
    import designed_nounmap as dnm
    POLY_NOUNS = {n for n, _, k, _ in dnm.MAP if k != "keep"}
    NOUN_SYNONYMS = dict(getattr(dnm, "SYNONYMS", {}))
except Exception:
    POLY_NOUNS = set()
    NOUN_SYNONYMS = {}

try:
    import designed_verbmap as dvm
    POLY_VERBS = {v for v, _, k, _ in dvm.MAP if k != "keep"}
except Exception:
    POLY_VERBS = set()

EPISTEMIC_TAGS = {"seen", "told", "assume", "goal", "inf"}
EPISTEMIC_SURFACE = {"seen": "za", "told": "te", "assume": "re", "goal": "di", "inf": "jo"}
SURFACE_EPISTEMIC = {v: k for k, v in EPISTEMIC_SURFACE.items()}
NORMATIVE_MODS = {"~oblig", "~advise"}
VALID_TILDE_MARKS = {t for t in dsf.PARTICLES if t.startswith("~")}
NOUN_ONLY_MARKS = {"~the", "~pl", "~every", "~no", "~some", "~gen", "~coin"}
VERB_ONLY_MARKS = {"~pres", "~fut", "~advise", "~oblig", "~able", "~imp", "~so"}
EXCLUSIVITY_MODS = {"only", "solely", "exclusively"}

# Function / boilerplate lemmas excluded from conceptual support graphs
LIGHT_VERBS = {"be", "have", "do", "make", "get", "take", "give", "use", "occur", "happen", "become", "include",
               "contain", "consist", "cause", "allow", "help", "let", "need", "require", "provide", "mean", "call"}
STOP_CONCEPTS = {
    "the", "for", "our", "your", "their", "its", "has", "have", "had", "will", "would", "can", "could", "should", "must",
    "thing", "something", "anything", "everything", "nothing", "someone", "anyone", "everyone", "nobody", "none",
    "kind", "type", "way", "part", "form", "example", "object", "item", "stuff", "one", "two", "three", "other",
    "another", "else", "same", "different", "certain", "various", "many", "much", "more", "most", "less", "few",
    "some", "any", "all", "every", "each", "both", "several", "such", "very", "also", "then", "than", "when",
    "where", "if", "while", "because", "since", "so", "and", "or", "but", "not", "never", "no", "yes", "well",
    "just", "only", "about", "around", "over", "under", "into", "onto", "from", "with", "without", "within",
    "through", "between", "among", "during", "before", "after", "above", "below", "near", "far", "here", "there",
    "now", "usually", "often", "always", "sometimes", "likely", "unlikely", "able", "possible", "necessary",
    "therefore", "thus", "hence", "however", "moreover", "furthermore", "besides", "instead", "nonetheless",
    "nevertheless", "accordingly", "consequently", "actually", "really", "indeed", "clearly", "obviously",
    "certainly", "definitely", "probably", "perhaps", "maybe",
    "it", "its", "they", "them", "their", "he", "him", "his", "she", "her", "we", "us", "our", "i", "me", "my",
    "you", "your", "this", "that", "these", "those", "which", "who", "what", "whose", "_",
}
BARE_PRONS = {"he", "she", "it", "they", "him", "her", "them", "this", "that", "these", "those"}


def norm_concept(w):
    """Light, deterministic morphological stemmer so 'nutrients'/'nutrient', 'electrical'/'electric',
    'living'/'live', 'brighter'/'bright' align in the concept graph without external libraries."""
    if not w:
        return ""
    w = w.strip().lstrip("@")
    if w.startswith("«") and "»" in w:
        w = w[1:w.index("»")]
    w = w.lower().replace("_", " ").strip()
    if not w or w.startswith("~") or w.startswith("#") or w.startswith(":") or w in STOP_CONCEPTS:
        return ""
    if w in NOUN_SYNONYMS:
        w = NOUN_SYNONYMS[w]
    # keep first token if multiword, or split cleanly
    if " " in w:
        parts = [norm_concept(p) for p in w.split()]
        parts = [p for p in parts if p]
        return parts[0] if len(parts) == 1 else " ".join(parts)
    if re.fullmatch(r"\d+(\.\d+)?", w):
        return w
    if len(w) <= 2:
        return ""
    for suf, rep in (("ies", "y"), ("ical", ""), ("ational", "ate"), ("tion", "t"), ("sion", "s"),
                     ("ness", ""), ("ment", ""), ("ity", ""), ("ing", ""), ("ied", "y"),
                     ("ier", "y"), ("iest", "y"), ("ers", ""), ("er", ""), ("est", ""),
                     ("ed", ""), ("es", ""), ("ly", ""), ("al", ""), ("ic", "")):
        if len(w) > len(suf) + 3 and w.endswith(suf):
            w = w[:-len(suf)] + rep
            break
    else:
        if len(w) >= 4 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
            w = w[:-1]
    return "" if (len(w) <= 2 or w in STOP_CONCEPTS) else w


def parse_canonical(text):
    """Parse readable canonical semantic notation (dl.show11 style) OR raw code tokens OR spoken surface text
    (V3 native roots or English placeholder roots) into designed_lang code tokens."""
    s = text.strip()
    if not s:
        return []
    # Tokenize keeping «...» intact
    toks = re.findall(r"«[^»]+»(?:/[NVM]|-[oie])?|[^\s]+", s)
    # Already raw code tokens (contain /V /N /M)?
    if any(re.search(r"/[NVM]$", t) for t in toks):
        return toks
    # Spoken surface form: ends with '.' OR contains -o/-i/-e endings OR uses surface particles/native roots
    # (canonical notation always uses ALL-CAPS verbs or ':' roles or '+' modifiers)
    has_canon_sig = any(t.startswith((":", "+")) or (t.isupper() and any(ch.isalpha() for ch in t)) for t in toks)
    if s.endswith(".") or re.search(r"(?:^|\s)[^\s]+-[oie](?:\s|$|\.)", s) or (
        not has_canon_sig and toks and all(
            dsf.is_surface_token(t.rstrip(".")) or dsf.NAME_PLAIN.match(t.rstrip(".")) or t.startswith("«")
            for t in toks
        )
    ):
        return dsf.parse(s)
    out = []
    items = []   # [(head_lower, kind)] in writing order for symbolic '#noun' intra-claim resolution
    for t in toks:
        if t in (";", "@", "?", "!") or t.startswith(":") or re.fullmatch(r"#\d+", t):
            out.append(t)
        elif t.startswith("#") and len(t) > 1:
            # Symbolic intra-claim reference: '#check' or '#«practitioner»' -> '#k' of most recent matching entity
            want = t[1:].strip("«»").lower()
            hit = None
            for idx in range(len(items) - 1, -1, -1):
                if items[idx][1] == "N" and items[idx][0] == want:
                    hit = idx + 1
                    break
            out.append(f"#{hit}" if hit is not None else t)
        elif re.fullmatch(r"@s\d+", t):
            # Inter-claim event anaphora: '@s2' -> '«@s2»/N' (spoken surface 'se2')
            out.append(f"«{t}»/N")
            items.append((t.lower(), "N"))
        elif t.startswith("+"):
            out.append(f"{t[1:]}/M")
        elif t.startswith("~"):
            out.append(f"{t}/M")
        elif t.startswith("«") and t.endswith("»"):
            out.append(f"{t}/N")
            items.append((t[1:-1].lower(), "N"))
        elif t.isupper() and any(ch.isalpha() for ch in t):
            out.append(f"{t.lower()}/V")
            items.append((t.lower(), "V"))
        else:
            out.append(f"{t}/N")
            items.append((t.lower(), "N"))
    return out


class Claim:
    def __init__(self, cid, code, epistemic=None, parents=None, cert=None, raw_text=""):
        self.id = cid
        self.code = code
        self.epistemic = epistemic          # seen | told | assume | goal | inf | None
        self.parents = list(parents or [])  # list of parent claim ids
        self.cert = cert                    # hi | mid | lo | None
        self.raw_text = raw_text
        self.st = None
        bad_tilde = [t for t in (code or []) if t.startswith("~") and t not in VALID_TILDE_MARKS]
        if bad_tilde:
            self.syntax_err = (f"unknown grammar mark {bad_tilde[0]!r} "
                               f"(remove '~' for content modifiers, or use a valid ~mark)")
        else:
            self.syntax_err = dl.check11(code) if code else "empty message"
        if self.syntax_err is None:
            try:
                self.st = dl.parse11(code)
            except dl.ParseError as e:
                self.syntax_err = str(e)

    def canonical(self):
        hdr = f"{self.id}"
        meta = []
        if self.epistemic:
            meta.append(self.epistemic)
        if self.cert:
            meta.append(f"~{self.cert}")
        if self.parents:
            meta.append(f"<- {', '.join(self.parents)}")
        tag = f" [{' '.join(meta)}]" if meta else ""
        body = dl.show11(self.code) if self.code else ""
        body = re.sub(r"«@(s\d+)»", r"@\1", body)
        return f"{hdr}{tag}  {body}"

    def surface(self, native=True):
        meta = []
        if self.epistemic:
            meta.append(EPISTEMIC_SURFACE.get(self.epistemic, self.epistemic))
        if self.cert:
            meta.append({"lo": "vi", "hi": "gi", "max": "vu"}.get(self.cert, self.cert))
        if self.parents:
            meta.append(f"<- {', '.join(self.parents)}")
        tag = f" [{' '.join(meta)}]" if meta else ""
        body = dsf.render(self.code, native=native) if self.code else ""
        return f"{self.id}{tag}  {body}"

    def gloss(self, native=True):
        meta = []
        if self.epistemic:
            meta.append(EPISTEMIC_SURFACE.get(self.epistemic, self.epistemic))
        if self.cert:
            meta.append({"lo": "vi", "hi": "gi", "max": "vu"}.get(self.cert, self.cert))
        if self.parents:
            meta.append(f"<- {', '.join(self.parents)}")
        tag = f" [{' '.join(meta)}]" if meta else ""
        if not self.code:
            return f"{self.id}{tag}"
        g1, g2 = dsf.gloss(self.code, native=native).splitlines()
        prefix = f"{self.id}{tag}  "
        return f"{prefix}{g1}\n{' ' * len(prefix)}{g2}"


HEADER_RE = re.compile(r"^(s\d+|\d+)(?:\s*\[([^\]]*)\])?\s*(?:[.:|]\s*|\s+)(.*)$")


def parse_doc(text):
    """Parse a multi-line thought document (canonical semantic or spoken surface) into [Claim]."""
    claims = []
    auto_id = 0
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = HEADER_RE.match(line)
        ep = cert = None
        parents = []
        if m:
            cid, meta, body = m.group(1), (m.group(2) or "").strip(), m.group(3).strip()
            if cid.isdigit():
                cid = f"s{cid}"
            if meta:
                if "<-" in meta:
                    left, right = meta.split("<-", 1)
                    parents = [p.strip() for p in re.split(r"[,\s]+", right.strip()) if p.strip()]
                    parents = [f"s{p}" if p.isdigit() else p for p in parents]
                else:
                    left = meta
                for tok in left.split():
                    t = tok.strip().lstrip("~")
                    if t in EPISTEMIC_TAGS:
                        ep = t
                    elif t in SURFACE_EPISTEMIC:
                        ep = SURFACE_EPISTEMIC[t]
                    elif t in ("lo", "mid", "hi", "max"):
                        cert = t
                    elif t in ("vi", "gi", "vu"):
                        cert = {"vi": "lo", "gi": "hi", "vu": "max"}[t]
        else:
            auto_id += 1
            cid, body = f"s{auto_id}", line
        code = parse_canonical(body)
        # Also detect inline epistemic/certainty marks inside the AST
        if ep is None:
            for mark, name in (("~seen/M", "seen"), ("~told/M", "told"), ("~assume/M", "assume"),
                               ("~inf/M", "inf"), ("~so/M", "inf")):
                if mark in code:
                    ep = name
                    break
        if cert is None:
            if "~lo/M" in code:
                cert = "lo"
            elif "~hi/M" in code:
                cert = "hi"
        claims.append(Claim(cid, code, epistemic=ep, parents=parents, cert=cert, raw_text=body))
    return claims


def top_events(st):
    used = {t for v in st["events"] for t in v["roles"].values()} | \
        {e["that"] for e in st["entities"] if e.get("that")}
    return [v for v in st["events"] if v["id"] not in used]


def claim_polarity(st):
    """True if any top-level event of st is negated via designed_drs.is_negated.
    Double-negative necessity rules ('not Q :condition not P' == 'Q => P') are positive implications."""
    tops = top_events(st)
    evs_by_id = {v["id"]: v for v in st["events"]}
    for v in tops:
        if drs.is_negated(st, v["id"]):
            cev = claim_condition_event(v, evs_by_id)
            if cev is not None and drs.is_negated(st, cev["id"]):
                continue   # contrapositive necessity rule: (not P => not Q) == (Q => P)
            return True
    return False


CLAIM_REF_HEAD_RE = re.compile(r"^«@(s\d+)»$")


def claim_refs_in(st):
    """Return list of referenced claim ids ('s2', ...) via '@s2' event-anaphora entities in st."""
    if st is None:
        return []
    out = []
    for e in st["entities"]:
        m = CLAIM_REF_HEAD_RE.match(e["head"])
        if m:
            out.append(m.group(1))
    return list(dict.fromkeys(out))


def extract_concepts(st, resolved_map=None, include_verbs=True, claim_concepts=None):
    """Extract normalized content concepts and clause-local concept pairs from a parsed AST."""
    ents = {e["id"]: e for e in st["entities"]}
    evs = {v["id"]: v for v in st["events"]}
    resolved_map = resolved_map or {}
    claim_concepts = claim_concepts or {}
    concepts = set()
    ent_concepts = {}

    for eid, e in ents.items():
        cs = set()
        cm = CLAIM_REF_HEAD_RE.match(e["head"])
        if cm:
            ref_cid = cm.group(1)
            cs.add(f"@{ref_cid}")
            if ref_cid in claim_concepts:
                cs |= claim_concepts[ref_cid]
        else:
            h = norm_concept(e["head"])
            if h:
                cs.add(h)
        if eid in resolved_map and resolved_map[eid] is not None:
            for w in resolved_map[eid].words():
                nw = norm_concept(w)
                if nw:
                    cs.add(nw)
        for m in e.get("mods", []):
            nm = norm_concept(m)
            if nm:
                cs.add(nm)
        ent_concepts[eid] = cs
        concepts |= cs

    # Propagate :of and :name links into the owning entity's local concept set
    for eid, e in ents.items():
        for rel in ("of", "name"):
            t = e.get(rel)
            if t in ent_concepts:
                ent_concepts[eid] |= ent_concepts[t]

    # Collect per-event concept sets (for positive/negated edge graphs and role pairs)
    ev_blocks = []
    for v in st["events"]:
        vc = set()
        if include_verbs:
            nv = norm_concept(v["verb"])
            if nv and v["verb"] not in LIGHT_VERBS:
                vc.add(nv)
        for m in v.get("mods", []):
            nm = norm_concept(m)
            if nm:
                vc.add(nm)
        arg_groups = []
        for r, t in v["roles"].items():
            if t in ent_concepts:
                vc |= ent_concepts[t]
                if ent_concepts[t]:
                    arg_groups.append((r, ent_concepts[t]))
        concepts |= vc
        ev_blocks.append((v, drs.is_negated(st, v["id"]), vc, arg_groups))

    # Also collect whole-message concept pairs (since multi-clause sentences link concepts via #k / :that / :time)
    return concepts, ent_concepts, ev_blocks


def has_normative(st):
    return any(m in NORMATIVE_MODS for v in st["events"] for m in v.get("mods", []))


MODAL_MODS = {"~oblig", "~advise", "~able"}
CORE_MATCH_ROLES = (
    "agent", "experiencer", "patient", "theme", "recipient", "stimulus",
    "attribute", "topic", "instrument", "companion", "source", "goal",
)
ASYM_ROLE_PAIRS = (
    ("agent", "patient"), ("agent", "theme"), ("agent", "recipient"),
    ("agent", "goal"), ("agent", "source"),
    ("experiencer", "stimulus"), ("experiencer", "theme"),
    ("theme", "recipient"), ("theme", "goal"), ("theme", "source"),
    ("source", "goal"), ("theme", "attribute"),
)
EXIST_MODS = {"~some", "some", "many", "most", "several", "few"}
EXIST_HEADS = {"someone", "something", "somebody"}
UNIV_MODS = {"~every", "all", "every"}


def entity_descriptor(eid, st, resolved_map):
    """Rich discourse-aware entity descriptor for role matching, contradictions, and conditionals."""
    ents = {e["id"]: e for e in st["entities"]}
    e = ents[eid]
    ref = (resolved_map or {}).get(eid)
    is_at = e["head"].startswith("@")
    ref_id = f"R{ref.id}" if ref is not None else None
    is_named = bool((ref and ref.name) or dl.is_name(e["head"] + "/N") or e.get("name"))
    if ref is not None and ref.name:
        head = norm_concept(ref.name)
        label = ref.name
    elif e.get("name") in ents:
        head = norm_concept(ents[e["name"]]["head"])
        label = ents[e["name"]]["head"]
    elif ref is not None:
        head = norm_concept(ref.head)
        label = ref.head
    else:
        head = norm_concept(e["head"])
        label = e["head"].lstrip("@")
    mods = frozenset(m for m in (norm_concept(x) for x in e.get("mods", [])) if m)
    if ref is not None and ref.mods:
        # Don't inflate bare @-ref with extra mods unless needed; keep surface mods on ref for non-at
        ref_mods = frozenset(m for m in (norm_concept(x) for x in ref.mods) if m)
        if is_at and not mods:
            mods = ref_mods
    owner = None
    if ref is not None and ref.owner is not None:
        if isinstance(ref.owner, str):
            owner = ref.owner
        else:
            owner = f"R{ref.owner.id}"
    elif e.get("of") in ents:
        oe = ents[e["of"]]
        oref = (resolved_map or {}).get(e["of"])
        owner = f"R{oref.id}" if oref is not None else norm_concept(oe["head"])
    return dict(ref_id=ref_id, head=head, mods=mods, owner=owner, is_named=is_named, is_at=is_at, label=label)


def entities_match(d1, d2, relax_mods=False):
    """True if two entity descriptors refer to the same entity/concept in role-aware checks."""
    if d1["ref_id"] and d2["ref_id"]:
        if d1["ref_id"] == d2["ref_id"]:
            return True
        if d1["is_named"] or d2["is_named"]:
            return False
        if d1["is_at"] and d2["is_at"]:
            return False
    if not d1["head"] or d1["head"] != d2["head"]:
        return False
    if d1["owner"] and d2["owner"] and d1["owner"] != d2["owner"]:
        return False
    if not relax_mods and d1["mods"] and d2["mods"] and not (d1["mods"] <= d2["mods"] or d2["mods"] <= d1["mods"]):
        return False
    return True


ERGATIVE_ROLES = {"agent", "theme", "patient", "experiencer"}


def event_role_descs(v, st, resolved_map):
    ents = {e["id"]: e for e in st["entities"]}
    evs = {ev["id"]: ev for ev in st["events"]}
    out = {}
    for r in CORE_MATCH_ROLES:
        t = v["roles"].get(r)
        if t in ents:
            d = entity_descriptor(t, st, resolved_map)
            if d["head"] or d["ref_id"]:
                out[r] = d
        elif t in evs:
            sv = evs[t]
            h = norm_concept(sv["verb"]) or sv["verb"]
            out[r] = dict(ref_id=None, head=h, mods=frozenset(), owner=None,
                          is_named=False, is_at=False, label=sv["verb"].upper())
    return out


def claim_condition_event(v, evs_by_id):
    """Return the :condition event for top-level event v (directly on v, or attached to an unclosed child event)."""
    if "condition" in v["roles"] and v["roles"]["condition"] in evs_by_id:
        return evs_by_id[v["roles"]["condition"]]
    for r, t in v["roles"].items():
        if r != "quote" and t in evs_by_id:
            sub = evs_by_id[t]
            if "condition" in sub["roles"] and sub["roles"]["condition"] in evs_by_id:
                return evs_by_id[sub["roles"]["condition"]]
    return None


def event_modal_sig(v):
    return frozenset(m for m in v.get("mods", []) if m in MODAL_MODS)


def events_match(v1, st1, r1, v2, st2, r2, check_modal=False, subset_v1_in_v2=False):
    """Propositional match on verb + core roles (ignoring negation, tense, ~so/~lo).
    When subset_v1_in_v2=True, v2 (e.g. an established fact with extra :agent/:instrument) satisfies
    pattern v1 (e.g. a conditional antecedent) if all roles of v1 are present and match in v2."""
    if v1["verb"] != v2["verb"]:
        n1, n2 = norm_concept(v1["verb"]), norm_concept(v2["verb"])
        if not n1 or n1 != n2:
            return False
    if check_modal and event_modal_sig(v1) != event_modal_sig(v2):
        return False
    rd1 = event_role_descs(v1, st1, r1)
    rd2 = event_role_descs(v2, st2, r2)
    # Single-argument ergative/intransitive alternation (e.g. "car starts": :theme car == :agent car)
    if len(rd1) == 1 and len(rd2) == 1:
        (k1, d1), = rd1.items()
        (k2, d2), = rd2.items()
        if k1 == k2 or (k1 in ERGATIVE_ROLES and k2 in ERGATIVE_ROLES):
            return entities_match(d1, d2)
        return False
    if subset_v1_in_v2:
        if not rd1 or not (set(rd1.keys()) <= set(rd2.keys())):
            return False
        return all(entities_match(rd1[r], rd2[r]) for r in rd1)
    if set(rd1.keys()) != set(rd2.keys()):
        return False
    for r in rd1:
        if not entities_match(rd1[r], rd2[r]):
            return False
    return True


def event_summary(v, st, resolved_map):
    rd = event_role_descs(v, st, resolved_map)
    neg = "not " if drs.is_negated(st, v["id"]) else ""
    args = " ".join(f":{r} {d['label']}" for r, d in rd.items())
    return f"{neg}{v['verb'].upper()}" + (f" {args}" if args else "")


def quant_level(e):
    """Return (label, rank) for an entity's quantifier strength:
       neg_univ (3) | univ (3) | gen (2) | some (1) | part (0)."""
    mods = set(e.get("mods", []))
    h = e["head"].lstrip("@")
    if drs.neg_quantified(e):
        return ("~no", 3)
    if drs.universal(e) or (mods & UNIV_MODS):
        return ("~every", 3)
    if "~gen" in mods:
        return ("~gen", 2)
    if h in EXIST_HEADS or (mods & EXIST_MODS):
        return ("~some", 1)
    return ("particular", 0)


def canonical_atom(v, st, resolved_map):
    """Normalized (verb, tuple(role -> entity_key)) signature for direct contradiction checks."""
    rd = event_role_descs(v, st, resolved_map)
    args = []
    for r in sorted(rd):
        d = rd[r]
        key = d["ref_id"] if (d["ref_id"] and (d["is_named"] or d["is_at"])) else (
            f"{d['head']}:{'+'.join(sorted(d['mods']))}" if d["mods"] else d["head"]
        )
        if d["owner"]:
            key = f"{key}:of:{d['owner']}"
        if key:
            args.append((r, key))
    return (v["verb"], tuple(args))


def check_role_swaps(premise_claims, p_res, conc_claim, c_res):
    """E14: Detect illicit argument-role swaps, causal/conditional reversals, and taxonomic BE inversions."""
    diags = []
    h_st = conc_claim.st
    if h_st is None:
        return diags
    h_evs = {v["id"]: v for v in h_st["events"]}

    # Collect positive unconditional premise events + taxonomy edges (BE :theme X :attribute Y)
    prem_events = []      # (cid, v, st, rmap, neg)
    tax_adj = collections.defaultdict(set)
    tax_edge_src = {}
    for pc, rmap in zip(premise_claims, p_res):
        if pc.st is None:
            continue
        p_evs = {v["id"]: v for v in pc.st["events"]}
        for v in top_events(pc.st):
            vneg = drs.is_negated(pc.st, v["id"])
            prem_events.append((pc.id, v, pc.st, rmap, vneg, p_evs))
            if not vneg and "condition" not in v["roles"] and v["verb"] in ("be", "become"):
                rd = event_role_descs(v, pc.st, rmap)
                if "theme" in rd and "attribute" in rd:
                    d_t, d_a = rd["theme"], rd["attribute"]
                    if not (d_t["is_named"] and d_a["is_named"]) and d_t["head"] and d_a["head"] and d_t["head"] != d_a["head"]:
                        tax_adj[d_t["head"]].add(d_a["head"])
                        tax_edge_src[(d_t["head"], d_a["head"])] = pc.id

    for hv in top_events(h_st):
        if "condition" in hv["roles"]:
            continue
        hneg = drs.is_negated(h_st, hv["id"])
        hrd = event_role_descs(hv, h_st, c_res)

        # 1. Direct binary asymmetric role swap on same verb & polarity
        for r1, r2 in ASYM_ROLE_PAIRS:
            if r1 not in hrd or r2 not in hrd:
                continue
            d1, d2 = hrd[r1], hrd[r2]
            if entities_match(d1, d2):
                continue
            if hv["verb"] in ("be", "become") and (r1, r2) == ("theme", "attribute") and d1["is_named"] and d2["is_named"]:
                continue
            # Check if any premise supports forward direction (r1~d1, r2~d2)
            fwd_ok = False
            swapped_pid = None
            for pid, pv, pst, prmap, pneg, _ in prem_events:
                if pneg != hneg or "condition" in pv["roles"] or pv["verb"] != hv["verb"]:
                    continue
                prd = event_role_descs(pv, pst, prmap)
                if r1 in prd and r2 in prd:
                    if entities_match(prd[r1], d1, relax_mods=True) and entities_match(prd[r2], d2, relax_mods=True):
                        fwd_ok = True
                        break
                    if entities_match(prd[r1], d2, relax_mods=True) and entities_match(prd[r2], d1, relax_mods=True):
                        swapped_pid = pid
            if not fwd_ok and swapped_pid is not None:
                diags.append((
                    "E14",
                    f"role swap relative to {swapped_pid}: {hv['verb'].upper()} swaps "
                    f":{r1} ({d1['label']}) and :{r2} ({d2['label']})"
                ))

        # 2. Transitive illicit conversion on BE :theme A :attribute B (when premises show B ->+ A, not A ->+ B)
        if not hneg and hv["verb"] in ("be", "become") and "theme" in hrd and "attribute" in hrd:
            d_t, d_a = hrd["theme"], hrd["attribute"]
            if not (d_t["is_named"] and d_a["is_named"]) and d_t["head"] and d_a["head"] and d_t["head"] != d_a["head"]:
                a_to_b = d_a["head"] in bfs_dist(tax_adj, d_t["head"])
                b_to_a = d_t["head"] in bfs_dist(tax_adj, d_a["head"])
                # Avoid duplicating if 1-hop direct swap already reported above
                direct_swap = (d_a["head"], d_t["head"]) in tax_edge_src
                if not a_to_b and b_to_a and not direct_swap:
                    diags.append((
                        "E14",
                        f"illicit conversion: premises show '{d_a['label']}' -> '{d_t['label']}' transitively, "
                        f"which does not entail '{d_t['label']}' -> '{d_a['label']}'"
                    ))

        # 3. Clause-level :cause reversal (premises: A :cause B; conclusion: B :cause A)
        for crel in ("cause",):
            if crel in hv["roles"] and hv["roles"][crel] in h_evs:
                h_sub = h_evs[hv["roles"][crel]]
                fwd_ok = False
                rev_pid = None
                for pid, pv, pst, prmap, pneg, pevs in prem_events:
                    if pneg != hneg or crel not in pv["roles"] or pv["roles"][crel] not in pevs:
                        continue
                    p_sub = pevs[pv["roles"][crel]]
                    if events_match(pv, pst, prmap, hv, h_st, c_res) and events_match(p_sub, pst, prmap, h_sub, h_st, c_res):
                        fwd_ok = True
                        break
                    if events_match(pv, pst, prmap, h_sub, h_st, c_res) and events_match(p_sub, pst, prmap, hv, h_st, c_res):
                        rev_pid = pid
                if not fwd_ok and rev_pid is not None:
                    diags.append((
                        "E14",
                        f"causal reversal relative to {rev_pid}: swaps effect ({hv['verb'].upper()}) "
                        f"and :{crel} ({h_sub['verb'].upper()})"
                    ))
    return diags


def check_conditionals(premise_claims, p_res, conc_claim, c_res):
    """E15: Check conditional logic (modus ponens / modus tollens valid; affirming consequent,
    denying antecedent, and detaching an unmet condition flagged).
    Returns (diags, valid_mt_premise_ids)."""
    diags = []
    valid_mt = set()
    h_st = conc_claim.st
    if h_st is None:
        return diags, valid_mt

    conditionals = []   # (pid, q_ev, q_st, q_rmap, q_neg, p_ev, p_neg)
    uncond_prems = []   # (pid, v, st, rmap, v_neg)
    for pc, rmap in zip(premise_claims, p_res):
        if pc.st is None:
            continue
        p_evs = {v["id"]: v for v in pc.st["events"]}
        for v in top_events(pc.st):
            cond_ev = claim_condition_event(v, p_evs)
            if cond_ev is not None:
                conditionals.append((
                    pc.id, v, pc.st, rmap, drs.is_negated(pc.st, v["id"]),
                    cond_ev, drs.is_negated(pc.st, cond_ev["id"]),
                ))
            else:
                uncond_prems.append((pc.id, v, pc.st, rmap, drs.is_negated(pc.st, v["id"])))

    if not conditionals:
        return diags, valid_mt

    for hv in top_events(h_st):
        if "condition" in hv["roles"]:
            continue
        h_neg = drs.is_negated(h_st, hv["id"])

        # Already directly established unconditionally with same polarity?
        if any(p_neg == h_neg and events_match(hv, h_st, c_res, pv, pst, prmap)
               for _, pv, pst, prmap, p_neg in uncond_prems):
            continue

        # Check valid Modus Ponens: (P => Q) + P |- Q (premise fact fv may carry extra :agent/:instrument)
        mp_ok = False
        for pid, q_ev, q_st, q_rmap, q_neg, p_ev, p_neg in conditionals:
            if h_neg == q_neg and events_match(hv, h_st, c_res, q_ev, q_st, q_rmap):
                for fid, fv, fst, frmap, f_neg in uncond_prems:
                    if f_neg == p_neg and events_match(p_ev, q_st, q_rmap, fv, fst, frmap, subset_v1_in_v2=True):
                        mp_ok = True
                        valid_mt.add(pid)
                        valid_mt.add(fid)
                        break
            if mp_ok:
                break
        if mp_ok:
            continue

        # Check valid Modus Tollens: (P => Q) + not Q |- not P
        mt_ok = False
        for pid, q_ev, q_st, q_rmap, q_neg, p_ev, p_neg in conditionals:
            if h_neg != p_neg and events_match(hv, h_st, c_res, p_ev, q_st, q_rmap):
                for fid, fv, fst, frmap, f_neg in uncond_prems:
                    if f_neg != q_neg and events_match(q_ev, q_st, q_rmap, fv, fst, frmap):
                        mt_ok = True
                        valid_mt.add(fid)
                        break
            if mt_ok:
                break
        if mt_ok:
            continue

        # Check fallacies against each conditional (P => Q)
        flagged = False
        for pid, q_ev, q_st, q_rmap, q_neg, p_ev, p_neg in conditionals:
            # 1. Affirming the consequent: (P => Q) + Q |- P
            if h_neg == p_neg and events_match(hv, h_st, c_res, p_ev, q_st, q_rmap):
                for fid, fv, fst, frmap, f_neg in uncond_prems:
                    if f_neg == q_neg and events_match(q_ev, q_st, q_rmap, fv, fst, frmap):
                        diags.append((
                            "E15",
                            f"affirming the consequent: conditional {pid} and {fid} "
                            f"({event_summary(fv, fst, frmap)}) do not entail {event_summary(hv, h_st, c_res)}"
                        ))
                        flagged = True
                        break
            if flagged:
                break
            # 2. Denying the antecedent: (P => Q) + not P |- not Q
            if h_neg != q_neg and events_match(hv, h_st, c_res, q_ev, q_st, q_rmap):
                for fid, fv, fst, frmap, f_neg in uncond_prems:
                    if f_neg != p_neg and events_match(p_ev, q_st, q_rmap, fv, fst, frmap):
                        diags.append((
                            "E15",
                            f"denying the antecedent: conditional {pid} and {fid} "
                            f"({event_summary(fv, fst, frmap)}) do not entail {event_summary(hv, h_st, c_res)}"
                        ))
                        flagged = True
                        break
            if flagged:
                break
            # 3. Detaching consequent without establishing condition: (P => Q) |- Q (without P)
            if h_neg == q_neg and events_match(hv, h_st, c_res, q_ev, q_st, q_rmap):
                diags.append((
                    "E15",
                    f"unmet condition: derives {event_summary(hv, h_st, c_res)} from conditional {pid} "
                    f"without establishing its condition ({event_summary(p_ev, q_st, q_rmap)})"
                ))
                flagged = True
                break
    return diags, valid_mt


def check_necessity_support(premise_claims, p_res, conc_claim, c_res):
    """W19: Detect when a recommended/inferred action P is grounded ONLY as a necessary condition
    ('failure :condition not P' or 'not good_outcome :condition not P').
    Returns (diags, nec_grounded_concepts, nec_premise_ids)."""
    diags = []
    nec_concepts = set()
    nec_pids = set()
    h_st = conc_claim.st
    if h_st is None:
        return diags, nec_concepts, nec_pids

    # Collect negated :condition events in cited premises ('... :condition not P')
    neg_conds = []  # (pid, cond_ev, pst, prmap)
    for pc, rmap in zip(premise_claims, p_res):
        if pc.st is None:
            continue
        p_evs = {v["id"]: v for v in pc.st["events"]}
        for v in top_events(pc.st):
            cev = claim_condition_event(v, p_evs)
            if cev is not None and drs.is_negated(pc.st, cev["id"]):
                neg_conds.append((pc.id, cev, pc.st, rmap))
    if not neg_conds:
        return diags, nec_concepts, nec_pids

    for hv in top_events(h_st):
        if drs.is_negated(h_st, hv["id"]):
            continue
        for pid, cev, pst, prmap in neg_conds:
            if events_match(hv, h_st, c_res, cev, pst, prmap):
                # Also check if P is already positively supported outside negated conditions
                has_pos = False
                for pc2, rmap2 in zip(premise_claims, p_res):
                    if pc2.st is None or pc2.id == pid:
                        continue
                    for pv2 in pc2.st["events"]:
                        if not drs.is_negated(pc2.st, pv2["id"]) and events_match(hv, h_st, c_res, pv2, pc2.st, rmap2):
                            has_pos = True
                            break
                if not has_pos:
                    # Collect concepts of the necessity-grounded event so E09/E10 don't misdiagnose it as a negated conflict
                    cs, _, _ = extract_concepts(h_st, c_res)
                    nec_concepts |= cs
                    nec_pids.add(pid)
                    diags.append((
                        "W19",
                        f"necessity-only support from {pid}: premises show 'not {event_summary(hv, h_st, c_res)}' "
                        f"causes failure, making it necessary — not yet proven sufficient"
                    ))
                break
    return diags, nec_concepts, nec_pids


def check_quantifiers(premise_claims, p_res, conc_claim, c_res):
    """E16: Catch illicit quantifier widening (~some/~gen/particular -> ~every, ~some -> ~gen,
    particular negation -> ~no)."""
    diags = []
    h_st = conc_claim.st
    if h_st is None:
        return diags

    # Collect per-concept and per-predicate quantifier strengths from premises
    pos_head_ranks = collections.defaultdict(list)    # head -> [(rank, label, pid)]
    neg_head_ranks = collections.defaultdict(list)    # head -> [(rank, label, pid)]
    pos_verb_role_ranks = collections.defaultdict(list)  # (verb, role) -> [(rank, label, pid)]

    for pc in premise_claims:
        if pc.st is None:
            continue
        p_ents = {e["id"]: e for e in pc.st["entities"]}
        for v in pc.st["events"]:
            vneg = drs.is_negated(pc.st, v["id"])
            for r, t in v["roles"].items():
                if t not in p_ents:
                    continue
                e = p_ents[t]
                qlbl, qrk = quant_level(e)
                h = norm_concept(e["head"])
                if not h:
                    continue
                if vneg:
                    neg_head_ranks[h].append((qrk, qlbl, pc.id))
                else:
                    pos_head_ranks[h].append((qrk, qlbl, pc.id))
                    pos_verb_role_ranks[(v["verb"], r)].append((qrk, qlbl, pc.id))

    h_ents = {e["id"]: e for e in h_st["entities"]}
    reported = set()
    for hv in top_events(h_st):
        hneg = drs.is_negated(h_st, hv["id"])
        for r, t in hv["roles"].items():
            if t not in h_ents:
                continue
            e = h_ents[t]
            qlbl, qrk = quant_level(e)
            h = norm_concept(e["head"])
            if not h:
                continue

            # Case 1: Positive universal (~every) concluded from weaker premises
            if not hneg and qlbl == "~every":
                seen = pos_head_ranks.get(h, [])
                if seen:
                    max_rk = max(x[0] for x in seen)
                    if max_rk < 3 and ("head_univ", h) not in reported:
                        lbls = sorted({x[1] for x in seen})
                        diags.append((
                            "E16",
                            f"quantifier leap: conclusion asserts universal '~every' on '{h}', "
                            f"but premises only support {', '.join(lbls)}"
                        ))
                        reported.add(("head_univ", h))
                        continue
                # Also check if the main verb/predicate only had ~some / ~gen in premises (e.g. "some pets bark" -> "every dog barks")
                vseen = pos_verb_role_ranks.get((hv["verb"], r), [])
                if vseen and hv["verb"] not in ("be", "become"):
                    max_vrk = max(x[0] for x in vseen)
                    if max_vrk < 3 and ("verb_univ", hv["verb"], r) not in reported:
                        lbls = sorted({x[1] for x in vseen})
                        diags.append((
                            "E16",
                            f"quantifier leap: conclusion asserts '{hv['verb'].upper()}' universally (~every on :{r} '{h}'), "
                            f"but premises only establish '{hv['verb'].upper()}' at {', '.join(lbls)} scope"
                        ))
                        reported.add(("verb_univ", hv["verb"], r))

            # Case 2: Positive generic (~gen) smuggled from strictly existential (~some) premise
            elif not hneg and qlbl == "~gen":
                seen = pos_head_ranks.get(h, [])
                if seen and max(x[0] for x in seen) == 1 and all(x[1] == "~some" for x in seen):
                    if ("head_gen", h) not in reported:
                        diags.append((
                            "E16",
                            f"quantifier leap: conclusion generalizes '{h}' to generic '~gen' "
                            f"from existential '~some' premise"
                        ))
                        reported.add(("head_gen", h))

            # Case 3: Universal negation (~no / none) smuggled from existential/particular negation
            elif qlbl == "~no":
                nseen = neg_head_ranks.get(h, [])
                if nseen and max(x[0] for x in nseen) < 2:
                    if ("head_no", h) not in reported:
                        lbls = sorted({x[1] for x in nseen})
                        diags.append((
                            "E16",
                            f"quantifier leap: conclusion asserts universal negation '~no' on '{h}', "
                            f"but premises only negate it at {', '.join(lbls)} scope"
                        ))
                        reported.add(("head_no", h))
    return diags


def _mermaid_escape(s, max_len=64):
    s = re.sub(r"\s+", " ", s.strip())
    if len(s) > max_len:
        s = s[:max_len - 1].rstrip() + "…"
    return s.replace('"', "'")


def to_mermaid(claims, diags=None, view="canonical", direction="TD", eng_claims=None, groups=None):
    """Export a compiled .thought document + linter diagnostics to a Mermaid flowchart.
    Optional groups: ordered list of (group_label, [cid, ...]) to wrap nodes in Mermaid subgraphs."""
    if diags is None:
        diags = lint_doc(claims, strict_epistemic=True)
    by_claim = collections.defaultdict(list)
    for d in diags:
        by_claim[d["claim"]].append(d)
    eng_by = {e["id"]: e["english"] for e in (eng_claims or [])}

    lines = [f"flowchart {direction}"]
    # Styling classes
    lines.extend([
        "    classDef seen fill:#e6f4ea,stroke:#1e8e3e,color:#134e24",
        "    classDef told fill:#e8f0fe,stroke:#1a73e8,color:#174ea6",
        "    classDef assume fill:#fef7e0,stroke:#f9ab00,stroke-dasharray: 5 5,color:#7c4a00",
        "    classDef goal fill:#f3e8fd,stroke:#9334e6,color:#4a148c",
        "    classDef inf fill:#e4f7fb,stroke:#007b83,color:#004d52",
        "    classDef plain fill:#f1f3f4,stroke:#5f6368,color:#202124",
        "    classDef err fill:#fce8e6,stroke:#d93025,stroke-width:3px,color:#8c1d18",
        "    classDef warn fill:#fef7e0,stroke:#e37400,stroke-width:2px,color:#7c4a00",
    ])

    by_id = {c.id: c for c in claims}
    node_decl = {}
    node_cls = {}
    for c in claims:
        tag_parts = []
        if c.epistemic:
            tag_parts.append(EPISTEMIC_SURFACE.get(c.epistemic, c.epistemic) if view == "surface" else c.epistemic)
        if c.cert:
            tag_parts.append(f"~{c.cert}")
        hdr = f"{c.id} [{' '.join(tag_parts)}]" if tag_parts else c.id
        if view == "english" and c.id in eng_by:
            body = eng_by[c.id]
        elif view == "surface" and c.syntax_err is None:
            body = dsf.render(c.code)
        elif c.syntax_err is None:
            body = re.sub(r"«@(s\d+)»", r"@\1", dl.show11(c.code))
        else:
            body = f"INVALID: {c.raw_text}"
        cdiags = by_claim.get(c.id, [])
        badge = ""
        if cdiags:
            codes = sorted({d["code"] for d in cdiags})
            badge = f"\\n[{', '.join(codes)}]"
        label = f"{_mermaid_escape(hdr, 32)}\\n{_mermaid_escape(body, 64)}{badge}"
        node_decl[c.id] = f'{c.id}["{label}"]'

        has_err = any(d["severity"] == "error" for d in cdiags)
        has_warn = any(d["severity"] == "warning" for d in cdiags)
        node_cls[c.id] = "err" if has_err else ("warn" if has_warn else (c.epistemic or "plain"))

    if groups:
        grouped = set()
        for gi, (glabel, cids) in enumerate(groups):
            present = [cid for cid in cids if cid in node_decl]
            if not present:
                continue
            lines.append(f'    subgraph g{gi}["{_mermaid_escape(glabel, 48)}"]')
            for cid in present:
                lines.append(f"        {node_decl[cid]}")
                grouped.add(cid)
            lines.append("    end")
        for c in claims:
            if c.id not in grouped:
                lines.append(f"    {node_decl[c.id]}")
        for c in claims:
            lines.append(f"    class {c.id} {node_cls[c.id]}")
    else:
        for c in claims:
            lines.append(f"    {node_decl[c.id]}")
            lines.append(f"    class {c.id} {node_cls[c.id]}")

    # Support edges
    edge_idx = 0
    err_edge_indices = []
    for c in claims:
        for p in c.parents:
            if p not in by_id:
                continue
            pc = by_id[p]
            weak = (pc.epistemic == "assume" or pc.cert == "lo" or c.cert == "lo")
            c_codes = {d["code"] for d in by_claim.get(c.id, [])}
            if "E07" in c_codes:
                lines.append(f"    {p} -.->|E07 cycle| {c.id}")
                err_edge_indices.append(edge_idx)
            elif weak:
                lines.append(f"    {p} -.->|~lo| {c.id}")
            else:
                lines.append(f"    {p} --> {c.id}")
            edge_idx += 1

    # Event-anaphora '@sK' edges (dashed reference edges when not already a parent link)
    for c in claims:
        for ref_cid in claim_refs_in(c.st):
            if ref_cid in by_id and ref_cid not in c.parents and ref_cid != c.id:
                lines.append(f"    {ref_cid} -.->|@{ref_cid}| {c.id}")
                edge_idx += 1

    # Contradiction edges (E08) and cross-piece condition edges (E15)
    seen_contra = set()
    seen_cond = set()
    for d in diags:
        if d["code"] == "E08":
            m = re.search(r"with (s\d+)", d["message"])
            if m:
                a, b = sorted((m.group(1), d["claim"]))
                if (a, b) not in seen_contra and a in by_id and b in by_id:
                    seen_contra.add((a, b))
                    lines.append(f"    {a} <-.->|E08 contradiction| {b}")
                    err_edge_indices.append(edge_idx)
                    edge_idx += 1
        elif d["code"] == "E15" and "cross-piece" in d["message"]:
            m = re.search(r"from (s\d+)", d["message"]) or re.search(r"violated: (s\d+)", d["message"])
            if m:
                src, dst = m.group(1), d["claim"]
                if (src, dst) not in seen_cond and src in by_id and dst in by_id and src != dst:
                    seen_cond.add((src, dst))
                    lines.append(f"    {src} -.->|E15 condition| {dst}")
                    err_edge_indices.append(edge_idx)
                    edge_idx += 1

    for idx in err_edge_indices:
        lines.append(f"    linkStyle {idx} stroke:#d93025,stroke-width:2px")
    return "\n".join(lines)


def bfs_dist(adj, src):
    dist = {src: 0}
    q = collections.deque([src])
    while q:
        u = q.popleft()
        for w in adj.get(u, ()):
            if w not in dist:
                dist[w] = dist[u] + 1
                q.append(w)
    return dist


def analyze_support(premise_claims, conclusion_claim, resolved_list=None, ignore_neg_ids=None,
                    extra_pos_concepts=None, claim_concepts=None):
    """Deterministic positive-graph proof-chain analysis for premises -> conclusion.

    Returns a dict of structural clarity metrics + pinpoint diagnostics:
      - ungrounded:         conclusion concepts absent from all positive premises
      - ungrounded_frac:    len(ungrounded) / max(len(h_concepts), 1)
      - neg_hit_concepts:   conclusion concepts appearing in a negated premise
      - neg_exclusive:      conclusion concepts appearing ONLY in a negated premise (never in a positive one!)
      - neg_bridge_pairs:   concept pairs shared between a negated premise and the conclusion / positive bridge
      - conn_frac:          fraction of grounded conclusion concept pairs connected in the positive premise graph
      - pos_bridge_loss:    how much connectivity/grounding drops when negated premises are excluded from positive graph
      - score:              continuous flaw score (higher = more likely unsupported)
      - diagnostics:        list of (code, message)
    """
    h_st = conclusion_claim.st
    if h_st is None:
        return dict(score=1.0, diagnostics=[("E01", "conclusion is not syntactically well-formed")])
    ignore_neg_ids = set(ignore_neg_ids or ())
    extra_pos_concepts = set(extra_pos_concepts or ())
    h_res = resolved_list[-1] if resolved_list else {}
    h_concepts, _, h_blocks = extract_concepts(h_st, h_res, claim_concepts=claim_concepts)

    pos_concepts = set(extra_pos_concepts)
    neg_concepts = set()
    pos_adj = collections.defaultdict(set)
    all_adj = collections.defaultdict(set)
    neg_premises = []      # (claim, concepts_set)
    pos_premises = []      # (claim, concepts_set)
    pos_pairs = set()

    for idx, pc in enumerate(premise_claims):
        if pc.st is None:
            continue
        pres = resolved_list[idx] if resolved_list else {}
        cs, _, blocks = extract_concepts(pc.st, pres, claim_concepts=claim_concepts)
        is_neg = claim_polarity(pc.st) and (pc.id not in ignore_neg_ids)
        # All-premise graph (ignoring negation, to measure how much negation specifically breaks the bridge)
        clist = sorted(cs)
        for i in range(len(clist)):
            for j in range(i + 1, len(clist)):
                all_adj[clist[i]].add(clist[j])
                all_adj[clist[j]].add(clist[i])
        if is_neg:
            neg_concepts |= cs
            neg_premises.append((pc, cs))
            # If a conditional rule has a negated consequent ('not Q :condition P') with a positive
            # antecedent P, keep P's concepts available in pos_concepts (P itself is not negated).
            for v, vneg, vc, _ in blocks:
                if not vneg and vc:
                    pos_concepts |= vc
        else:
            pos_concepts |= cs
            pos_premises.append((pc, cs))
            for i in range(len(clist)):
                for j in range(i + 1, len(clist)):
                    pos_adj[clist[i]].add(clist[j])
                    pos_adj[clist[j]].add(clist[i])
                    pos_pairs.add((clist[i], clist[j]))

    # 1. Grounding of conclusion concepts in positive premises
    ungrounded = sorted(h_concepts - pos_concepts)
    ungrounded_frac = len(ungrounded) / max(len(h_concepts), 1)
    neg_exclusive = sorted((h_concepts & neg_concepts) - pos_concepts)

    # 2. Positive-graph connectivity among conclusion concepts
    grounded_h = sorted(h_concepts & pos_concepts)
    all_grounded_h = sorted(h_concepts & (pos_concepts | neg_concepts))

    def pair_conn(nodes, adj):
        if len(nodes) < 2:
            return 1.0 if nodes else 0.0, 0.0
        tot = reach = 0
        inv_dist = 0.0
        for i, u in enumerate(nodes):
            d = bfs_dist(adj, u)
            for v in nodes[i + 1:]:
                tot += 1
                if v in d:
                    reach += 1
                    inv_dist += 1.0 / d[v]
        return reach / max(tot, 1), inv_dist / max(tot, 1)

    conn_pos, prox_pos = pair_conn(grounded_h, pos_adj)
    conn_all, prox_all = pair_conn(all_grounded_h, all_adj)

    # How many positive premises actually lie on paths / overlap with the conclusion's component?
    h_comp = set()
    for u in grounded_h:
        h_comp |= set(bfs_dist(pos_adj, u).keys())

    # 3. Negated-premise bridge relevance:
    # A negated essential premise connects directly to H or bridges two positive premises in H's component;
    # a negated distractor has low overlap with H and with H's active premise component.
    neg_max_h_overlap = 0.0
    neg_max_bridge = 0.0
    neg_direct_pairs = 0
    neg_offenders = []
    for pc, ncs in neg_premises:
        ov_h = len(ncs & h_concepts) / max(len(ncs), 1)
        ov_h_rec = len(ncs & h_concepts) / max(len(h_concepts), 1)
        # How many distinct positive premises in H's component share concepts with this negated premise?
        linked_pos = sum(1 for _, pcs in pos_premises if (pcs & ncs) and (pcs & h_comp))
        # Direct pair overlap: pairs of concepts in the negated premise that BOTH appear in H (or bridge H's comp)
        h_in_n = sorted(ncs & h_concepts)
        n_h_pairs = len(h_in_n) * (len(h_in_n) - 1) // 2
        # Pairs in the negated premise not covered by any positive premise, where both endpoints are in H's component
        comp_in_n = sorted(ncs & (h_comp | h_concepts))
        uncovered_bridge_pairs = 0
        for i in range(len(comp_in_n)):
            for j in range(i + 1, len(comp_in_n)):
                pair = (comp_in_n[i], comp_in_n[j])
                if pair not in pos_pairs:
                    uncovered_bridge_pairs += 1
        bridge_sig = 0.45 * ov_h + 0.35 * ov_h_rec + 0.10 * min(linked_pos, 4) / 4.0 + \
            0.10 * min(uncovered_bridge_pairs, 3) / 3.0
        if bridge_sig > neg_max_bridge:
            neg_max_bridge = bridge_sig
        if ov_h > neg_max_h_overlap:
            neg_max_h_overlap = ov_h
        neg_direct_pairs = max(neg_direct_pairs, n_h_pairs)
        if (ncs & h_concepts) or uncovered_bridge_pairs > 0:
            neg_offenders.append((pc.id, sorted(ncs & h_concepts), uncovered_bridge_pairs, round(bridge_sig, 3)))

    # Connectivity & grounding loss caused specifically by respecting negation
    grounding_loss = (len(all_grounded_h) - len(grounded_h)) / max(len(h_concepts), 1)
    conn_loss = max(0.0, conn_all - conn_pos)
    prox_loss = max(0.0, prox_all - prox_pos)

    # 4. Pairwise positive support density for H's concepts (catches missing middle bridge even when endpoints exist!)
    # If a premise is missing, either (a) an H concept is ungrounded, (b) H concepts become disconnected or farther
    # apart in G_pos, or (c) fewer premises belong to H's connected component (more orphan/distractor premises).
    orphan_pos_frac = sum(1 for _, pcs in pos_premises if not (pcs & h_comp)) / max(len(pos_premises), 1)
    # Also check how many positive premises connect to >=2 other positive premises in H's component (chain density)
    comp_premises = [pcs for _, pcs in pos_premises if pcs & h_comp]
    h_cov_count = sum(1 for u in h_concepts if u in pos_concepts)

    # Combined interpretable flaw score (higher = more structurally flawed)
    # Purely structural, zero fitted weights on labels:
    #   - ungrounded conclusion concepts (strongest signal for wrong-conclusion & missing-premise)
    #   - disconnected conclusion graph / low proximity in G_pos (missing-premise & wrong-conclusion)
    #   - negated premise sitting on H's concept bridge / causing grounding or connectivity loss (negated-premise)
    #   - fraction of orphan premises disconnected from H's proof component (missing-premise: extra distractor)
    score = (
        1.50 * ungrounded_frac
        + 0.70 * (1.0 - conn_pos)
        + 0.50 * (1.0 - prox_pos)
        + 0.80 * orphan_pos_frac
        + 1.20 * grounding_loss
        + 0.80 * conn_loss
        + 1.00 * neg_max_bridge
    )

    diags = []
    if ungrounded:
        diags.append(("E10", f"ungrounded conclusion concepts {ungrounded[:8]} "
                             f"({len(ungrounded)}/{len(h_concepts)}) not in any positive premise"))
    if neg_exclusive:
        diags.append(("E09", f"concepts {neg_exclusive[:6]} appear ONLY in a negated premise"))
    elif neg_offenders:
        top_off = max(neg_offenders, key=lambda x: x[3])
        if top_off[3] >= 0.30:
            diags.append(("E09", f"negated premise {top_off[0]} overlaps conclusion/bridge "
                                 f"concepts {top_off[1][:6]} (uncovered bridge pairs={top_off[2]})"))
    if len(grounded_h) >= 2 and conn_pos < 1.0:
        diags.append(("E11", f"grounded conclusion concepts are disconnected in positive "
                             f"premise graph (connected pairs={conn_pos:.0%})"))

    return dict(
        h_n=len(h_concepts), h_cov=h_cov_count, ungrounded=ungrounded, ungrounded_frac=ungrounded_frac,
        neg_exclusive=neg_exclusive, conn_pos=conn_pos, prox_pos=prox_pos, conn_all=conn_all, prox_all=prox_all,
        grounding_loss=grounding_loss, conn_loss=conn_loss, prox_loss=prox_loss,
        orphan_pos_frac=orphan_pos_frac, neg_max_bridge=neg_max_bridge, neg_max_h_overlap=neg_max_h_overlap,
        score=score, diagnostics=diags,
    )


def lint_doc(claims, strict_epistemic=True):
    """Run all deterministic clarity checks on a list of Claim objects.
    Returns list of dicts: {code, severity, claim, message}."""
    diags = []

    def add(code, sev, cid, msg):
        diags.append(dict(code=code, severity=sev, claim=cid, message=msg))

    by_id = {c.id: c for c in claims}

    # 1. Syntax (E01) and DRS scope/accessibility (E02)
    valid_codes = []
    valid_idx = []
    for i, c in enumerate(claims):
        if c.syntax_err is not None:
            add("E01", "error", c.id, f"syntax error: {c.syntax_err}")
            continue
        valid_codes.append(c.code)
        valid_idx.append(i)
        if not c.st["events"]:
            add("E01", "error", c.id, "non-propositional claim: AST has no verb/event (writer may have misparsed a verb as a noun)")
        for v in c.st["events"]:
            bad_nm = [m for m in v.get("mods", []) if m in NOUN_ONLY_MARKS]
            if bad_nm:
                add("E01", "error", c.id, f"mark-class error: noun mark {bad_nm} attached to verb {v['verb'].upper()} "
                                          f"(writer likely misparsed a noun as a verb)")
        for e in c.st["entities"]:
            bad_vm = [m for m in e.get("mods", []) if m in VERB_ONLY_MARKS]
            if bad_vm:
                add("E01", "error", c.id, f"mark-class error: verb mark {bad_vm} attached to noun '{e['head']}'")
        for derr in drs.check(c.st):
            add("E02", "error", c.id, f"DRS scope violation: {derr}")
        tops = top_events(c.st)
        if len(tops) >= 2:
            vnames = [v["verb"].upper() for v in tops]
            add("W17", "warning", c.id, f"compound claim packs {len(tops)} unlinked events ({', '.join(vnames)}) — "
                                        f"split into atomic claims or link with :cause / :condition / :purpose")
        if c.epistemic != "goal":
            excl = sorted({m for v in c.st["events"] for m in v.get("mods", []) if m in EXCLUSIVITY_MODS} |
                          {m for e in c.st["entities"] for m in e.get("mods", []) if m in EXCLUSIVITY_MODS})
            if excl:
                add("W18", "warning", c.id, f"exclusivity claim ({', '.join(excl)}): requires ruling out alternative "
                                            f"mechanisms explicitly")

    # 2. Cross-sentence discourse register (E03) + unresolved bare pronouns (W03)
    per_valid, disc_errs, _ = dd.resolve_story(valid_codes)
    resolved_by_claim = {}
    for vi, orig_i in enumerate(valid_idx):
        resolved_by_claim[orig_i] = per_valid[vi]
    for vi, emsg in disc_errs:
        cid = claims[valid_idx[vi]].id
        add("E03", "error", cid, f"discourse reference error: {emsg}")

    for i, c in enumerate(claims):
        if c.st is None:
            continue
        for ref_cid in claim_refs_in(c.st):
            if ref_cid not in by_id:
                add("E03", "error", c.id, f"event reference '@{ref_cid}' points to unknown claim")
            elif ref_cid == c.id:
                add("E07", "error", c.id, f"self-referential event reference '@{ref_cid}'")
        q_bound = {x for x, _ in drs.quote_links(c.st)}
        for e in c.st["entities"]:
            if e["id"] in q_bound:
                continue
            h = e["head"].lstrip("@")
            if h in BARE_PRONS and not e["head"].startswith("@"):
                add("W03", "warning", c.id, f"unresolved pronoun '{h}' (replace with '@ <noun>' or '#k')")

    # 3. Epistemic tag check (E04), circularity (E07), weakest-link certainty (E05), is-ought (E06)
    def ancestors(cid):
        seen, stack, cycle = set(), list(by_id[cid].parents), False
        while stack:
            p = stack.pop()
            if p == cid:
                cycle = True
                continue
            if p not in by_id:
                continue
            if p not in seen:
                seen.add(p)
                stack.extend(by_id[p].parents)
        return seen, cycle

    for c in claims:
        for p in c.parents:
            if p not in by_id:
                add("E04", "error", c.id, f"support link references unknown claim '{p}'")
        if strict_epistemic and c.epistemic is None:
            add("E04", "warning", c.id, "missing epistemic tag (seen | told | assume | goal | inf)")
        if c.epistemic == "inf" and strict_epistemic and not c.parents:
            add("E04", "error", c.id, "inferred claim [inf] cites no supporting premises (add '<- s1, ...')")
        if c.parents:
            anc, cyc = ancestors(c.id)
            if cyc:
                add("E07", "error", c.id, f"circular justification: {c.id} depends on itself")
            # E05 weakest-link certainty propagation
            weak_assumes = sorted(p for p in anc if by_id[p].epistemic == "assume")
            weak_lo = sorted(p for p in anc if by_id[p].cert == "lo")
            if c.cert != "lo" and c.epistemic != "assume":
                if weak_assumes:
                    add("E05", "warning", c.id, f"certainty leak: depends on assumption(s) {', '.join(weak_assumes)} "
                                                f"but not marked ~lo / provisional")
                elif weak_lo:
                    add("E05", "warning", c.id, f"certainty leak: depends on low-certainty premise(s) "
                                                f"{', '.join(weak_lo)} but stated without ~lo")
            # E06 is-ought (Hume's guillotine)
            if c.st is not None and has_normative(c.st):
                has_norm_anc = any(by_id[p].epistemic == "goal" or (by_id[p].st is not None and has_normative(by_id[p].st))
                                   for p in anc)
                if not has_norm_anc:
                    add("E06", "error", c.id, "is-ought gap: normative claim (~oblig/~advise) derived only from "
                                              "descriptive premises (add a [goal] or normative premise)")

    # 4. Direct contradiction check (E08) across all valid claims (role-, discourse-, modal-, and condition-aware)
    #    Skip questions ('?') and conditional claims (':condition' does not assert consequent unconditionally);
    #    [goal] only contradicts another [goal], not a descriptive observation.
    uncond_atoms = []   # (cid, epistemic, v, st, rmap, is_neg)
    cond_atoms = []     # (cid, epistemic, q_ev, p_ev, st, rmap, q_neg, p_neg)
    for i, c in enumerate(claims):
        if c.st is None or c.st.get("mood") == "?":
            continue
        rmap = resolved_by_claim.get(i, {})
        evs_by_id = {v["id"]: v for v in c.st["events"]}
        for v in top_events(c.st):
            neg = drs.is_negated(c.st, v["id"])
            p_ev = claim_condition_event(v, evs_by_id)
            if p_ev is not None:
                p_neg = drs.is_negated(c.st, p_ev["id"])
                for pcid, pep, pq, pp, pst, prmap, pq_neg, pp_neg in cond_atoms:
                    if pcid == c.id or (pep == "goal") != (c.epistemic == "goal"):
                        continue
                    if pp_neg == p_neg and pq_neg != neg and \
                       events_match(pp, pst, prmap, p_ev, c.st, rmap) and \
                       events_match(pq, pst, prmap, v, c.st, rmap, check_modal=True):
                        add("E08", "error", c.id,
                            f"conditional contradiction with {pcid} on {event_summary(v, c.st, rmap)} "
                            f"under same condition ({event_summary(p_ev, c.st, rmap)})")
                cond_atoms.append((c.id, c.epistemic, v, p_ev, c.st, rmap, neg, p_neg))
                continue
            rd = event_role_descs(v, c.st, rmap)
            if not rd and v["verb"] in LIGHT_VERBS:
                continue
            for pcid, pep, pv, pst, prmap, pneg in uncond_atoms:
                if pcid == c.id or pneg == neg:
                    continue
                if (pep == "goal") != (c.epistemic == "goal"):
                    continue
                if events_match(pv, pst, prmap, v, c.st, rmap, check_modal=True):
                    lbl = "conflicting goal" if c.epistemic == "goal" else "direct contradiction"
                    add("E08", "error", c.id, f"{lbl} with {pcid} on {event_summary(v, c.st, rmap)}")
            uncond_atoms.append((c.id, c.epistemic, v, c.st, rmap, neg))

    # Precompute per-claim concept sets so '@sK' event-anaphora resolves to claim sK's concepts
    claim_concepts = {}
    for i, c in enumerate(claims):
        if c.st is not None:
            claim_concepts[c.id] = extract_concepts(c.st, resolved_by_claim.get(i, {}))[0]

    # 5. Proof-graph support (E09/E10/E11) + deeper AST checks (E14 role-swap, E15 conditional, E16 quantifier, W19 necessity)
    for i, c in enumerate(claims):
        if c.st is None:
            continue
        is_conc = (c.epistemic == "inf") or bool(c.parents) or ("~so/M" in c.code)
        if not is_conc:
            continue
        if c.parents:
            p_indices = [j for j, x in enumerate(claims) if x.id in set(c.parents)]
        else:
            p_indices = list(range(i))
        if not p_indices:
            continue
        p_claims = [claims[j] for j in p_indices]
        p_res_only = [resolved_by_claim.get(j, {}) for j in p_indices]
        c_res = resolved_by_claim.get(i, {})
        p_res = p_res_only + [c_res]

        # E15 conditionals & W19 necessity-only first so valid MT/MP/necessity steps aren't misflagged as E09
        cond_diags, valid_mt_ids = check_conditionals(p_claims, p_res_only, c, c_res)
        nec_diags, nec_concepts, nec_pids = check_necessity_support(p_claims, p_res_only, c, c_res)
        sup = analyze_support(
            p_claims, c, p_res,
            ignore_neg_ids=valid_mt_ids | nec_pids,
            extra_pos_concepts=nec_concepts,
            claim_concepts=claim_concepts,
        )
        for dcode, dmsg in sup["diagnostics"]:
            add(dcode, "error" if dcode in ("E09", "E10") else "warning", c.id, dmsg)
        for dcode, dmsg in check_role_swaps(p_claims, p_res_only, c, c_res):
            add(dcode, "error", c.id, dmsg)
        for dcode, dmsg in cond_diags:
            add(dcode, "error", c.id, dmsg)
        for dcode, dmsg in check_quantifiers(p_claims, p_res_only, c, c_res):
            add(dcode, "error", c.id, dmsg)
        for dcode, dmsg in nec_diags:
            add(dcode, "warning", c.id, dmsg)

    # 6. Polysemous core term warning (W12) when a polysemous noun/verb bridges premises and conclusion
    if POLY_NOUNS or POLY_VERBS:
        for c in claims:
            if c.st is None or not c.parents:
                continue
            c_nouns = {e["head"].lstrip("@") for e in c.st["entities"]}
            c_verbs = {v["verb"] for v in c.st["events"]}
            p_nouns = {e["head"].lstrip("@") for pid in c.parents if pid in by_id and by_id[pid].st
                       for e in by_id[pid].st["entities"]}
            p_verbs = {v["verb"] for pid in c.parents if pid in by_id and by_id[pid].st
                       for v in by_id[pid].st["events"]}
            shared_pn = sorted((c_nouns & p_nouns) & POLY_NOUNS)
            shared_pv = sorted(((c_verbs & p_verbs) & POLY_VERBS) - LIGHT_VERBS)
            if shared_pn:
                add("W12", "warning", c.id, f"polysemous noun(s) {shared_pn} bridge premises and conclusion "
                                            f"(verify same sense; see designed_nounmap.py)")
            if shared_pv:
                add("W12", "warning", c.id, f"polysemous verb(s) {shared_pv} bridge premises and conclusion "
                                            f"(verify same sense; see designed_verbmap.py)")

    return diags


EPISTEMIC_RANK = {"seen": 3, "inf": 2, "told": 1, "assume": 0, None: -1}
DEDUP_STRIP_TOKS = {"~so/M", "~lo/M", "~hi/M", "~max/M", "~seen/M", "~told/M", "~assume/M", "~inf/M", "@"}
CODE_CLAIM_REF_RE = re.compile(r"^«@(s\d+)»/N$")


def _rewrite_code_refs(code, id_remap):
    out = []
    for tok in (code or []):
        m = CODE_CLAIM_REF_RE.match(tok)
        if m and m.group(1) in id_remap:
            out.append(f"«@{id_remap[m.group(1)]}»/N")
        else:
            out.append(tok)
    return out


def _dedup_key(code, epistemic):
    core = tuple(t for t in (code or []) if t not in DEDUP_STRIP_TOKS)
    return (epistemic == "goal", core)


def merge_docs(docs, labels=None, dedup=True, strict_epistemic=True):
    """Merge 2+ partial .thought documents ('Pieces before wholes') into one unified proof graph.

    Mechanically surfaces:
      - cross-piece contradictions (E08)
      - cross-piece unmet or violated conditions (E15)
      - shared [assume] dependencies & cross-piece certainty leaks (E05)
      - cross-piece circular justifications (E07) when assumptions are discharged reciprocally
      - discharged assumptions (when piece B grounds piece A's [assume] with [seen]/[inf]/[told])

    Returns a dict:
      claims, diags, origins, discharged, shared_assumes, cross_diags, groups, labels.
    """
    labels = list(labels or [f"doc{i + 1}" for i in range(len(docs))])
    merged = []          # list[Claim]
    by_id = {}           # new_cid -> Claim
    origins = {}         # new_cid -> list[(doc_label, old_cid, orig_epistemic)]
    key_index = {}       # dedup_key -> list[new_cid]
    discharged = []      # list[dict(claim, assumed_by, grounded_by, old_ep, new_ep)]
    doc_remaps = []
    next_num = 1

    # Resolve all parent references for this doc immediately so subsequent docs see accurate cand.parents
    for di, (lbl, doc_claims) in enumerate(zip(labels, docs)):
        remap = {}
        doc_remaps.append(remap)
        doc_pending = []
        for c in doc_claims:
            rewritten = _rewrite_code_refs(c.code, remap)
            dkey = _dedup_key(rewritten, c.epistemic)
            matched_id = None
            if dedup and c.syntax_err is None and dkey in key_index:
                for cand_id in key_index[dkey]:
                    cand = by_id[cand_id]
                    # Keep two distinct [inf] proofs separate if they cite different parent sets;
                    # otherwise unify identical claims (and let stronger ground discharge [assume])
                    if c.epistemic == "inf" and cand.epistemic == "inf":
                        new_ps = [remap.get(p, p) for p in c.parents]
                        if set(new_ps) != set(cand.parents):
                            continue
                    matched_id = cand_id
                    break

            if matched_id is not None:
                remap[c.id] = matched_id
                cand = by_id[matched_id]
                old_rank = EPISTEMIC_RANK.get(cand.epistemic, -1)
                new_rank = EPISTEMIC_RANK.get(c.epistemic, -1)
                origins[matched_id].append((lbl, c.id, c.epistemic))
                if new_rank > old_rank:
                    old_ep = cand.epistemic
                    if old_ep == "assume":
                        discharged.append(dict(
                            claim=matched_id,
                            assumed_by=[f"{o[0]}:{o[1]}" for o in origins[matched_id][:-1] if o[2] == "assume"],
                            grounded_by=f"{lbl}:{c.id}",
                            old_ep=old_ep,
                            new_ep=c.epistemic,
                        ))
                    cand.epistemic = c.epistemic
                    cand.cert = c.cert
                    if c.parents:
                        doc_pending.append((cand, list(c.parents), True))
                elif old_rank > new_rank:
                    if c.epistemic == "assume":
                        discharged.append(dict(
                            claim=matched_id,
                            assumed_by=[f"{lbl}:{c.id}"],
                            grounded_by=f"{origins[matched_id][0][0]}:{origins[matched_id][0][1]}",
                            old_ep=c.epistemic,
                            new_ep=cand.epistemic,
                        ))
                else:
                    # Same epistemic tier: conservatively keep ~lo if either piece marked it ~lo
                    if c.cert == "lo" and cand.cert != "lo":
                        cand.cert = "lo"
            else:
                new_id = f"s{next_num}"
                next_num += 1
                remap[c.id] = new_id
                nc = Claim(new_id, rewritten, epistemic=c.epistemic, parents=[], cert=c.cert, raw_text=c.raw_text)
                merged.append(nc)
                by_id[new_id] = nc
                origins[new_id] = [(lbl, c.id, c.epistemic)]
                if dedup and nc.syntax_err is None:
                    key_index.setdefault(dkey, []).append(new_id)
                if c.parents:
                    doc_pending.append((nc, list(c.parents), False))

        # Second pass within doc: resolve forward '@sK' tokens and parents using complete remap
        for c in doc_claims:
            mid = remap[c.id]
            mc = by_id[mid]
            fixed = _rewrite_code_refs(mc.code, remap)
            if fixed != mc.code:
                mc.code = fixed
                if mc.syntax_err is None:
                    try:
                        mc.st = dl.parse11(mc.code)
                    except dl.ParseError as e:
                        mc.syntax_err = str(e)
        for claim_obj, raw_ps, replace in doc_pending:
            mapped = [remap.get(p, p) for p in raw_ps]
            if replace:
                claim_obj.parents = list(dict.fromkeys(mapped))
            else:
                claim_obj.parents = list(dict.fromkeys(claim_obj.parents + mapped))

    # Auto-link cross-piece bare entity re-introductions with '@' when two pieces independently
    # introduce the same noun+mods and cause an E03 ambiguity on later '@' references.
    valid_codes = [c.code for c in merged if c.syntax_err is None]
    valid_idx = [i for i, c in enumerate(merged) if c.syntax_err is None]
    _, disc_errs0, reg0 = dd.resolve_story(valid_codes)
    if disc_errs0:
        ambig_heads = set()
        for _, emsg in disc_errs0:
            m_amb = re.match(r"@([^\s:]+).*ambiguous", emsg)
            if m_amb:
                ambig_heads.add(m_amb.group(1))
        if ambig_heads:
            # Find referent heads introduced in earlier docs that are re-introduced bare in later docs
            seen_refs = {}  # (head, frozenset(mods - {'~the'})) -> first_doc_set
            for vi, orig_i in enumerate(valid_idx):
                c = merged[orig_i]
                cdocs = {o[0] for o in origins[c.id]}
                changed = False
                new_code = list(c.code)
                # Walk noun tokens in c.code; if bare (not preceded by '@') and matches an earlier doc's referent
                # for an ambiguous head, insert '@' if grammatical and error-reducing.
                pos = 0
                while pos < len(new_code):
                    tok = new_code[pos]
                    if tok.endswith("/N") and not tok.startswith("«@"):
                        head = tok[:-2]
                        is_at = (pos > 0 and new_code[pos - 1] == "@")
                        # Collect following modifiers for this NP
                        mods = []
                        j = pos + 1
                        while j < len(new_code) and new_code[j].endswith("/M"):
                            mods.append(new_code[j][:-2])
                            j += 1
                        sig = (head, frozenset(m for m in mods if m != "~the"))
                        if not is_at and head in ambig_heads:
                            if sig in seen_refs and not (cdocs <= seen_refs[sig]):
                                trial = new_code[:pos] + ["@"] + new_code[pos:]
                                if dl.check11(trial) is None:
                                    trial_codes = list(valid_codes)
                                    trial_codes[vi] = trial
                                    _, trial_errs, _ = dd.resolve_story(trial_codes)
                                    if len(trial_errs) < len(disc_errs0):
                                        new_code = trial
                                        valid_codes = trial_codes
                                        disc_errs0 = trial_errs
                                        changed = True
                                        pos += 1
                            else:
                                seen_refs.setdefault(sig, set()).update(cdocs)
                    pos += 1
                if changed:
                    c.code = new_code
                    c.st = dl.parse11(c.code)

    # Run full deterministic linter on the merged graph
    diags = lint_doc(merged, strict_epistemic=strict_epistemic)

    def orig_docs(cid):
        return {o[0] for o in origins.get(cid, ())}

    def orig_str(cid):
        return ", ".join(f"{o[0]}:{o[1]}" for o in origins.get(cid, ()))

    # Cross-piece unmet / violated condition check (E15 across documents):
    # If piece A states a conditional rule 'Q :condition P' and piece B asserts 'Q' unconditionally
    # without citing piece A, check whether P is established or contradicted anywhere in the merged graph.
    valid_codes = [c.code for c in merged if c.syntax_err is None]
    valid_idx = [i for i, c in enumerate(merged) if c.syntax_err is None]
    per_valid, _, _ = dd.resolve_story(valid_codes)
    resolved_by_claim = {orig_i: per_valid[vi] for vi, orig_i in enumerate(valid_idx)}

    uncond_evs = []   # (Claim, v, rmap, is_neg)
    cond_rules = []   # (Claim, q_ev, p_ev, rmap, q_neg, p_neg)
    for i, c in enumerate(merged):
        if c.st is None or c.st.get("mood") == "?":
            continue
        rmap = resolved_by_claim.get(i, {})
        evs_by_id = {v["id"]: v for v in c.st["events"]}
        for v in top_events(c.st):
            vneg = drs.is_negated(c.st, v["id"])
            pev = claim_condition_event(v, evs_by_id)
            if pev is not None:
                cond_rules.append((c, v, pev, rmap, vneg, drs.is_negated(c.st, pev["id"])))
            else:
                uncond_evs.append((c, v, rmap, vneg))

    seen_xcond = set()
    for rc, qev, pev, rmap, qneg, pneg in cond_rules:
        r_docs = orig_docs(rc.id)
        for uc, uv, urmap, uneg in uncond_evs:
            if uc.id == rc.id or rc.id in uc.parents:
                continue
            if (rc.epistemic == "goal") != (uc.epistemic == "goal"):
                continue
            # Only flag cross-piece interactions (where uc's origin does not already include rc's piece)
            if orig_docs(uc.id) <= r_docs:
                continue
            if uneg != qneg:
                continue
            if not events_match(qev, rc.st, rmap, uv, uc.st, urmap, check_modal=True):
                continue
            if (rc.id, uc.id) in seen_xcond:
                continue
            seen_xcond.add((rc.id, uc.id))
            # Check if condition P is satisfied or contradicted anywhere in the merged graph
            p_sat = False
            p_contra = None
            for fc, fv, frmap, fneg in uncond_evs:
                if fc.id == uc.id or fc.epistemic == "goal":
                    continue
                if events_match(pev, rc.st, rmap, fv, fc.st, frmap, subset_v1_in_v2=True):
                    if fneg == pneg:
                        p_sat = True
                    else:
                        p_contra = fc.id
            if p_contra is not None:
                diags.append(dict(
                    code="E15", severity="error", claim=uc.id,
                    message=(f"cross-piece condition violated: {rc.id} ({orig_str(rc.id)}) requires "
                             f"({event_summary(pev, rc.st, rmap)}) for ({event_summary(qev, rc.st, rmap)}), "
                             f"but {p_contra} ({orig_str(p_contra)}) contradicts it"),
                ))
            elif not p_sat:
                diags.append(dict(
                    code="E15", severity="error", claim=uc.id,
                    message=(f"cross-piece unmet condition: {uc.id} ({orig_str(uc.id)}) asserts "
                             f"({event_summary(uv, uc.st, urmap)}) without establishing condition "
                             f"({event_summary(pev, rc.st, rmap)}) from {rc.id} ({orig_str(rc.id)})"),
                ))

    # Shared [assume] dependency analysis across merged documents
    def all_ancestors(cid):
        seen, stack = set(), list(by_id[cid].parents)
        while stack:
            p = stack.pop()
            if p not in by_id or p in seen:
                continue
            seen.add(p)
            stack.extend(by_id[p].parents)
        return seen

    assume_users = collections.defaultdict(lambda: collections.defaultdict(list))  # aid -> doc_label -> [cid]
    for c in merged:
        anc = all_ancestors(c.id)
        if c.epistemic == "assume":
            for o_lbl, _, _ in origins[c.id]:
                if c.id not in assume_users[c.id][o_lbl]:
                    assume_users[c.id][o_lbl].append(c.id)
        for a in anc:
            if by_id[a].epistemic == "assume":
                for o_lbl, _, _ in origins[c.id]:
                    if c.id not in assume_users[a][o_lbl]:
                        assume_users[a][o_lbl].append(c.id)

    shared_assumes = []
    for c in merged:
        if c.epistemic != "assume":
            continue
        by_doc = assume_users[c.id]
        if len(by_doc) >= 2:
            shared_assumes.append(dict(
                claim=c.id,
                origins=orig_str(c.id),
                text=c.canonical(),
                by_doc={d: sorted(cids, key=lambda x: int(x[1:])) for d, cids in by_doc.items()},
            ))

    # Identify cross-piece diagnostics (contradictions, certainty leaks, cycles, unmet conditions spanning docs)
    cross_diags = []
    for d in diags:
        cid = d["claim"]
        cdocs = orig_docs(cid)
        msg = d["message"]
        is_cross = False
        if d["code"] == "E15" and "cross-piece" in msg:
            is_cross = True
        elif d["code"] == "E08":
            m = re.search(r"with (s\d+)", msg)
            if m and cdocs != orig_docs(m.group(1)):
                is_cross = True
        elif d["code"] == "E05":
            ref_ids = re.findall(r"\bs\d+\b", msg)
            if any(r in origins and not (orig_docs(r) & cdocs) for r in ref_ids):
                is_cross = True
        elif d["code"] == "E07":
            anc = all_ancestors(cid) | {cid}
            span_docs = {od for x in anc for od in orig_docs(x)}
            if len(span_docs) >= 2:
                is_cross = True
        if is_cross:
            cross_diags.append(d)

    # Build Mermaid subgraphs: shared nodes + per-document nodes
    shared_ids = [c.id for c in merged if len(orig_docs(c.id)) >= 2]
    groups = []
    if shared_ids:
        groups.append(("shared", shared_ids))
    for lbl in labels:
        doc_only = [c.id for c in merged if orig_docs(c.id) == {lbl}]
        if doc_only:
            groups.append((lbl, doc_only))

    return dict(
        claims=merged,
        diags=diags,
        origins=origins,
        discharged=discharged,
        shared_assumes=shared_assumes,
        cross_diags=cross_diags,
        groups=groups,
        labels=labels,
    )


def format_merge_report(res, show_canonical=True, show_surface=False, show_gloss=False):
    """Format a human-readable report for merge_docs()."""
    lines = []
    claims = res["claims"]
    origins = res["origins"]
    tot_in = sum(len(v) for v in origins.values())
    n_shared = sum(1 for v in origins.values() if len({o[0] for o in v}) >= 2)
    lines.append(f"=== Merged graph ({' + '.join(res['labels'])}) ===")
    lines.append(f"claims: {tot_in} input -> {len(claims)} merged ({n_shared} unified across pieces, "
                 f"{len(res['discharged'])} assumptions discharged)")

    if show_canonical:
        lines.append("\n--- Merged canonical view ---")
        for c in claims:
            orig = ", ".join(f"{o[0]}:{o[1]}" for o in origins[c.id])
            lines.append(f"  {c.canonical()}    # {orig}")
    if show_surface:
        lines.append("\n--- Merged surface view (V3 native) ---")
        for c in claims:
            orig = ", ".join(f"{o[0]}:{o[1]}" for o in origins[c.id])
            lines.append(f"  {c.surface()}    # {orig}")
    if show_gloss:
        lines.append("\n--- Merged bilingual gloss ---")
        for c in claims:
            for ln in c.gloss().splitlines():
                lines.append(f"  {ln}")

    if res["discharged"]:
        lines.append("\n--- Discharged assumptions (cross-piece grounding) ---")
        for x in res["discharged"]:
            lines.append(f"  {x['claim']}: {', '.join(x['assumed_by'])} [{x['old_ep']}] "
                         f"discharged by {x['grounded_by']} [{x['new_ep']}]")

    if res["shared_assumes"]:
        lines.append(f"\n--- Shared [assume] dependencies ({len(res['shared_assumes'])}) ---")
        for sa in res["shared_assumes"]:
            deps = "; ".join(f"{d}: {', '.join(cids)}" for d, cids in sa["by_doc"].items())
            lines.append(f"  {sa['claim']} ({sa['origins']}): {sa['text']}")
            lines.append(f"    used by -> {deps}")

    if res["cross_diags"]:
        lines.append(f"\n--- Cross-piece issues ({len(res['cross_diags'])}) ---")
        for d in res["cross_diags"]:
            lines.append(f"  [{d['code']} {d['severity']}] {d['claim']}: {d['message']}")

    lines.append("\n--- All linter diagnostics ---")
    if not res["diags"]:
        lines.append("  (none)")
    else:
        for d in res["diags"]:
            lines.append(f"  [{d['code']} {d['severity']}] {d['claim']}: {d['message']}")
    n_err = sum(d["severity"] == "error" for d in res["diags"])
    n_warn = sum(d["severity"] == "warning" for d in res["diags"])
    lines.append(f"total: {n_err} errors, {n_warn} warnings "
                 f"({len(res['cross_diags'])} cross-piece, {len(res['shared_assumes'])} shared [assume])")
    return "\n".join(lines)


def _pl_noun(w):
    if w.endswith(("s", "x", "z", "ch", "sh")):
        return w + "es"
    if len(w) > 2 and w.endswith("y") and w[-2] not in "aeiou":
        return w[:-1] + "ies"
    return w + "s"


def _verb_3sg(v):
    if v == "be":
        return "is"
    if v == "have":
        return "has"
    if v in ("do", "go"):
        return v + "es"
    if v.endswith(("s", "x", "z", "ch", "sh")):
        return v + "es"
    if len(v) > 2 and v.endswith("y") and v[-2] not in "aeiou":
        return v[:-1] + "ies"
    return v + "s"


def _render_np_en(eid, ents, bare=False):
    e = ents[eid]
    raw_h = e["head"].lstrip("@")
    is_proper = dl.is_name(raw_h + "/N")
    h = raw_h.strip("«»").replace("_", " ")
    mods = [m for m in e.get("mods", []) if not m.startswith("~")]
    marks = {m for m in e.get("mods", []) if m.startswith("~")}
    plural = ("~pl" in marks) or ("~some" in marks)
    if "~every" in marks:
        det = "every"
    elif "~some" in marks:
        det = "some"
    elif "~no" in marks:
        det = "no"
    elif "~the" in marks:
        det = "the"
    elif bare or is_proper or h in ("we", "i", "you", "they", "he", "she", "it") or plural:
        det = ""
    else:
        first_w = mods[0] if mods else h
        det = "an" if first_w[:1].lower() in "aeiou" else "a"
    noun = _pl_noun(h) if (plural and not is_proper and not h.endswith("s")) else h
    parts = ([det] if det else []) + mods + [noun]
    phrase = " ".join(parts)
    if e.get("of") in ents:
        phrase = f"{phrase} of {_render_np_en(e['of'], ents)}"
    return phrase


def _render_event_en(v, st, negate_override=None):
    ents = {e["id"]: e for e in st["entities"]}
    evs = {ev["id"]: ev for ev in st["events"]}
    roles = v["roles"]
    neg = drs.is_negated(st, v["id"]) if negate_override is None else negate_override
    marks = {m for m in v.get("mods", []) if m.startswith("~")}
    vmods = [m for m in v.get("mods", []) if not m.startswith("~") and m not in ("not", "never")]

    # Pick subject and remaining arguments deterministically without paraphrasing
    subj_r = next((r for r in ("agent", "experiencer", "theme", "patient") if r in roles and roles[r] in ents), None)
    subj = _render_np_en(roles[subj_r], ents) if subj_r else "it"
    subj_pl = bool(subj_r and ({"~pl", "~some"} & set(ents[roles[subj_r]].get("mods", []))))

    verb = v["verb"]
    if "~oblig" in marks:
        vstr = f"must {'not ' if neg else ''}{verb}"
    elif "~advise" in marks:
        vstr = f"should {'not ' if neg else ''}{verb}"
    elif "~able" in marks:
        vstr = f"{'cannot' if neg else 'can'} {verb}"
    elif verb == "be":
        cop = "are" if subj_pl else "is"
        vstr = f"{cop} not" if neg else cop
    elif neg:
        aux = "do" if subj_pl else "does"
        vstr = f"{aux} not {verb}"
    else:
        vstr = verb if subj_pl else _verb_3sg(verb)

    pieces = [subj, vstr]
    if vmods:
        pieces.extend(vmods)
    # Direct object / predicate attribute
    for r in ("theme", "patient", "attribute", "stimulus", "topic"):
        if r != subj_r and r in roles and roles[r] in ents:
            is_pred_adj = (r == "attribute" and verb in ("be", "stay", "become", "feel", "seem"))
            pieces.append(_render_np_en(roles[r], ents, bare=is_pred_adj))
    # Prepositional roles
    preps = dict(recipient="to", goal="to", source="from", location="at", instrument="with", companion="with")
    for r, prep in preps.items():
        if r != subj_r and r in roles and roles[r] in ents:
            pieces.append(f"{prep} {_render_np_en(roles[r], ents)}")
    return " ".join(pieces)


def compile_ast_to_english(claims, title=""):
    """Deterministic, zero-paraphrase .thought AST -> structured English compiler.

    Preserves exact verbs/nouns and automatically groups positive + negative/blocking ':condition' rules
    on the same consequent event into explicit priority specifications ('provided no blocking condition holds'
    / 'even if positive conditions hold'), plus explicit asymmetry and existential-scope annotations."""
    cond_groups = collections.OrderedDict()  # ckey -> dict(pos=[(pos_q, p_txt)], neg=[(neg_q, p_txt)])
    uncond_lines = []

    for c in claims:
        if c.st is None:
            continue
        evs_by_id = {v["id"]: v for v in c.st["events"]}
        ents = {e["id"]: e for e in c.st["entities"]}
        for v in top_events(c.st):
            pev = claim_condition_event(v, evs_by_id)
            if pev is not None:
                subj_r = next((r for r in ("agent", "experiencer", "theme", "patient") if r in v["roles"] and v["roles"][r] in ents), None)
                obj_r = next((r for r in ("theme", "patient", "attribute") if r != subj_r and r in v["roles"] and v["roles"][r] in ents), None)
                ckey = (
                    v["verb"],
                    ents[v["roles"][subj_r]]["head"].lstrip("@") if subj_r else "",
                    ents[v["roles"][obj_r]]["head"].lstrip("@") if obj_r else "",
                )
                grp = cond_groups.setdefault(ckey, dict(pos=[], neg=[]))
                p_txt = _render_event_en(pev, c.st)
                if drs.is_negated(c.st, v["id"]):
                    grp["neg"].append((_render_event_en(v, c.st, negate_override=True), p_txt))
                else:
                    grp["pos"].append((_render_event_en(v, c.st, negate_override=False), p_txt))
            else:
                line = _render_event_en(v, c.st)
                line = line[0].upper() + line[1:]
                # Explicit structural annotations derived directly from AST
                if v["verb"] == "cause" and "agent" in v["roles"] and "theme" in v["roles"]:
                    line += " (one-way causal direction only — does NOT imply the reverse)"
                elif any("~some" in ents[t].get("mods", []) for t in v["roles"].values() if t in ents):
                    line += " (existential 'some' only — NOT guaranteed for every instance)"
                uncond_lines.append(f"- {line}.")

    out = []
    if title:
        out.append(f"{title} (deterministically compiled from verified .thought AST):")
    rule_no = 1
    for ckey, grp in cond_groups.items():
        if grp["pos"] and grp["neg"]:
            out.append(f"Rule {rule_no} [{ckey[0].upper()} {ckey[1]}]:")
            for q_txt, p_txt in grp["pos"]:
                q_cap = q_txt[0].upper() + q_txt[1:]
                out.append(f"  - POSITIVE: {q_cap} if {p_txt} — ONLY when NONE of the blocking/negative conditions below hold.")
            out.append("  - BLOCKING / NEGATIVE CONDITIONS (strictly override POSITIVE):")
            for q_txt, p_txt in grp["neg"]:
                q_cap = q_txt[0].upper() + q_txt[1:]
                out.append(f"    * {q_cap} if {p_txt} (even if positive conditions hold).")
            rule_no += 1
        else:
            for q_txt, p_txt in grp["pos"] + grp["neg"]:
                q_cap = q_txt[0].upper() + q_txt[1:]
                out.append(f"Rule {rule_no}: {q_cap} if {p_txt}.")
                rule_no += 1
    if uncond_lines:
        out.append("Additional established facts:")
        out.extend(uncond_lines)
    return "\n".join(out)


def auroc(scores, labels):
    pos = [s for s, y in zip(scores, labels) if y == 1]
    neg = [s for s, y in zip(scores, labels) if y == 0]
    if not pos or not neg:
        return 0.5
    wins = sum((1.0 if p > n else 0.5 if p == n else 0.0) for p in pos for n in neg)
    return wins / (len(pos) * len(neg))


def best_bal(scores, labels):
    """Best balanced accuracy across thresholds, plus fixed-threshold balanced accuracy at median."""
    cands = sorted(set(scores))
    pos = sum(y == 1 for y in labels)
    neg = sum(y == 0 for y in labels)
    best = (0.0, 0.0, 0.0, 0.0)
    for th in cands:
        tp = sum(1 for s, y in zip(scores, labels) if y == 1 and s >= th)
        tn = sum(1 for s, y in zip(scores, labels) if y == 0 and s < th)
        b = 0.5 * (tp / max(pos, 1) + tn / max(neg, 1))
        if b > best[0]:
            best = (b, tp / max(pos, 1), tn / max(neg, 1), th)
    return best


def eval_ebank(paths):
    """Benchmark the purely deterministic AST linter on clarity_ebank val sets (zero training, zero GPU)."""
    dl.set_version("1.10por")
    for p in paths:
        rows = [json.loads(l) for l in open(p)]
        by_t = collections.defaultdict(lambda: ([], [], []))   # type -> (scores, labels, flagged)
        all_s, all_y, all_f = [], [], []
        for r in rows:
            claims = parse_doc(r["language"])
            valid_codes = [c.code for c in claims if c.syntax_err is None]
            per, _, _ = dd.resolve_story(valid_codes)
            res_map = []
            vi = 0
            for c in claims:
                if c.syntax_err is None:
                    res_map.append(per[vi]); vi += 1
                else:
                    res_map.append({})
            sup = analyze_support(claims[:-1], claims[-1], res_map)
            sc = sup["score"]
            fl = 1 if sup["diagnostics"] else 0
            by_t[r["type"]][0].append(sc)
            by_t[r["type"]][1].append(r["label"])
            by_t[r["type"]][2].append(fl)
            all_s.append(sc); all_y.append(r["label"]); all_f.append(fl)

        print(f"\n=== Deterministic AST Linter on {p} ({len(rows)} items, 0 training, 0 GPU) ===")
        for t, (sc, yl, fl) in sorted(by_t.items()):
            auc = auroc(sc, yl)
            bb, rec, spec, th = best_bal(sc, yl)
            tp = sum(1 for f, y in zip(fl, yl) if y == 1 and f == 1)
            tn = sum(1 for f, y in zip(fl, yl) if y == 0 and f == 0)
            p_n = sum(y == 1 for y in yl); n_n = sum(y == 0 for y in yl)
            diag_bal = 0.5 * (tp / max(p_n, 1) + tn / max(n_n, 1))
            print(f"  {t:18s}: AUROC={auc:.3f}  opt_bal={bb:.3f} ({rec:.2f}/{spec:.2f} @ {th:.2f})  "
                  f"any_diag_bal={diag_bal:.3f} ({tp}/{p_n} pos, {tn}/{n_n} neg)")
        auc = auroc(all_s, all_y)
        bb, rec, spec, th = best_bal(all_s, all_y)
        print(f"  {'ALL':18s}: AUROC={auc:.3f}  opt_bal={bb:.3f} ({rec:.2f}/{spec:.2f} @ {th:.2f})")


DEMO_DOC = """# Thought-compiler demo: deciding whether to adopt a new architecture
s1 [seen]          HAVE +~pres :agent project +~the :theme parser +fast
s2 [assume]        REDUCE +~fut :agent parser +fast :theme bug +~pl
s3 [inf <- s1, s2] IMPROVE +~fut +~so :agent @ project :theme reliability
s4 [inf <- s1, s2] ADOPT +~oblig +~so :agent team +~the :theme it
s5 [seen]          REDUCE +~fut +not :agent parser +fast :theme bug +~pl
"""


def demo(show_mermaid=False, show_gloss=False):
    dl.set_version("1.10por")
    claims = parse_doc(DEMO_DOC)
    print("=== Canonical semantic view ===")
    for c in claims:
        print(" ", c.canonical())
    print("\n=== Spoken conlang surface view (V3 native) ===")
    for c in claims:
        print(" ", c.surface())
    if show_gloss:
        print("\n=== Interlinear bilingual gloss ===")
        for c in claims:
            for ln in c.gloss().splitlines():
                print(" ", ln)
    print("\n=== Linter diagnostics ===")
    diags = lint_doc(claims, strict_epistemic=True)
    for d in diags:
        print(f"  [{d['code']} {d['severity']}] {d['claim']}: {d['message']}")
    if show_mermaid:
        print("\n=== Mermaid proof graph ===")
        print(to_mermaid(claims, diags))


def selftest():
    dl.set_version("1.10por")
    claims = parse_doc(DEMO_DOC)
    assert len(claims) == 5 and all(c.syntax_err is None for c in claims), [c.syntax_err for c in claims]
    # Round-trip canonical -> code -> surface -> code
    for c in claims:
        assert dsf.parse(dsf.render(c.code)) == c.code, c.code
    diags = lint_doc(claims, strict_epistemic=True)
    codes = {d["code"] for d in diags}
    assert {"W03", "E05", "E06", "E08", "E10"} <= codes, codes
    # Circularity check
    cyc = parse_doc("s1 [inf <- s2] BE +~pres :theme dog :attribute animal\n"
                    "s2 [inf <- s1] BE +~pres :theme animal :attribute dog\n")
    assert "E07" in {d["code"] for d in lint_doc(cyc)}, lint_doc(cyc)
    # Clean valid argument produces 0 errors
    clean = parse_doc(
        "s1 [seen]          REQUIRE +~pres :agent animal +~gen :theme nutrient +~pl\n"
        "s2 [seen]          BE +~pres :theme mineral +~pl +~some :attribute nutrient +~pl\n"
        "s3 [inf <- s1, s2] REQUIRE +~pres +~so :agent animal +~gen :theme mineral +~pl +~some\n"
    )
    errs = [d for d in lint_doc(clean) if d["severity"] == "error"]
    assert not errs, errs
    # Unknown ~mark must be rejected as E01 syntax error
    bad_m = parse_doc("s1 [seen] BE +~pres :theme team +~adopt\n")
    assert bad_m[0].syntax_err and "unknown grammar mark" in bad_m[0].syntax_err, bad_m[0].syntax_err
    assert any(d["code"] == "E01" for d in lint_doc(bad_m)), lint_doc(bad_m)

    # --- V2 semantic checks (beyond bag-of-words!) ---
    # 1. E14 role-swap: "Alice gave a book to Bob" does NOT entail "Bob gave a book to Alice"
    swap1 = parse_doc(
        "s1 [seen]       GIVE :agent «Alice» :theme book :recipient «Bob»\n"
        "s2 [inf <- s1]  GIVE +~so :agent «Bob» :theme book :recipient «Alice»\n"
    )
    assert "E14" in {d["code"] for d in lint_doc(swap1)}, lint_doc(swap1)
    # Transitive illicit conversion: dog -> mammal -> animal does NOT entail animal -> dog
    swap2 = parse_doc(
        "s1 [seen]          BE +~pres :theme dog +~gen :attribute mammal\n"
        "s2 [seen]          BE +~pres :theme mammal +~gen :attribute animal\n"
        "s3 [inf <- s1, s2] BE +~pres +~so :theme animal +~gen :attribute dog\n"
    )
    assert "E14" in {d["code"] for d in lint_doc(swap2)}, lint_doc(swap2)
    # Valid transitive BE (dog -> animal) must produce 0 errors
    valid_tax = parse_doc(
        "s1 [seen]          BE +~pres :theme dog +~gen :attribute mammal\n"
        "s2 [seen]          BE +~pres :theme mammal +~gen :attribute animal\n"
        "s3 [inf <- s1, s2] BE +~pres +~so :theme dog +~gen :attribute animal\n"
    )
    assert not [d for d in lint_doc(valid_tax) if d["severity"] == "error"], lint_doc(valid_tax)
    # Causal reversal: "flood :cause rain" does NOT entail "rain :cause flood"
    swap3 = parse_doc(
        "s1 [seen]       FLOOD :theme bridge +~the :cause RAIN :agent storm\n"
        "s2 [inf <- s1]  RAIN +~so :agent storm :cause FLOOD :theme bridge +~the\n"
    )
    assert "E14" in {d["code"] for d in lint_doc(swap3)}, lint_doc(swap3)

    # 2. E15 conditional logic: MP & MT valid; affirming consequent, denying antecedent, unmet condition caught
    mp_ok = parse_doc(
        "s1 [seen]          WET +~pres :theme street +~the :condition RAIN +~pres :agent cloud +~pl\n"
        "s2 [seen]          RAIN +~pres :agent cloud +~pl\n"
        "s3 [inf <- s1, s2] WET +~pres +~so :theme street +~the\n"
    )
    assert not [d for d in lint_doc(mp_ok) if d["severity"] == "error"], lint_doc(mp_ok)
    mt_ok = parse_doc(
        "s1 [seen]          WET +~pres :theme street +~the :condition RAIN +~pres :agent cloud +~pl\n"
        "s2 [seen]          WET +~pres +not :theme street +~the\n"
        "s3 [inf <- s1, s2] RAIN +~pres +not +~so :agent cloud +~pl\n"
    )
    assert not [d for d in lint_doc(mt_ok) if d["severity"] == "error"], lint_doc(mt_ok)
    aff_cons = parse_doc(
        "s1 [seen]          WET +~pres :theme street +~the :condition RAIN +~pres :agent cloud +~pl\n"
        "s2 [seen]          WET +~pres :theme street +~the\n"
        "s3 [inf <- s1, s2] RAIN +~pres +~so :agent cloud +~pl\n"
    )
    assert "E15" in {d["code"] for d in lint_doc(aff_cons)}, lint_doc(aff_cons)
    deny_ant = parse_doc(
        "s1 [seen]          WET +~pres :theme street +~the :condition RAIN +~pres :agent cloud +~pl\n"
        "s2 [seen]          RAIN +~pres +not :agent cloud +~pl\n"
        "s3 [inf <- s1, s2] WET +~pres +not +~so :theme street +~the\n"
    )
    assert "E15" in {d["code"] for d in lint_doc(deny_ant)}, lint_doc(deny_ant)
    unmet = parse_doc(
        "s1 [seen]       WET +~pres :theme street +~the :condition RAIN +~pres :agent cloud +~pl\n"
        "s2 [inf <- s1]  WET +~pres +~so :theme street +~the\n"
    )
    assert "E15" in {d["code"] for d in lint_doc(unmet)}, lint_doc(unmet)

    # 3. E16 quantifier overgeneralization (~gen/~some -> ~every, ~some -> ~gen; valid Barbara passes)
    q_gen_to_univ = parse_doc(
        "s1 [seen]       FLY +~pres :agent bird +~gen\n"
        "s2 [inf <- s1]  FLY +~pres +~so :agent bird +~every\n"
    )
    assert "E16" in {d["code"] for d in lint_doc(q_gen_to_univ)}, lint_doc(q_gen_to_univ)
    q_some_to_gen = parse_doc(
        "s1 [seen]       FLY +~pres :agent bird +~some\n"
        "s2 [inf <- s1]  FLY +~pres +~so :agent bird +~gen\n"
    )
    assert "E16" in {d["code"] for d in lint_doc(q_some_to_gen)}, lint_doc(q_some_to_gen)
    q_mid_some = parse_doc(
        "s1 [seen]          BE +~pres :theme dog +~every :attribute pet\n"
        "s2 [seen]          BARK +~pres :agent pet +~some\n"
        "s3 [inf <- s1, s2] BARK +~pres +~so :agent dog +~every\n"
    )
    assert "E16" in {d["code"] for d in lint_doc(q_mid_some)}, lint_doc(q_mid_some)
    q_barbara_ok = parse_doc(
        "s1 [seen]          BE +~pres :theme dog +~every :attribute animal\n"
        "s2 [seen]          BREATHE +~pres :agent animal +~every\n"
        "s3 [inf <- s1, s2] BREATHE +~pres +~so :agent dog +~every\n"
    )
    assert not [d for d in lint_doc(q_barbara_ok) if d["severity"] == "error"], lint_doc(q_barbara_ok)

    # 4. E08 goal vs seen is NOT a contradiction; conflicting goals ARE a contradiction
    goal_vs_seen = parse_doc(
        "s1 [seen]  REDUCE +~pres +not :agent parser +fast :theme bug +~pl\n"
        "s2 [goal]  REDUCE +~pres :agent parser +fast :theme bug +~pl\n"
    )
    assert "E08" not in {d["code"] for d in lint_doc(goal_vs_seen)}, lint_doc(goal_vs_seen)
    goal_vs_goal = parse_doc(
        "s1 [goal]  REDUCE +~pres +not :agent parser +fast :theme bug +~pl\n"
        "s2 [goal]  REDUCE +~pres :agent parser +fast :theme bug +~pl\n"
    )
    assert "E08" in {d["code"] for d in lint_doc(goal_vs_goal)}, lint_doc(goal_vs_goal)

    # 5. Mermaid export contains flowchart, classes, support edges, and contradiction edge
    mmd = to_mermaid(claims, diags)
    assert mmd.startswith("flowchart TD") and "E08 contradiction" in mmd and "s1 --> s3" in mmd, mmd
    # 6. V2.2 Goal C ergonomics: '@sK' / 'seK' event-anaphora, '#noun' symbolic intra-claim refs, W19 necessity-only
    ergo = parse_doc(
        "s1 [seen]                      BE +~pres :theme «practitioner» +~pl :attribute «beginner»\n"
        "s2 [assume]                    DRIFT +~fut :theme work +~the :source «lean» :condition HAVE +~pres +not :agent @ «practitioner» :theme check +~pl +«mechanical» ;\n"
        "s3 [assume]                    FOLLOW +~pres +not :agent @ «practitioner» :theme check +~pl +«mechanical» :condition CREATE +not :agent @ «practitioner» :theme #check ;\n"
        "s4 [goal]                      PREVENT +~advise :agent @ «practitioner» :theme @s2\n"
        "s5 [inf ~lo <- s1, s2, s3, s4] CREATE +~advise +~so +~lo :agent @ «practitioner» :theme check +~pl +«mechanical»\n"
    )
    assert all(c.syntax_err is None for c in ergo), [c.syntax_err for c in ergo]
    assert "#3" in ergo[2].code and "«@s2»/N" in ergo[3].code, (ergo[2].code, ergo[3].code)
    assert "se2" in ergo[3].surface() and dsf.parse(dsf.render(ergo[3].code)) == ergo[3].code, ergo[3].surface()
    ergo_d = lint_doc(ergo, strict_epistemic=True)
    assert not [d for d in ergo_d if d["severity"] == "error"], ergo_d
    assert any(d["code"] == "W19" for d in ergo_d), ergo_d
    assert "s2 -.->|@s2| s4" in to_mermaid(ergo, ergo_d)

    # Round-trip canonical -> code -> surface (V3 native) -> parse_doc -> identical AST & diagnostics
    surf_doc = "\n".join(c.surface() for c in claims)
    surf_claims = parse_doc(surf_doc)
    assert [c.code for c in surf_claims] == [c.code for c in claims], (surf_doc, surf_claims)
    assert lint_doc(surf_claims, strict_epistemic=True) == diags

    # 7. merge_docs ('Pieces before wholes'): cross-piece E08, E15, E05/shared-[assume], E07 circularity, discharge
    # 7a. Cross-piece contradiction (E08) + shared [assume] dependency + E05 leak
    p_a = parse_doc(
        "s1 [assume]        REDUCE +~fut :agent cache +~the :theme latency\n"
        "s2 [seen]          IMPROVE +~pres :agent latency +low :theme retention\n"
        "s3 [inf ~lo <- s1, s2] IMPROVE +~fut +~so +~lo :agent cache +~the :theme retention\n"
    )
    p_b = parse_doc(
        "s1 [assume]        REDUCE +~fut :agent cache +~the :theme latency\n"
        "s2 [inf <- s1]     ADOPT +~fut +~so :agent team +~the :theme cache +~the\n"
        "s3 [seen]          REDUCE +~fut +not :agent cache +~the :theme latency\n"
    )
    m_ab = merge_docs([p_a, p_b], labels=["pieceA", "pieceB"])
    m_codes = {d["code"] for d in m_ab["diags"]}
    assert "E08" in m_codes and "E05" in m_codes, m_ab["diags"]
    assert len(m_ab["shared_assumes"]) == 1 and m_ab["shared_assumes"][0]["claim"] == "s1", m_ab["shared_assumes"]
    assert any(d["code"] == "E08" for d in m_ab["cross_diags"]), m_ab["cross_diags"]
    m_mmd = to_mermaid(m_ab["claims"], m_ab["diags"], groups=m_ab["groups"])
    assert "subgraph g0[\"shared\"]" in m_mmd and "E08 contradiction" in m_mmd, m_mmd

    # 7b. Cross-piece unmet condition & violated condition (E15)
    c_rule = parse_doc(
        "s1 [seen]  SPEED +~pres :agent cache +~the :theme read +~pl :condition BE +~pres :theme data :attribute immutable\n"
    )
    c_unmet = parse_doc(
        "s1 [seen]  SPEED +~pres :agent cache +~the :theme read +~pl\n"
    )
    m_unmet = merge_docs([c_rule, c_unmet], labels=["caveat", "claim"])
    assert any(d["code"] == "E15" and "unmet condition" in d["message"] for d in m_unmet["cross_diags"]), m_unmet["diags"]
    c_viol = parse_doc(
        "s1 [seen]  SPEED +~pres :agent cache +~the :theme read +~pl\n"
        "s2 [seen]  BE +~pres +not :theme data :attribute immutable\n"
    )
    m_viol = merge_docs([c_rule, c_viol], labels=["caveat", "claim"])
    assert any(d["code"] == "E15" and "condition violated" in d["message"] for d in m_viol["cross_diags"]), m_viol["diags"]
    c_sat = parse_doc(
        "s1 [seen]  SPEED +~pres :agent cache +~the :theme read +~pl\n"
        "s2 [seen]  BE +~pres :theme data :attribute immutable\n"
    )
    m_sat = merge_docs([c_rule, c_sat], labels=["caveat", "claim"])
    assert not any(d["code"] == "E15" for d in m_sat["diags"]), m_sat["diags"]

    # 7c. Assumption discharge propagates ancestor [assume] into E05 across pieces
    d_src = parse_doc(
        "s1 [assume]         BE +~pres :theme parser +fast :attribute safe\n"
        "s2 [inf ~lo <- s1]  REDUCE +~fut +~so +~lo :agent parser +fast :theme bug +~pl\n"
    )
    d_use = parse_doc(
        "s1 [assume]     REDUCE +~fut :agent parser +fast :theme bug +~pl\n"
        "s2 [inf <- s1]  IMPROVE +~fut +~so :agent parser +fast :theme bug +~pl\n"
    )
    m_dis = merge_docs([d_src, d_use], labels=["src", "use"])
    assert len(m_dis["discharged"]) == 1, m_dis["discharged"]
    assert any(d["code"] == "E05" for d in m_dis["cross_diags"]), m_dis["diags"]
    assert len(m_dis["shared_assumes"]) == 1, m_dis["shared_assumes"]

    # 7d. Cross-piece circularity (E07): A assumes P->Q, B assumes Q->P
    cyc_a = parse_doc(
        "s1 [assume]         BE +~pres :theme dog :attribute animal\n"
        "s2 [inf ~lo <- s1]  BE +~pres +~so +~lo :theme animal :attribute dog\n"
    )
    cyc_b = parse_doc(
        "s1 [assume]         BE +~pres :theme animal :attribute dog\n"
        "s2 [inf ~lo <- s1]  BE +~pres +~so +~lo :theme dog :attribute animal\n"
    )
    m_cyc = merge_docs([cyc_a, cyc_b], labels=["cycA", "cycB"])
    assert any(d["code"] == "E07" for d in m_cyc["cross_diags"]), m_cyc["diags"]

    print("selftest ok (v1 + E14-E16 + W17-W19 + @sK/seK + #noun + V3 native surface + Mermaid + merge verified)")


ADVERSARIAL_SUITE = [
    # (category, label[0=valid, 1=flawed], doc)  — paired cases share IDENTICAL bag-of-words concepts!
    ("role-swap", 0,
     "s1 [seen]       GIVE :agent «Alice» :theme book :recipient «Bob»\n"
     "s2 [inf <- s1]  GIVE +~so :agent «Alice» :theme book :recipient «Bob»\n"),
    ("role-swap", 1,
     "s1 [seen]       GIVE :agent «Alice» :theme book :recipient «Bob»\n"
     "s2 [inf <- s1]  GIVE +~so :agent «Bob» :theme book :recipient «Alice»\n"),
    ("role-swap", 0,
     "s1 [seen]       CAUSE +~pres :agent exercise +heavy :theme rate +high\n"
     "s2 [inf <- s1]  CAUSE +~pres +~so :agent exercise +heavy :theme rate +high\n"),
    ("role-swap", 1,
     "s1 [seen]       CAUSE +~pres :agent exercise +heavy :theme rate +high\n"
     "s2 [inf <- s1]  CAUSE +~pres +~so :agent rate +high :theme exercise +heavy\n"),
    ("role-swap", 0,
     "s1 [seen]          BE +~pres :theme dog +~gen :attribute mammal\n"
     "s2 [seen]          BE +~pres :theme mammal +~gen :attribute animal\n"
     "s3 [inf <- s1, s2] BE +~pres +~so :theme dog +~gen :attribute animal\n"),
    ("role-swap", 1,
     "s1 [seen]          BE +~pres :theme dog +~gen :attribute mammal\n"
     "s2 [seen]          BE +~pres :theme mammal +~gen :attribute animal\n"
     "s3 [inf <- s1, s2] BE +~pres +~so :theme animal +~gen :attribute dog\n"),
    ("role-swap", 0,
     "s1 [seen]       FLOOD :theme bridge +~the :cause RAIN :agent storm\n"
     "s2 [inf <- s1]  FLOOD +~so :theme bridge +~the :cause RAIN :agent storm\n"),
    ("role-swap", 1,
     "s1 [seen]       FLOOD :theme bridge +~the :cause RAIN :agent storm\n"
     "s2 [inf <- s1]  RAIN +~so :agent storm :cause FLOOD :theme bridge +~the\n"),
    ("conditional", 0,
     "s1 [seen]          WET +~pres :theme street +~the :condition RAIN +~pres :agent cloud +~pl\n"
     "s2 [seen]          RAIN +~pres :agent cloud +~pl\n"
     "s3 [inf <- s1, s2] WET +~pres +~so :theme street +~the\n"),
    ("conditional", 1,
     "s1 [seen]          WET +~pres :theme street +~the :condition RAIN +~pres :agent cloud +~pl\n"
     "s2 [seen]          WET +~pres :theme street +~the\n"
     "s3 [inf <- s1, s2] RAIN +~pres +~so :agent cloud +~pl\n"),
    ("conditional", 0,
     "s1 [seen]          WET +~pres :theme street +~the :condition RAIN +~pres :agent cloud +~pl\n"
     "s2 [seen]          WET +~pres +not :theme street +~the\n"
     "s3 [inf <- s1, s2] RAIN +~pres +not +~so :agent cloud +~pl\n"),
    ("conditional", 1,
     "s1 [seen]          WET +~pres :theme street +~the :condition RAIN +~pres :agent cloud +~pl\n"
     "s2 [seen]          RAIN +~pres +not :agent cloud +~pl\n"
     "s3 [inf <- s1, s2] WET +~pres +not +~so :theme street +~the\n"),
    ("conditional", 0,
     "s1 [seen]          START +~fut +not :theme car +~the :condition BE +~pres :theme battery +~the :attribute dead\n"
     "s2 [seen]          BE +~pres :theme battery +~the :attribute dead\n"
     "s3 [inf <- s1, s2] START +~fut +not +~so :agent car +~the\n"),
    ("conditional", 1,
     "s1 [seen]       START +~fut +not :theme car +~the :condition BE +~pres :theme battery +~the :attribute dead\n"
     "s2 [inf <- s1]  START +~fut +not +~so :agent car +~the\n"),
    ("quantifier", 0,
     "s1 [seen]       FLY +~pres :agent bird +~every\n"
     "s2 [inf <- s1]  FLY +~pres +~so :agent bird +~gen\n"),
    ("quantifier", 1,
     "s1 [seen]       FLY +~pres :agent bird +~gen\n"
     "s2 [inf <- s1]  FLY +~pres +~so :agent bird +~every\n"),
    ("quantifier", 0,
     "s1 [seen]       HAVE +~pres :agent car +~every +electric :theme range +long\n"
     "s2 [inf <- s1]  HAVE +~pres +~so :agent car +~some +electric :theme range +long\n"),
    ("quantifier", 1,
     "s1 [seen]       HAVE +~pres :agent car +~some +electric :theme range +long\n"
     "s2 [inf <- s1]  HAVE +~pres +~so :agent car +~every +electric :theme range +long\n"),
    ("quantifier", 0,
     "s1 [seen]          BE +~pres :theme dog +~every :attribute animal\n"
     "s2 [seen]          BREATHE +~pres :agent animal +~every\n"
     "s3 [inf <- s1, s2] BREATHE +~pres +~so :agent dog +~every\n"),
    ("quantifier", 1,
     "s1 [seen]          BE +~pres :theme dog +~every :attribute pet\n"
     "s2 [seen]          BARK +~pres :agent pet +~some\n"
     "s3 [inf <- s1, s2] BARK +~pres +~so :agent dog +~every\n"),
]


def eval_adversarial():
    """Compare Bag-of-Words concept-overlap baseline vs Deterministic AST Linter v2 on paired
    same-vocabulary structural fallacies (role swaps, conditionals, quantifier leaps)."""
    dl.set_version("1.10por")
    by_cat = collections.defaultdict(lambda: [[], [], []])  # ast_pred, bow_pred, label
    for cat, label, doc in ADVERSARIAL_SUITE:
        claims = parse_doc(doc)
        diags = lint_doc(claims, strict_epistemic=True)
        ast_err = 1 if any(d["severity"] == "error" for d in diags) else 0
        # Bag-of-words baseline: ignores roles, polarity of conditionals, and quantifiers (concept grounding only)
        p_cs = set()
        for c in claims[:-1]:
            if c.st:
                p_cs |= extract_concepts(c.st)[0]
        h_cs = extract_concepts(claims[-1].st)[0] if claims[-1].st else set()
        bow_err = 1 if (h_cs - p_cs) else 0
        by_cat[cat][0].append(ast_err)
        by_cat[cat][1].append(bow_err)
        by_cat[cat][2].append(label)
    print(f"\n=== Adversarial Structural Clarity Benchmark ({len(ADVERSARIAL_SUITE)} paired items, 0 training, 0 GPU) ===")
    all_a, all_b, all_y = [], [], []
    for cat, (ap, bp, yl) in sorted(by_cat.items()):
        a_acc = sum(x == y for x, y in zip(ap, yl)) / len(yl)
        b_acc = sum(x == y for x, y in zip(bp, yl)) / len(yl)
        print(f"  {cat:14s} ({len(yl):2d} items):  AST linter = {a_acc:5.1%} (AUROC {auroc(ap, yl):.3f})  |  "
              f"Bag-of-Words = {b_acc:5.1%} (AUROC {auroc(bp, yl):.3f})")
        all_a += ap; all_b += bp; all_y += yl
    print(f"  {'ALL':14s} ({len(all_y):2d} items):  AST linter = {sum(x==y for x,y in zip(all_a,all_y))/len(all_y):5.1%} "
          f"(AUROC {auroc(all_a, all_y):.3f})  |  "
          f"Bag-of-Words = {sum(x==y for x,y in zip(all_b,all_y))/len(all_y):5.1%} (AUROC {auroc(all_b, all_y):.3f})")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    sub.add_parser("adversarial")
    dm = sub.add_parser("demo")
    dm.add_argument("--mermaid", action="store_true")
    dm.add_argument("--gloss", action="store_true")
    ck = sub.add_parser("check")
    ck.add_argument("file")
    ck.add_argument("--surface", action="store_true")
    ck.add_argument("--gloss", action="store_true")
    ck.add_argument("--canonical", action="store_true")
    ck.add_argument("--lenient", action="store_true", help="don't require epistemic tags")
    mg = sub.add_parser("merge", help="merge 2+ .thought pieces into one graph and lint cross-piece issues")
    mg.add_argument("files", nargs="+", help="two or more .thought files to merge")
    mg.add_argument("--out", default="", help="write merged canonical .thought file")
    mg.add_argument("--mermaid", nargs="?", const="-", default="",
                    help="output Mermaid proof graph (stdout if no path, or write to given file)")
    mg.add_argument("--surface", action="store_true")
    mg.add_argument("--gloss", action="store_true")
    mg.add_argument("--no_canonical", action="store_true", help="omit merged canonical listing from stdout")
    mg.add_argument("--no_dedup", action="store_true", help="keep identical claims separate instead of unifying")
    mg.add_argument("--lr", action="store_true", help="left-to-right Mermaid layout")
    mg.add_argument("--lenient", action="store_true", help="don't require epistemic tags")
    mm = sub.add_parser("mermaid")
    mm.add_argument("file")
    mm.add_argument("--out", default="")
    mm.add_argument("--surface", action="store_true")
    mm.add_argument("--lr", action="store_true", help="left-to-right layout instead of top-down")
    mm.add_argument("--lenient", action="store_true")
    eb = sub.add_parser("ebank")
    eb.add_argument("--data", nargs="+", default=["plainspeak/clarity_ebank_gold/val.jsonl",
                                                  "plainspeak/clarity_ebank_v200orx/val.jsonl"])
    a = ap.parse_args()
    if a.cmd == "selftest":
        selftest()
    elif a.cmd == "adversarial":
        eval_adversarial()
    elif a.cmd == "demo":
        demo(show_mermaid=a.mermaid, show_gloss=a.gloss)
    elif a.cmd == "check":
        dl.set_version("1.10por")
        claims = parse_doc(open(a.file).read())
        if a.canonical:
            for c in claims:
                print(c.canonical())
        if a.surface:
            for c in claims:
                print(c.surface())
        if a.gloss:
            for c in claims:
                print(c.gloss())
        diags = lint_doc(claims, strict_epistemic=not a.lenient)
        for d in diags:
            print(f"[{d['code']} {d['severity']}] {d['claim']}: {d['message']}")
        print(f"total: {sum(d['severity']=='error' for d in diags)} errors, "
              f"{sum(d['severity']=='warning' for d in diags)} warnings")
    elif a.cmd == "merge":
        if len(a.files) < 2:
            ap.error("merge requires at least two .thought files")
        dl.set_version("1.10por")
        docs = [parse_doc(open(p).read()) for p in a.files]
        labels = [os.path.splitext(os.path.basename(p))[0] for p in a.files]
        # Disambiguate duplicate basenames if any
        seen_lbl = collections.Counter()
        uniq_labels = []
        for l in labels:
            seen_lbl[l] += 1
            uniq_labels.append(l if seen_lbl[l] == 1 else f"{l}_{seen_lbl[l]}")
        res = merge_docs(docs, labels=uniq_labels, dedup=not a.no_dedup, strict_epistemic=not a.lenient)
        print(format_merge_report(
            res,
            show_canonical=not a.no_canonical,
            show_surface=a.surface,
            show_gloss=a.gloss,
        ))
        if a.out:
            with open(a.out, "w") as f:
                f.write(f"# Merged from: {', '.join(a.files)}\n")
                for c in res["claims"]:
                    f.write(c.canonical() + "\n")
            print(f"Wrote merged .thought -> {a.out}")
        if a.mermaid:
            mmd = to_mermaid(res["claims"], res["diags"], view="surface" if a.surface else "canonical",
                             direction="LR" if a.lr else "TD", groups=res["groups"])
            if a.mermaid == "-":
                print("\n=== Merged Mermaid proof graph ===")
                print(mmd)
            else:
                with open(a.mermaid, "w") as f:
                    f.write(mmd + "\n")
                print(f"Wrote merged Mermaid proof graph -> {a.mermaid}")
    elif a.cmd == "mermaid":
        dl.set_version("1.10por")
        claims = parse_doc(open(a.file).read())
        diags = lint_doc(claims, strict_epistemic=not a.lenient)
        mmd = to_mermaid(claims, diags, view="surface" if a.surface else "canonical",
                         direction="LR" if a.lr else "TD")
        if a.out:
            with open(a.out, "w") as f:
                f.write(mmd + "\n")
            print(f"Wrote Mermaid proof graph -> {a.out}")
        else:
            print(mmd)
    elif a.cmd == "ebank":
        eval_ebank(a.data)


if __name__ == "__main__":
    main()
