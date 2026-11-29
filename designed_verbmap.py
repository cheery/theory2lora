"""V2.0 verbs, step 3 (language_experiment3.md "V2.0 verbit"): what each split sense, idiom and light-verb
construction from plainspeak/lexicon2/sense_labels.jsonl becomes in the language. Choices by Claude (2026-11-25),
under the user's constraints: no English leakage at the seams, checkable, readable; reuse core words first.

Rules
  R1  The dominant sense keeps the verb's symbol.
  R2  Another sense becomes an existing core verb when one fits (turn 'become' -> BECOME, hold 'contain' -> CONTAIN).
  R3  When the arguments already tell the senses apart in the language (tell a story / tell someone; stay here /
      stay brave), there is no split: one symbol, the role and argument decide ('argument').
  R4  Otherwise a defined verb «w» whose body is in core words (designed_grammar.md §7); untrained until data exists.
  R5  Idioms and light verbs become what they mean, in core words: give up -> QUIT, take a deep breath -> BREATHE +deep.
  C1  Time as motion is one construction: a period elapses = PASS :theme <period> (days passed, time went by, days
      turned into weeks, time slipped away); a period starts = BEGIN :theme <period> (night fell, dawn broke, the day
      arrived, autumn came). PASS therefore means 'elapse'; spatial 'pass by' becomes GO +past.
  C2  Emotion as motion is one construction: FEEL :agent <experiencer> :theme <emotion> with manner/degree on FEEL
      (fear crept in -> FEEL +slow; joy washed over her -> FEEL +sudden; anger rose -> FEEL ~more; heart soared ->
      FEEL :theme joy ~hi; heart broke -> FEEL :theme sorrow ~max). Bodily ones that are literally true stay
      literal (heart raced -> BEAT :theme heart +fast).

Target notation: VERB, :role, $slot (filled from the English construction's own argument), noun, +modifier, ~mark.

    python3 designed_verbmap.py check      (every word in a target exists in the V1.10 lexicon, or is «defined»)
"""
import json
import sys

# (verb, english sense or idiom, kind, target)   kind: keep | core | argument | define | idiom | light | construction
MAP = [
    # --- sense splits ---
    ("pass", "move past", "core", "GO +past :agent $agent :location $place"),
    ("pass", "(time) pass", "construction", "PASS :theme $period"),
    ("arrive", "(day/event) come", "construction", "BEGIN :theme $period"),
    ("spread", "open out (arms)", "core", "OPEN +wide :agent $agent :theme arm ~pl"),
    ("spread", "spread kindness = give out", "core", "SHARE +wide :agent $agent :theme $quality"),
    ("mean", "intend (didn't mean to)", "core", "INTEND :agent $agent :topic $event"),
    ("promise", "(thing) promise = offer", "core", "OFFER :agent $thing :theme $benefit"),
    ("hear", "hear of = learn by report", "argument", "HEAR :agent $agent :theme story :topic $content"),
    ("care", "care for = look after", "core", "TEND :agent $agent :theme $theme"),
    ("reach", "arrive at", "core", "ARRIVE :agent $agent :goal $place"),
    ("rise", "(feeling) grow", "construction", "FEEL ~more :agent $experiencer :theme $emotion"),
    ("rise", "(mountain) stand high", "core", "STAND +high :theme $theme"),
    ("blow", "(whistle) sound", "core", "SOUND :theme $instrument"),
    ("miss", "long for (absent)", "core", "YEARN :agent $agent :theme $theme"),
    ("call", "name (a city called X)", "core", "NAME :theme $theme :attribute $name"),
    ("cry", "cry out (shout)", "core", "SHOUT :agent $agent :quote $quote"),
    ("touch", "move emotionally", "core", "AFFECT :agent $agent :theme $heart"),
    ("speak", "speak of = tell about", "core", "TELL :agent $agent :topic $topic"),
    ("read", "(sign) read = say", "core", "SAY :agent $sign :quote $quote"),
    ("lie", "be located", "core", "BE :theme $theme :location $place"),
    ("turn", "become (the sky turned dark)", "core", "BECOME :theme $theme :attribute $attribute"),
    ("turn", "(time) turn into", "construction", "PASS :theme $period"),
    ("stay", "remain in a state / last", "argument", "STAY :theme $theme :attribute $state"),
    ("belong", "belong to = be owned by", "core", "OWN :agent $owner :theme $thing"),
    ("tell", "tell stories (narrate)", "argument", "TELL :agent $agent :theme story"),
    ("tell", "(thing) tell of = show, record", "core", "SHOW :agent $thing :topic $content"),
    ("keep", "keep doing = continue", "core", "CONTINUE :agent $agent :topic $event"),
    ("believe", "believe in = have faith in", "core", "TRUST :agent $agent :theme $theme"),
    ("stand", "be located (stood on the shore)", "argument", "STAND :agent $agent :location $place"),
    ("have", "have = experience (an idea, a feeling)", "core", "EXPERIENCE :agent $agent :theme $theme"),
    ("wish", "wish (that) = want the unreal", "argument", "WISH :agent $agent :topic $event"),
    ("bring", "cause (bring joy)", "core", "CAUSE :agent $cause :theme $effect"),
    ("hold", "contain", "core", "CONTAIN :theme $container :patient $content"),
    ("show", "(map) show = depict", "core", "DEPICT :agent $picture :theme $theme"),
    ("lead", "(path) lead to", "core", "CONNECT :theme $path :goal $place"),
    ("leave", "leave behind", "argument", "LEAVE +behind :agent $agent :theme $theme"),
    ("feel", "perceive by touch/body", "core", "SENSE :agent $agent :theme $theme"),
    ("discover", "find out (that)", "core", "LEARN :agent $agent :topic $content"),
    ("move", "move away = change home", "core", "DEPART +far :agent $agent"),
    ("welcome", "greeting formula", "core", "GREET :agent $agent :recipient $recipient"),
    ("draw", "attract", "core", "ATTRACT :agent $thing :theme $theme"),
    ("break", "interrupt (a noise broke the quiet)", "core", "INTERRUPT :agent $agent :theme $theme"),
    ("play", "(music) play = sound", "core", "SOUND :theme music"),
    ("make", "cause (made him smile)", "core", "CAUSE :agent $cause :theme $event"),
    ("grow", "increase / develop", "argument", "GROW :theme $theme"),
    ("share", "share = tell", "core", "TELL :agent $agent :theme $content :recipient $recipient"),
    ("look", "look = seem", "core", "SEEM :theme $theme :attribute $attribute"),
    ("take", "take = bring to", "core", "BRING :agent $agent :theme $theme :goal $place"),
    ("paint", "color (sunset painting the sky)", "core", "COLOR :agent $agent :theme $theme :attribute $color"),
    # --- idioms ---
    ("set", "set off/out = start a journey", "idiom", "DEPART :agent $agent"),
    ("light", "(face/eyes) light up = show joy", "idiom", "SHOW :agent $person :theme joy"),
    ("do", "can do it = succeed", "idiom", "SUCCEED +can :agent $agent"),
    ("press", "press on = keep going", "idiom", "CONTINUE :agent $agent"),
    ("shake", "shake head = gesture of no/doubt", "idiom", "SHAKE :agent $agent :theme head"),
    ("creep", "(fear/doubt) creep in", "construction", "FEEL +slow :agent $experiencer :theme $emotion"),
    ("roll", "(clouds) roll in = arrive", "idiom", "ARRIVE :theme $theme"),
    ("fall", "night fell", "construction", "BEGIN :theme night"),
    ("like", "would you like to = polite want", "idiom", "WANT +~pres :agent you :topic $event ?"),
    ("slip", "time slipped away", "construction", "PASS +fast :theme time"),
    ("let", "let go (of) = release", "idiom", "RELEASE :agent $agent :theme $theme"),
    ("race", "heart raced", "idiom", "BEAT +fast :theme heart"),
    ("pull", "(feeling) pull closer = attract", "idiom", "ATTRACT :agent $cause :theme $theme"),
    ("call", "(thing) call to = attract, invite", "idiom", "ATTRACT :agent $thing :theme $theme"),
    ("stumble", "stumble upon = find by chance", "idiom", "FIND +sudden :agent $agent :theme $theme"),
    ("flow", "words flowed = spoke easily", "idiom", "SPEAK +easy :agent $agent"),
    ("wave", "wave goodbye", "idiom", "WAVE :agent $agent :topic goodbye"),
    ("lie", "X lies in Y = consists in", "idiom", "BE :theme $theme :attribute $attribute"),
    ("close", "close eyes", "idiom", "CLOSE :agent $agent :theme eye ~pl"),
    ("wash", "(feeling) wash over", "construction", "FEEL +sudden :agent $experiencer :theme $emotion"),
    ("wash", "wash away (sadness)", "idiom", "REMOVE :agent $agent :theme $emotion"),
    ("wait", "waiting to be told = not yet", "idiom", "WAIT :theme $theme"),
    ("go", "time went on/by", "construction", "PASS :theme time"),
    ("go", "wherever they went", "idiom", "GO :agent $agent :location place +every"),
    ("shine", "eyes shining = joy", "idiom", "SHINE :theme eye ~pl"),
    ("believe", "couldn't believe her eyes = was amazed", "idiom", "BE :theme $agent :attribute amazed"),
    ("echo", "(words) echoed in her mind", "idiom", "REMEMBER +again :agent $agent :theme $words"),
    ("echo", "echo = imitate", "idiom", "COPY :agent $agent :theme $theme"),
    ("stand", "stand tall/firm = be brave", "idiom", "STAND +firm :agent $agent"),
    ("work", "work together = cooperate", "idiom", "WORK +together :agent $agent"),
    ("bring", "bring back = restore", "idiom", "RESTORE :agent $agent :theme $theme"),
    ("lose", "lose one's way = get lost", "idiom", "BECOME :theme $agent :attribute lost"),
    ("soar", "heart/spirit soared = great joy", "construction", "FEEL :agent $experiencer :theme joy ~hi"),
    ("hold", "hold breath", "idiom", "HOLD :agent $agent :theme breath"),
    ("lift", "(tension) lift = go away", "idiom", "END :theme $feeling"),
    ("lift", "heart lifting = mood improves", "construction", "FEEL ~more :agent $experiencer :theme joy"),
    ("invite", "(thing) invite closer = attract", "idiom", "ATTRACT :agent $thing :theme $theme"),
    ("join", "join in = take part", "idiom", "JOIN :agent $agent"),
    ("push", "push through = persist", "idiom", "CONTINUE +hard :agent $agent"),
    ("push", "(curiosity) push forward = drive", "idiom", "CAUSE :agent $cause :theme $event"),
    ("break", "heart broke = great sorrow", "construction", "FEEL :agent $experiencer :theme sorrow ~max"),
    ("break", "dawn broke", "construction", "BEGIN :theme dawn"),
    ("chase", "chase a dream = strive for", "idiom", "TRY :agent $agent :topic $goal"),
    ("remember", "'Remember, ...' = keep in mind", "idiom", "REMEMBER +~pres :agent you :topic $content"),
    ("run", "a chill ran down her spine = sudden fear", "construction", "FEEL +sudden :agent $experiencer :theme fear"),
    ("rush", "(feeling) rush through", "construction", "FEEL +sudden :agent $experiencer :theme $emotion"),
    ("watch", "watch over = look after", "idiom", "TEND :agent $agent :theme $theme"),
    ("give", "give up = stop trying", "idiom", "QUIT :agent $agent"),
    ("find", "find out = learn", "idiom", "LEARN :agent $agent :topic $content"),
    ("find", "find one's way", "idiom", "ARRIVE :agent $agent :goal $place"),
    ("find", "find oneself = end up", "idiom", "BE +sudden :theme $agent :location $place"),
    ("build", "built on = based on", "idiom", "BASE :theme $theme :source $basis"),
    ("catch", "caught her eye = was noticed", "idiom", "NOTICE :agent $person :theme $thing"),
    ("take", "take over = control", "idiom", "CONTROL :agent $agent :theme $theme"),
    ("swirl", "thoughts swirling = confusion", "construction", "FEEL :agent $experiencer :theme confusion"),
    ("come", "come true = happen as wished", "idiom", "HAPPEN :theme $wish"),
    ("come", "(season) came", "construction", "BEGIN :theme $period"),
    ("get", "get up", "idiom", "STAND +up :agent $agent"),
    ("get", "get together", "idiom", "MEET :agent $agent"),
    ("get", "become (got better, got closer)", "core", "BECOME :theme $theme :attribute $attribute"),
    # --- light verbs ---
    ("have", "have a great time", "light", "ENJOY ~hi :agent $agent"),
    ("have", "have an idea = think of", "light", "THINK +new :agent $agent :topic $idea"),
    ("have", "have a dream = dream", "light", "DREAM :agent $agent :topic $content"),
    ("make", "make a choice = choose", "light", "CHOOSE :agent $agent"),
    ("make", "make a speech = speak", "light", "SPEAK :agent $agent"),
    ("make", "make a wish = wish", "light", "WISH :agent $agent :topic $content"),
    ("make", "make a plan = plan", "light", "PLAN :agent $agent :topic $content"),
    ("take", "take a deep breath = breathe in", "light", "BREATHE +deep :agent $agent"),
    ("take", "take a step = step", "light", "STEP :agent $agent"),
]


def check():
    lex = json.load(open("plainspeak/designed_v110/lexicon.json"))
    F = {s["form"] for s in lex["symbols"]}
    bad = []
    for v, e, k, t in MAP:
        for w in t.split():
            if w[0] in ":$~?«":
                continue
            form = f"{w[1:]}/M" if w[0] == "+" else f"{w.lower()}/V" if w.isupper() else f"{w}/N"
            if form not in F:
                bad.append((v, e, form))
    kinds = {}
    for _, _, k, _ in MAP:
        kinds[k] = kinds.get(k, 0) + 1
    print(f"{len(MAP)} mappings: {kinds}")
    for b in bad:
        print("  not in lexicon:", b)
    return not bad


if __name__ == "__main__":
    if sys.argv[1:] == ["check"]:
        sys.exit(0 if check() else 1)
