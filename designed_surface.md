# Pintasyntaksi (ihmisille, V3)

Tila 2026-11-28. Toteutus [`designed_surface.py`](file:///home/henri/llm/designed_surface.py) ja [`designed_roots.py`](file:///home/henri/llm/designed_roots.py) (koodi on ratkaiseva ristiriidassa).

## 1. Linjaus (Henri, 2026-11-25 & 2026-11-28)

- **Mallit käyttävät symbolitokeneita** (koodi, yksi token symbolia kohden). Pintasyntaksi on **ihmisiä varten** (Tavoite C): ihminen lukee, puhuu ja kirjoittaa pintaa, ja jäsennin ja kirjoitin muuntavat sen tokeneiksi ja takaisin häviöttömästi.
- Tausta: sekoituskoe (`designed_scramble.py`, `language_experiment3.md`) näytti, että symbolin englantilainen nimi ei juuri auta malleja (kuulija 93,2 % vs. 92,4 %), joten pinnan sanamuodot valitaan ihmisen ehdoilla.

## 2. Periaatteet

1. **Häviötön:** `parse(render(code, native=True)) == code` ja `parse(render(code, native=False)) == code` jokaiselle viestille. Testi: `python3 designed_surface.py test plainspeak/designed_v3n/codes.jsonl` (2026-11-28: **136 582 / 136 582** molemmissa tiloissa).
2. **Yksi token = yksi sana.** Pinnan sanat vastaavat koodin tokeneita yksi yhteen, samassa järjestyksessä. Pinnan kielioppi on siis sama kuin koodin (`designed_grammar.md` §2), ja kaikki `designed_lint.py`:n tarkistukset toimivat suoraan myös puhutulle pinnalle.
3. **Sanaluokka näkyy muodosta** (Lojbanin tapaan): partikkeli on yksi tavu (CV tai V), oma sisältösana on `juuri + o/i/e` ilman yhdysviivaa (≥ 4 merkkiä), harvinainen varasana käyttää yhdysviivaa (`parser-o`), nimi alkaa isolla kirjaimella.
4. **Zipfin mukainen lyhyys:** 61 partikkelia (roolit, kieliopin merkit, kielto `ni` ja pronominit `me/do/mu/lo/la/ki/pa`) ovat yhden tavun CV-sanoja; yleisimmät ydinjuuret ja 10 arkista asteikkoa ovat 2-tavuisia (`CVC + o/i/e`); loput ydinjuuret ovat 3-tavuisia (`CVCVC + o/i/e`).
5. **Ei näennäistä englantia:** jokaisen oman juuren muodot (`r`, `ro`, `ri`, `re`) tarkistetaan koneellisesti englannin sanastoa vastaan.

## 3. Sanat (V3)

| laji | muoto | esimerkki |
| --- | --- | --- |
| oma substantiivi | juuri + `o` (ilman viivaa) | `kamuvo` (project), `ritabo` (team), `nedo` (world) |
| oma verbi | juuri + `i` (ilman viivaa) | `simi` (be), `gosi` (have), `renili` (reduce) |
| oma tarkenne | juuri + `e` (ilman viivaa) | `gade` (fast), `nave` (big), `nuve` (small) |
| harvinainen / juureton sana | englannin lemma + `-o`/`-i`/`-e` | `parser-o`, `bug-o`, `reliability-o` |
| lainasana (`«...»`) | `«sana»` + `-o`/`-i`/`-e` | `«cache»-o`, `«scrub»-i` |
| nimi | iso alkukirjain, yksi sana; muuten `«…»` | `Mia`, `«Mr. Brown»` |
| partikkeli | CV tai V, pienet kirjaimet | `fa`, `fe`, `ca`, `ni`, `mu`, `e` |
| viittaus `#k` | `ri` + numero | `ri2` |
| modus | `?` `!` koodin paikalla | `? …` |

Viesti päättyy pisteeseen. Isoja kirjaimia on vain nimissä (ei lauseen alussa). Sama juuri eri päätteillä on saman käsitteen eri luokka (`renilo` = vähennys, `renili` = vähentää, `renile` = vähentävä).

## 4. Omat juuret ja asteikkojen vokaalivaihtelu (`plainspeak/lexicon2/roots_v3.json`)

- **1 000 bijektiivistä ydinsanaa** (`designed_roots.py`, kattaa **89,2 %** kaikista `designed_v3n`-korpuksen sisältötokeneista):
  - Äänteet (suomen mukainen ääntäminen): vokaalit `a e i o u`, alkukonsonantit `p t k b d g m n s v l r h`, loppukonsonantit `p t k b d g m n s v l r` (ei `c`/`z`/`f` juurissa → partikkelit `fa`/`fe`/`za`/`ze`/`zu`/`ca` erottuvat kuulokuvassa).
  - **42 napapari-asteikkoa (`designed_scales.md`):** sama konsonanttikehys, järjestelmällinen vokaalivaihtelu (**`a`** = ylä-/positiivinen napa, **`u`** = ala-/negatiivinen napa):
    - 10 yleisintä asteikkoa (`C1aC2e` / `C1uC2e`): `big/small` = `nave/nuve`, `good/bad` = `mabe/mube`, `new/old` = `kage/kuge`, `long/short` = `vake/vuke`, `high/low` = `hane/hune`, `fast/slow` = `gade/gude`, `hot/cold` = `rame/rume`, `strong/weak` = `bale/bule`, `happy/sad` = `dase/duse`, `safe/dangerous` = `tare/ture`.
    - Loput 32 asteikkoa (`C1aC2iC3e` / `C1uC2oC3e`): esim. `wide/narrow` = `ragile/rugole`, `thick/thin` = `bamide/bumode` (muokkausetäisyys = 2 jopa napojen välillä).
  - **Koneellinen erottuvuus:** kaikkien ei-napaparijuurten välinen Levenshtein-etäisyys on todistetusti **≥ 2** (0 törmäystä kaikissa 500 000 parissa).

## 5. Partikkelit (61 kpl)

| koodi | pinta | | koodi | pinta | | koodi | pinta |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `:agent` | `fa` | | `:time` | `ti` | | `~the` | `ja` |
| `:theme` | `fe` | | `:cause` | `sa` | | `~pl` | `su` |
| `:experiencer` | `ke` | | `:condition` | `ve` | | `~pres` | `ca` |
| `:patient` | `pu` | | `:purpose` | `po` | | `~fut` | `ba` |
| `:stimulus` | `si` | | `:concession` | `ze` | | `~every` | `ro` |
| `:recipient` | `ru` | | `:quote` | `li` | | `~no` | `no` |
| `:attribute` | `ta` | | `:name` | `na` | | `~some` | `pi` |
| `:topic` | `to` | | `:that` | `zu` | | `~gen` | `ge` |
| `:instrument` | `mi` | | `:and` | `e` | | `~wh` | `mo` |
| `:companion` | `ko` | | `:of` | `de` | | `~coin` | `zi` |
| `:source` | `da` | | `;` | `ku` | | `~advise` | `di` |
| `:goal` | `gu` | | `@` | `le` | | `~oblig` | `bi` |
| `:location` | `ne` | | `_` | `ma` | | `~able` | `ka` |
| `~so` | `lu` | | `~imp` | `ga` | | `~seen` | `za` |
| `~told` | `te` | | `~inf` | `jo` | | `~assume` | `re` |
| `~lo` | `vi` | | `~hi` | `gi` | | `~max` | `vu` |
| `~state` | `nu` | | `~doer` | `bo` | | `~result` | `pe` |
| `~more` | `zo` | | **`not/M`** | **`ni`** | | **`i/N`** | **`me`** |
| **`you/N`** | **`do`** | | **`we/N`** | **`mu`** | | **`he/N`** | **`lo`** |
| **`she/N`** | **`la`** | | **`it/N`** | **`ki`** | | **`they/N`** | **`pa`** |

Ääntäminen: vokaalit `a e i o u` kuten suomessa; `c` = /ʃ/, `j` = /j/; muut konsonantit kuten suomessa.

## 6. Esimerkki (V3 oma pinta + kaksirivinen glossa)

```text
s1 [za]            gosi  ca     fa    kamuvo   ja    fe    parser-o  gade.
                   HAVE  ~pres  :agt  project  ~the  :thm  parser    fast
s2 [re]            renili  ba    fa    parser-o  gade  fe    bug-o  su.
                   REDUCE  ~fut  :agt  parser    fast  :thm  bug    ~pl
s3 [jo <- s1, s2]  sutoli   ba    lu   fa    le  kamuvo   fe    reliability-o.
                   IMPROVE  ~fut  ~so  :agt  @   project  :thm  reliability
s4 [jo <- s1, s2]  luneti  bi      lu   fa    ritabo  ja    fe    ki.
                   ADOPT   ~oblig  ~so  :agt  team    ~the  :thm  it
s5 [za]            renili  ba    ni   fa    parser-o  gade  fe    bug-o  su.
                   REDUCE  ~fut  not  :agt  parser    fast  :thm  bug    ~pl
```

## 7. Työkalut käsinkirjoitukseen ja opiskeluun

- **Käsinkirjoitetun pinnan tarkistin (sanatason virheilmoitukset ja kirjoitusvirhe-ehdotukset):**
  `python3 designed_surface.py check "gosi ca fa kamuvo ja fe parser-o gade."`
- **Kaksisuuntainen sanakirjahaku (englanti ↔ oma juuri ↔ partikkeli + vastanapa):**
  `python3 designed_surface.py lookup big renili ni`
- **Kaksirivinen glossa lintterissä ja REPL:ssä:**
  `python3 designed_lint.py demo --gloss`, `python3 designed_think.py --view gloss compile ...`, REPL-komento `:gloss`.
