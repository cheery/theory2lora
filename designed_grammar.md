# Suunnitellun kielen viitekielioppi (V1.9, V2.1 ja määritelmät)

Kokoaa kielen `language_experiment3.md`:n kokeista yhdeksi määrittelyksi. Toteutus on `designed_lang.py` (`parse11`, `encode11`, `check11`, `canonical11`, `allowed_next`, `parse_def`, `Dictionary`). Jos tämä dokumentti ja koodi ovat ristiriidassa, koodi on oikeassa ja dokumentti korjataan. Käyttömäärät ovat V1.9:n koulutuskoodeista (`plainspeak/designed_v19/codes.jsonl`, 58 895 viestiä).

Perusversio on **V1.9** (kaikki roolit merkitty). **V2.1** on sen pakattu muoto (§5), joka jäsentyy samaksi rakenteeksi. **Määritelmät** (§7) ovat uusi lisäys (2026-11-23), eikä niitä ole vielä koulutusdatassa.

## 1. Aakkosto

Viesti on jono symboleita. Symboleita on kolmea lajia.

**Lekseemit** kirjoitetaan muodossa `lemma/LUOKKA`, ja luokkia on kolme:

| luokka | merkitys | esimerkki | luettava muoto |
| --- | --- | --- | --- |
| `N` | entiteetin pääsana | `girl/N`, `she/N` | `girl` |
| `V` | tapahtuman verbi | `open/V` | `OPEN` |
| `M` | tarkenne: verbin perässä tapahtuman, substantiivin perässä entiteetin | `old/M`, `not/M` | `+old` |

Sama lemma kahdessa luokassa on kaksi eri symbolia: `her/M` on omistaja, `her/N` henkilö. Lemma on pienaakkosin, ja siinä voi olla välilyönti (vanhoja partikkeliverbejä kuten `give up`; V1.7:stä alkaen `GIVE +up`). Pronominit ovat perusmuodossa, koska rooli kertoo sijan (`him` → `he`).

**Lainaukset** kirjoitetaan muodossa `«teksti»/N`. Lainaus on merkkijono sellaisenaan: erisnimi (`«Mia»`), luku (`«12»`, GSM8K) tai harnessin suureen nimi (`«q1»`). Kirjoittajamalli tuottaa sen muodossa `«` + omat BPE-tokeninsa + `»`. Jäsentimelle lainaus on yksi N-luokan sana. Lainaus luokissa `V` ja `M` on aina määritelty sana (§7).

**Rakennemerkit** ovat kiinteä joukko, joka määritellään kohdassa §4: roolit `:agent` … `:time`, `:of`, `;`, `#1` … `#64`, `?`, `!`, `~coin`, V2.x:ssä `::` sekä määritelmissä `=` ja `$rooli`.

Lisäksi on **kieliopilliset tarkenteet**: M-luokan lekseemejä, joiden lemma alkaa merkillä `~` (`~pl`, `~pres`, `~fut`). Ne ovat tarkenteiden paikalla kuin mikä tahansa M, mutta niiden merkitys on kieliopin määräämä eikä englannin sanan (§4.6).

## 2. Kielioppi (V1.9)

```
message  := [MOOD] event* np*
event    := V M* (ROLE arg)* [";"]
np       := N M* ["~coin" M*] [":of" (np | REF)]      ~coin vaatii vähintään yhden M:n ennen itseään
arg      := np | event | REF
REF      := "#" k                                       1 ≤ k ≤ tähän mennessä kirjoitettujen alkioiden määrä
MOOD     := "?" | "!"
ROLE     := ":agent" | ":experiencer" | ":patient" | ":theme" | ":recipient" | ":stimulus" | ":attribute"
          | ":topic" | ":instrument" | ":companion" | ":source" | ":goal" | ":location" | ":time"
```

Kielioppi ei ole kontekstiton sellaisenaan, koska sulkevat merkit puuttuvat. Jäsennys on silti deterministinen, ja sen määräävät seuraavat säännöt (`parse11`):

1. **Avoimet tapahtumat.** Jäsennin pitää pinoa avoimista tapahtumista. Verbi argumentin paikalla avaa sisäkkäisen tapahtuman, ja verbi ylimmällä tasolla sulkee kaikki ja avaa uuden.
2. **Roolien liitos.** Rooli liitetään sisimpään avoimeen tapahtumaan, joka voi vielä ottaa sen. Yhden tapahtuman roolit ovat kiinteässä järjestyksessä (yllä oleva luettelo) ja kukin enintään kerran. Jos sisin tapahtuma on jo käyttänyt saman tai myöhemmän roolin, se suljetaan implisiittisesti ja kokeillaan seuraavaa. Jos mikään avoin tapahtuma ei voi ottaa roolia, viesti hylätään.
3. **`;`** sulkee sisimmän avoimen tapahtuman. Se kirjoitetaan vain silloin, kun jäsennys ilman sitä muuttuisi (kuin Lojbanin `vau`/`kei`).
4. **Tarkenteet.** M liittyy viimeisimpään entiteettiin, jos sellainen on auki. Muuten se liittyy sisimpään tapahtumaan, kunhan sille ei ole vielä kirjoitettu yhtään roolia. Muussa tapauksessa viesti hylätään.
5. **Irralliset entiteetit.** Substantiivi argumentin ulkopuolella sulkee kaikki tapahtumat. Sen jälkeen ei saa tulla ylimmän tason tapahtumaa, joten irralliset entiteetit ovat viestin lopussa.
6. **Viittaukset.** `#k` on k:s kirjoitettu alkio, kun tapahtumat ja entiteetit lasketaan yhdessä kirjoitusjärjestyksessä alkaen ykkösestä. Modusmerkkiä ei lasketa. Viittaus voi osoittaa mihin tahansa aiempaan entiteettiin. Tapahtumaan se voi osoittaa vain, jos tapahtuma on sisäkkäinen ja jo suljettu: ei ylimmän tason eikä avoimeen tapahtumaan. `:of` ottaa vain entiteetin, eikä entiteetti voi viitata itseensä.

**Kanoninen muoto** (`canonical11`): jokaisella rakenteella on täsmälleen yksi kanoninen viesti, ja `encode11(parse11(x)) == x`.

- Ensimmäinen maininta kirjoitetaan kokonaan ja myöhemmät `#k`:lla.
- Toisen tapahtuman käyttämä tapahtuma kirjoitetaan käyttäjänsä sisään.
- Roolit ovat kiinteässä järjestyksessä.
- `;` kirjoitetaan vain, kun se on pakollinen. Jäsennin hyväksyy ylimääräisetkin.

Esimerkki viittauksesta: ”The king called everyone to help.” → `CALL :agent king :theme everyone :topic HELP :agent #3`. Alkiot ovat 1 = CALL, 2 = king, 3 = everyone, 4 = HELP, joten auttajana on *everyone*.

Esimerkki merkistä `;`: ”Climbing the mountain was hard.” → `BE :theme CLIMB :theme mountain ; :attribute hard`. Ilman `;`:tä `:attribute` liittyisi CLIMB-tapahtumaan, koska se voi vielä ottaa sen.

## 3. Rakenne (mitä jäsennys tuottaa)

```
message    = { mood?: "?" | "!", entities: [entity], events: [event] }
entity     = { id, head, mods: [lemma], coin?: [lemma], of?: entity id }
event      = { id, verb, mods: [lemma], roles: { role: entity id | event id } }
```

Viesti on tapahtumasemantiikkaa (neo-davidsonilaista): jokainen tapahtuma on olio, jonka osallistujat on nimetty rooleilla. Rakenne vastaa funktiokutsua: `HELP :agent i :theme FIND …` ≈ `help(agent=i, theme=find(…))`. Tapahtumat eivät muodosta kehää, ja entiteettien `:of`-ketjut ovat syklittömiä.

## 4. Rakennemerkkien määritelmät

### 4.1 Roolit

Roolit noudattavat proto-roolijakoa (Dowty 1991, V1.2): verbi kertoo osallistujan tarkemman lajin, eikä rooli toista sitä. Kolme vanhaa nimikettä on käytössä vain varanimikkeinä.

| merkki | määritelmä | esimerkki | käyttöjä |
| --- | --- | --- | --- |
| `:agent` | **Proto-agentti**: tapahtuman aiheuttaja, tekijä, kokija tai havaitsija. Myös intransitiivisen verbin subjekti, kun se on toimija (”the trees close in”). | `OPEN :agent girl :theme eye +~pl +her` | 85 231 |
| `:theme` | **Proto-patientti**: se, johon tapahtuma kohdistuu, mikä liikkuu, muuttuu, havaitaan tai mitä tunnetaan. Myös kopulan (`BE`) subjekti ja intransitiivisen verbin ei-toimija subjekti (”the light fades”). | `FADE +~pres :theme light` | 70 245 |
| `:recipient` | Vastaanottaja tai hyötyjä: kenelle annetaan, näytetään, opetetaan. | `TEACH :agent they :recipient she :topic joy friendship` | 2 406 |
| `:attribute` | Ominaisuus, luokka tai tila, joka sanotaan themestä (predikatiivi). Kopulan `BE` toinen paikka. | `BE :theme he :attribute scared` | 18 833 |
| `:topic` | Sisältö tai aihe: mitä sanotaan, ajatellaan, toivotaan tai mistä puhutaan. Usein sisäkkäinen tapahtuma. | `THINK :agent he :topic GET +~pres +lost :agent i` | 14 633 |
| `:instrument` | Väline tai keino, jolla tapahtuma tehdään. | `INVITE :agent she :theme fox :instrument voice +gentle` | 1 316 |
| `:companion` | Seuralainen tai rinnakkainen osallistuja (”with”). | `BE :theme «Anne» :attribute thrilled :companion «Jose»` | 2 163 |
| `:source` | Lähtöpaikka, lähde tai alkuperä (”from”). | `ECHO :agent scream +~pl :source cave` | 1 493 |
| `:goal` | Päämäärä, suunta tai kohdepaikka (”to”, ”into”). GSM8K-moduulissa laskun oikea operandi. | `CREEP +closer :agent they :goal door` | 4 983 |
| `:location` | Paikka, jossa tapahtuma on. | `STAND :agent castle +tall :location hill` | 12 169 |
| `:time` | Aika, jolloin tapahtuma on. | `SWIM +by :agent angelfish +curious :time then` | 10 232 |
| `:experiencer` | *Varanimike:* kokija, kun tapahtumalla on jo `:agent`. | `REMIND :agent step +each :experiencer he :theme smile +her` | 72 |
| `:patient` | *Varanimike:* kohde, kun tapahtumalla on jo `:theme`. | `FILL :patient school +whole :theme voice +~pl +happy` | 1 387 |
| `:stimulus` | *Varanimike:* ärsyke, kun `:theme` on jo käytössä. | `CHANGE :theme room :stimulus flash +sudden` | 442 |

**Tunnetut epätarkkuudet:**

- Prepositioiden tarkka merkitys katoaa: ”between” ja ”under” ovat molemmat `:location`.
- Haiku on käyttänyt `:agent`- ja `:theme`-merkkiä epäjohdonmukaisesti intransitiivisten verbien subjekteille.
- Verbeillä ei ole määriteltyä paikkarakennetta, joten kielioppi ei tiedä, mitä rooleja verbi ottaa (määritellyillä verbeillä tietää, §7).

### 4.2 `:of`, entiteettien välinen suhde

`X :of Y` tarkoittaa, että X on Y:n osa, ominaisuus, omaisuus tai sukulainen (englannin *of* ja genetiivi): `chill :of water`, `smile +his :of sister`. CLUTRR-moduulissa `BE :theme B :attribute R :of A` tarkoittaa ”B on A:n R”. Merkki kirjoitetaan entiteetin tarkenteiden jälkeen, ja sitä on enintään yksi entiteettiä kohden. Suhteen lajia ei eritellä. Käyttöjä 4 451.

### 4.2b `:name`, nimi tai appositio (V1.9n, 2026-11-24)

`X :name «N»` tarkoittaa, että X:n nimi on N (*a girl named Mia* → `girl :name «Mia»`, *her neighbor, Peter* → `neighbor +her :name «Peter»`). Merkki kirjoitetaan tarkenteiden ja `:of`-suhteen jälkeen, ja sitä on enintään yksi entiteettiä kohden. DRS: `X = N`. Ennen tätä nimeäminen oli erillinen lause `BE :theme #k :attribute «N»`, jonka `#k` meni kirjoittajalla usein väärin, ja Haikun datassa 149 nimeä oli irrallaan ilman roolia ja 105 puuttui (`designed_names.py` korjaa nämä englannin perusteella). Identiteettiväite (*She was Lena*) ja *His name was Leo* pysyvät lauseina.

### 4.3 `;`, sulkumerkki

Sulkee sisimmän avoimen tapahtuman. Merkki on puhtaasti rakenteellinen eikä kanna merkitystä. Kanonisessa muodossa sitä käytetään vain, kun se on pakollinen (2 638 käyttöä, noin 4 % viesteistä).

### 4.4 `#k`, viittaus

Sama olio kuin k:s kirjoitettu alkio (§2, sääntö 6). Merkitys on identiteetti: `GIVE :agent she … SMILE :agent #2` tarkoittaa, että sama henkilö antaa ja hymyilee. Viittaus toimii **vain viestin sisällä**. Viestien välillä olioita yhdistetään nimillä (lainaus, harness-moduulien nimisääntö). Yleisin on `#2` (25 828), koska ensimmäisen tapahtuman agentti on toinen alkio.

### 4.4b `@`, viittaus viestien yli (V1.9r, 2026-11-24, ei vielä koulutettu)

`@ N M*` (`@` on oma merkkinsä, N kielen substantiivi) viittaa tarinassa jo esiteltyyn olioon: *girl gave apple to red fox. @fox ate the apple and @girl laughed* → `EAT :agent @ fox :theme @ apple`. Harness pitää **diskurssirekisteriä** (`designed_discourse.py`): jokainen viestin esittelemä olio (ensimmäinen maininta; ei pronomini, ei kvanttori, ei kiellon sisällä esitelty) saa merkinnän päänsä, tarkenteidensa ja nimensä kanssa. `@ N M*` ratkeaa olioihin, joiden pää (tai nimi) on N ja joiden tarkenteisiin M* sisältyy; **täsmälleen yhden** on jäätävä, muuten virhe (ei viittauskohdetta / monitulkintainen: kaksi kettua → `@ fox +red`). Sama nimi (`«Mia»`) on aina sama olio. Pronominit jäävät sanoiksi (ratkaisematon viittaus). Valinta (Henri): luettavat kahvat kielen omilla sanoilla, ei numeroita (`#k`-tyyppiset indeksit menivät kirjoittajalla väärin).

### 4.5 `?` ja `!`, modus

Ensimmäinen symboli. `?` tarkoittaa kysymystä (1 154) ja `!` huudahdusta (2 256). Toteamus on merkitsemätön. Modus koskee koko viestiä. Kysymyssana on tavallinen lekseemi (`secret +~pl +what`, `why`), eikä kysymykselle ole muuttujaa (§8).

### 4.6 Kieliopilliset tarkenteet `~`

| merkki | paikka | merkitys | käyttöjä |
| --- | --- | --- | --- |
| `~pl` | entiteetti | Monikko. Yksikkö on merkitsemätön. | 23 904 |
| `~pres` | tapahtuma | Preesens: tapahtuma on puhehetkellä tai yleisesti tosi. | 7 094 |
| `~fut` | tapahtuma | Futuuri (englannin *will*/*shall*). | 875 |
| (ei merkkiä) | tapahtuma | Mennyt aika (kerrontatarinoiden oletus) tai infiniittinen muoto. | |

**Suora puhe `:quote` (V1.9q, 2026-11-24):** puhe- tai ajatteluverbin lauseargumentti on `:quote`, kun se on suoraa puhetta (englannissa lainausmerkit). `:quote`-argumentin sisällä `i`/`me` = puhetapahtuman `:agent` ja `you` = sen `:recipient` (sisin lainaus ratkaisee). `:topic` on epäsuora puhe, jossa deiksis on kertojan (*the shadows whispered, reminding me that I was …*). Toteutus `designed_drs.quote_links`, muunnin `designed_quotes.py`.

Aikamuoto on suhteessa puhehetkeen, joka on lainatussa puheessa puhujan hetki: `THINK :agent he :topic GET +~pres …` on ”mitä jos eksyn”. Merkit tulevat spaCyn morfologiasta (`designed_annotate.py`).

Modaaliverbit ovat tavallisia tapahtumatarkenteita (`+can` 1 472, `+could` 1 945, `+would` 1 362, `+must` 386, `+should` 181, `+might` 94, `+may` 52), ja ne lisätään ennen muita tarkenteita. Niillä ei ole kieliopillista merkitystä.

### 4.7 Kielto ja sidossanat (tarkenteina, vaikutusala määrittelemätön)

- **Kielto:** `+not` (2 439) ja `+never` (313) tapahtumassa kieltävät tapahtuman. Vaikutusala on koko tapahtuma, eikä kieltoa voi kohdistaa yhteen argumenttiin.
- **Kieltokongruenssi (V1.9q, 2026-11-24):** lause on kielletty, jos sen tapahtumalla on `+not`, `+never` tai `+nowhere` **tai** ydinargumentti (agent, experiencer, patient, theme, stimulus) on kieltävä kvanttori (*no one, nothing, none, nobody*, `+no`). Useampi merkki samassa lauseessa on **yksi** kielto: `RETURN +not :agent none` = kukaan ei palannut (kuten espanjan *nadie no vino*). Koulutusdatan 67 tapauksesta, joissa on sekä `+not` että kieltävä kvanttori, englannissa on kaikissa yksi kielto. Kaksoiskielto sanotaan toisin (*everyone came*). Kieltävä kvanttori muussa roolissa (`:instrument money +no`, *with no money*) ei kiellä lausetta. Toteutus `designed_drs.is_negated`.
- **Sidossanat:** `+and` 8 622, `+but` 4 127, `+as` 3 188, `+when` 1 079, `+if` 949, `+while`, `+once`, `+so`, `+before`, `+or`, `+yet`, `+until`, `+because` ja muut. Sidossana merkitään sille tapahtumalle, jonka se englannissa aloittaa (spaCyn `cc`/`mark`). Se suhteuttaa tapahtuman viestin toiseen tapahtumaan, yleensä edelliseen ylimmän tason tapahtumaan, **mutta kielioppi ei kerro, mihin**. ”A because B” ja ”because B, A” eroavat vain järjestykseltään.

Nämä ovat kielen selvin aukko suhteessa tarkistettavuuteen (§8).

### 4.8 `~coin`, muodostettu nimi

`N M₁…Mₙ ~coin M…`: `~coin` sulkee nimen. Sitä edeltävät tarkenteet ovat nimen osia (kenttä `coin`), ja sitä seuraavat kuvaavat yksilöä. `fruit +yellow +curved ~coin +red` tarkoittaa punaista banaania. Ilman `~coin`-merkkiä sama jono on kirjaimellinen kuvaus (”a red, yellow, curved fruit”). Määritelty substantiivi (§7) purkautuu tähän muotoon.

### 4.9 Lainaus `«…»`

Merkkijono sellaisenaan: nimi, luku tai tunniste, jota ei käännetä. Lainausta ei taivuteta: suomen ”Nancylta” pitäisi kirjoittaa muodossa `«Nancy»`, mutta tätä ei ole vielä opetettu. Harness vertaa lainauksia merkkijonoina. Esiintymiä 8 472.

## 5. Pakattu muoto (V2.0 ja V2.1)

Muoto jäsentyy samaksi rakenteeksi kuin V1.9, ja kumpaankin suuntaan voi muuntaa koneellisesti.

- **Oletuspaikat (V2.0).** Roolimerkitön argumentti täyttää sisimmän avoimen tapahtuman oletuspaikan: `:agent`, jos tapahtumalla ei vielä ole roolia, ja `:theme` heti agentin jälkeen. Kanoninen muoto poistaa jokaisen `:agent`- ja `:theme`-merkin, jonka oletus lukee samoin.
- **`::`** merkitsee irrallisen entiteetin, koska merkitsemätön substantiivi olisi muuten argumentti.
- **Lausekeraja (V2.1).** Merkitsemätön argumentti ei saa tulla suoraan substantiivilausekkeen perään, joten roolimerkki jää siihen rajaksi: `FOLLOW bird :theme king`, mutta `JOIN mia :companion alien`.

Pituudet: V1.7/V1.9 13,6 (V1.9:n koko data fraaseineen 11,7), V2.0 10,8 (V1.6:n päälle) ja V2.1 11,3 symbolia lauseessa (englanniksi 12,1 tokenia). V1.6/V1.9 on luotettavampi luettava muoto (`language_experiment3.md`, jatko 4).

## 6. Tarkistus

- `check11(viesti)` palauttaa virheen tekstin tai `None`. `canonical11` tarkistaa lisäksi minimimuodon.
- `allowed_next(etuliite, lajit)` kertoo, mitkä symbolilajit voivat seurata. Kielioppirajoitettu tulostus perustuu tähän: jokainen etuliite, jonka se hyväksyy, voidaan täydentää kelvolliseksi viestiksi.
- `selftest` sisältää käsin tehdyt tapaukset, hylättävät viestit ja 3 000 satunnaista rakennetta, jotka kiertävät kanonisessa muodossa. Mukana ovat myös satunnaiskävelyt sallittujen symbolien läpi sekä määritelmien tapaukset.
- `Dictionary.check(viesti)` tekee saman tarkistuksen ja lisäksi määriteltyjen sanojen tarkistukset (§7).

## 7. Määritelmät: kieli laajentaa omaa sanastoaan (2026-11-23)

Kielen sisällä voi sanoa ”X tarkoittaa Y”. Määritelmä on oma viestinsä:

```
definition := "=" WORD body
WORD       := «w»/N | «w»/M | «w»/V
body       := N M*                 substantiiville (ei :of)
            | M+                   tarkenteelle
            | event                verbille: yksi ylimmän tason tapahtuma, kaikki muu sen sisällä;
                                   "$rooli" argumentin paikalla = määriteltävän verbin oma argumentti
```

```
= «banana»/N fruit/N yellow/M curved/M
= «soggy»/M wet/M soft/M
= «feed»/V give/V :agent $agent :theme food/N :recipient $theme
```

**Merkitys on deterministinen purku perussanoiksi** (`Dictionary.expand`):

| käyttö | purku |
| --- | --- |
| `EAT :agent she :theme «banana» +red` | `EAT :agent she :theme fruit +yellow +curved ~coin +red` |
| `cake +«soggy»` | `cake +wet +soft` |
| `«FEED» +~pres :agent «Mia» :theme cat` | `GIVE +~pres :agent «Mia» :theme food :recipient cat` |
| `«FEED» :agent «Mia»` | `GIVE :agent «Mia» :theme food` (tyhjä paikka pudottaa roolin) |
| `SEE :agent i :theme «FEED» :agent «Mia» :theme #2` | `SEE :agent i :theme GIVE :agent «Mia» :theme food :recipient #2` |

Säännöt:

- **Määritelty substantiivi on nimi**, ei kuvaus. Se purkautuu `~coin`-muotoon (§4.8), jota nykyiset mallit jo osaavat lukea (V1.8: vakiintunut muodostus 86–88 %). Määritelmä antaa siis `~coin`-nimelle oman sanan. Jos rungossa ei ole tarkenteita, sana on synonyymi.
- **Määritelty tarkenne** korvautuu rungollaan, joko tapahtuman tai entiteetin tarkenteena tai nimen osana.
- **Määritelty verbi on funktio.** Rungon `$rooli`-merkit ovat sen parametrit. Käytetyt `$roolit` ovat verbin **paikat**, joten määritelmä antaa verbille paikkarakenteen. Käyttö muilla rooleilla hylätään (”«feed»/V takes :agent :theme, not :goal”). Täyttämätön paikka pudottaa sen roolin, joka olisi saanut arvon. Rungon tapahtuma ottaa käytön paikan rakenteessa, joten `#k`-viittaukset siihen säilyvät. Rungon omat entiteetit (`food`) ovat uusia olioita jokaisella käytöllä. Rungon tarkenteet tulevat ennen käytön tarkenteita.
- **Määrittely järjestyksessä.** Runko voi käyttää aiempia määritelmiä, ja se tallennetaan valmiiksi purettuna. Sana ei voi esiintyä omassa rungossaan (se on silloin vielä määrittelemätön), joten kehiä ei voi syntyä ja purku päättyy aina yhteen vaiheeseen. Uudelleenmäärittely on virhe.
- **Lainausluokat.** Lainattu V tai M on aina määritelty sana, ja määrittelemätön on virhe. Lainattu N on määritelty sana, jos se on määritelty, ja muuten nimi.
- **Tarkistettavuus säilyy.** Määritelmä jäsentyy samalla jäsentimellä (runko on tavallinen viesti, johon on lisätty `$`-parametrit). Purettu viesti on kelvollinen V1.9-viesti, ja määritelmällä on kanoninen muoto (`encode_def`). `$`-merkki hylätään määritelmän ulkopuolella.
- **Sanakirjamerkintä** (`Dictionary.entry`) sisältää paikat, määritelmän kirjoitettuna ja perussanoin. Määritellylle sanalle ensisijainen tavoite toteutuu: merkityksen voi lukea merkinnästä ilman englantia.

**Mitä tämä yhdistää:**

- `~coin` on nimetön, paikan päällä tehty määritelmä.
- Käsite-BPE:n yhdistetty symboli on määritelmä, jonka runko on usein toistuva jono.
- Verbin paikkarakenne (§8, kohta 2) saadaan määritellyille verbeille ilmaiseksi.
- Ohjelmointimoduulin funktio on määritelty verbi.

Seuraava askel olisi harness-säännöt (esim. CLUTRR:n *mother ∘ mother → grandmother*). Ne vaativat kuitenkin muuttujat ja vaikutusalan (§8, kohta 1), eivät pelkkää purkua.

**Ei vielä:**

- Kielioppirajoitettu tulostus ei tunne merkkejä `=` ja `$`. Ne eivät ole kirjoittajan symbolitaulussa, eivätkä ne ole `STRUCT11`:ssä (lisäys siirtäisi uusien rakennusten symbolinumeroita).
- Määritelmiä ei ole koulutusdatassa, joten malli ei vielä osaa kirjoittaa tai lukea niitä suoraan. Purku tekee niistä silti luettavia jo nyt: harness purkaa ennen kuin kuulija lukee.
- `designed_chat.py` ei vielä pidä sanakirjaa keskustelun ajan.
- Testattava hypoteesi (ei ajettu): kuulija lukee puretut määritellyt substantiivit yhtä hyvin kuin vakiintuneet `~coin`-nimet, ja paremmin kuin tuottavan muodostuksen 51 %, koska sanan ja kuvauksen yhteys on kirjoitettu näkyviin.

## 8. Mitä kielioppi ei vielä kata

Suunnitelma kohtiin 1 ja 3 (vaikutusala, relatiivilauseet, kvanttorit, kysymykset, viittaus viestien yli; yhteinen DRT-semantiikka): `designed_scope_plan.md`.

1. **Vaikutusala.** Kielto, sidossanat ja ehdot ovat tarkenteita, joilla ei ole argumentteja (§4.7). Kvanttorit ja määräisyys ovat sanastoa (`+every`, `+the`). Modus on vain viestin tasolla: upotettu kysymys ja kysymysmuuttuja (who/what) puuttuvat. Puuttuvat myös relatiivilauseet ja vertailu.
2. **Perusverbien paikkarakenne.** Määritellyillä verbeillä se on (§7), perusverbeillä ei. Sen voisi poimia datasta roolitilastoina.
3. **Viittaus viestien yli** (diskurssi). Pronominit ovat sanoja eivätkä viittauksia, ja suoralle puheelle ei ole omaa rakennetta.
4. **Sanasto.** Sanasto on englannin lemmoja. Haikun monisanaiset tarkenteet (`with a soft thud`) ovat yksittäisiä symboleita, ja `:of`-suhteen lajia ei eritellä.

## 9. Ominaisuusasteikot (2026-11-23)

Asteikolliset ominaisuudet kirjoitetaan asteikon **napasanalla** ja **portaalla**: *enormous* = `big ~max`, *cool* = `cold ~lo`. Asteikot ja niiden jäsenet ovat tiedostossa `designed_scales.md`. Tämä luku määrittelee, mitä asteikolla liikkuminen tarkoittaa, englannin sanoista riippumatta.

### 9.1 Merkitys

1. **Asteikko on vertailun ulottuvuus**, jota pitkin olioita (tai tapahtumia) voi järjestää: koko, lämpötila, ikä, arvo, nopeus. Asteikko nimeää mallin käsiteavaruuden suunnan (mitattu: Qwenin keskikerroksilla vastakohdat eroavat johdonmukaisella suunnalla, ja saman asteikon sanat järjestyvät sille, `language_experiment3.md`, vaihe A).
2. **Asema on suhteessa normiin**, joka on kuvattavan olion lajin tavallinen arvo (vertailuluokka): `mouse +big` on iso hiireksi, pienempi kuin `elephant +small`. Normi ei ole kielessä merkitty, vaan se tulee substantiivista.
3. **Kaksi napaa, tasavertaiset.** Asteikolla on kaksi napaa, kumpikin oma sanansa ja kumpikin suunta normista poispäin. Kumpikaan ei ole positiivinen eikä toisen johdos (ei `~opp`). Sanakirja kirjaa parin.
4. **Porras** on etäisyys normista navan suuntaan:

   | porras | merkitys | esimerkki (koko) |
   | --- | --- | --- |
   | `~lo` | vähän navan puolella, lähellä normia | `big ~lo` (*biggish*) |
   | (ei merkkiä) | selvästi navan puolella | `big` |
   | `~hi` | kaukana normista | `big ~hi` (*large, very big*) |
   | `~max` | asteikon ääripää (avoin asteikko) tai päätepiste (suljettu) | `big ~max` (*enormous*) |

   Portaat ovat järjestys, eivät mittoja: `~hi` on aina kauempana kuin perusaste ja `~max` kauempana kuin `~hi`. Malli esittää vahvistuksen erillisenä piirteenä eikä siirtona akselilla (*very hot* ≈ *hot* + [vahvistus]), mikä vastaa porrasta erillisenä merkkinä.
5. **Avoin ja suljettu asteikko** (Kennedy & McNally 2005). *Avoimella* asteikolla ei ole päätepistettä (`big / small`, `hot / cold`, `fast / slow`): `~max` on äärimmäinen. *Suljetulla* asteikolla on päätepiste (`full / empty`, `visible / hidden`): `~max` on päätepiste (*completely full*), ja perusaste voi tarkoittaa jo päätepistettä (*the glass is full*). *Puolisuljetulla* vain toisella navalla on päätepiste (`clean / dirty`: *clean* on päätepiste, *dirty* ei). Asteikon tyyppi kuuluu sen sanakirjamerkintään.
6. **Vertailu** järjestää kaksi oliota asteikolla normista riippumatta: `big ~more :than X` (isompi kuin X, vaikka molemmat olisivat pieniä), `big ~most` (isoin joukosta). Vertailumuodot (*bigger, biggest*) eivät ole omia sanojaan. (Kieliopissa vertailu on toistaiseksi vain tarkenne; `:than` on suunniteltu, ei toteutettu.)
7. **Kielto ei ole vastanapa:** `hot +not` = ei kuumalla puolella (voi olla haalea), `cold` = kylmällä puolella. Malli erottaa nämä (kielto on oma piirteensä, ei siirto akselilla).
8. **Kaikki sanaluokat.** Asteikko kuvaa entiteettiä (adjektiivina) tai tapahtumaa (adverbina, `RUN +fast ~hi`, *ran very quickly*); *quick* ja *quickly* ovat sama napa. Substantiiveilla on oletusasema (*fire* kuuma, *winter* kylmä, *shout* äänekäs; mitattu akseleilta), ja ominaisuus ilmaisee poikkeaman normista tai korostaa sitä.
9. **Monimerkityksisyys erotetaan.** Englannin sana voi kuulua usealle asteikolle; kielessä kukin merkitys on oma asteikkonsa: *old* → `young / aged` (olento) ja `new / old` (esine); *light* → `heavy / light` (paino) tai `bright / dark` (valo); *hard* → `hard / soft` (aine) tai `easy / difficult` (tehtävä). Kuvaannolliset käytöt kuuluvat sille asteikolle, jota ne tarkoittavat (*a cold person* → `kind / cruel`, *a dark mood* → `happy / sad`).

10. **Kokija ja ärsyke** (Henri, 2026-11-24). Tunne- ja kokemusasteikoilla ominaisuus voi kuvata sitä, joka kokee (*interested, scared, bored*), tai sitä, joka herättää kokemuksen (*interesting, scary, boring*). Sama asteikko, eri puoli. Asteikolla on sanakirjassa **oletuspuoli**, ja toinen puoli merkitään kieliopillisella tarkenteella: `~exp` = kokija (*interested* = `interesting ~exp`), `~stim` = ärsyke (*scary* = `scared ~stim`). Merkki kuuluu entiteetille, jota ominaisuus kuvaa, ja sopii DRS:ään suoraan: `interesting(x)` vs. `exp(x, interesting)`.

### 9.2 Mitkä ominaisuudet ovat asteikkoja

- **Asteikollinen:** ottaa vahvistimen ja vertailun (*very big, bigger*). Tunnistetaan datasta (`designed_scales.py`: asteittaiset käytöt ≥ 1 %).
- **Ääripää:** asteikolla, mutta ei ota vahvistinta (*huge, tiny, freezing*: asteittaisia käyttöjä < 0,5 %). Kirjoitetaan `~max`-portaalla.
- **Luokitteleva:** ei asteikolla (värit, materiaalit, lajit: *red, wooden, magic, golden*). Oma sanansa, ei porrasta.
- **Asteikollinen ilman vastakohtaa** (*majestic, mysterious, fierce*). Päätös (Henri): puretaan ydinasteikoiksi, jos purku on hyvä (*majestic* ≈ `big ~hi` + `beautiful`: mallissa *majestic* on akseleilla beautiful +0,19, big +0,16, good +0,11, keskihajonta ~0,08), muuten keksitään vastanapa (uusi asteikko). Purku on hyvä, jos sen vektori osuu mallissa alkuperäisen sanan lähelle (ehdotus: sana purun 5 lähimmän adjektiivin joukossa; tarkistetaan vaiheessa C).

### 9.3 Johdokset: johdinmerkit merkityksen mukaan (suunnitelma, Henri 2026-11-24)

Johdossubstantiivit (noin 8 % substantiivikäytöistä) kirjoitetaan kantasanalla ja johdinmerkillä, joka on nimetty merkityksen eikä englannin päätteen mukaan, jottei kieli sitoudu englannin morfologiaan:

| merkki | merkitys | esimerkit |
| --- | --- | --- |
| `~state` | ominaisuus tai tila oliona (asteikon navasta) | *happiness* = `happy ~state`, *darkness* = `dark ~state`, *kindness* = `kind ~state` |
| `~doer` | se, joka tekee (tavallisesti, ammatikseen) | *teacher* = `TEACH ~doer`, *explorer* = `EXPLORE ~doer`, *baker* = `BAKE ~doer` |
| `~result` | teon tulos tai tuote | *painting* = `PAINT ~result`, *creation* = `CREATE ~result` |
| (ei merkkiä) | teko itse: tapahtuma argumenttina | *her smile* = `SMILE :agent she`, *a shout* = `SHOUT` (mallissa verbi ja tekosubstantiivi ovat lähes sama piste) |

Merkit purkautuvat deterministisesti (`~doer` = `person :that V ~hab :agent #1`, `designed_scope_plan.md` §3.4), joten tarkistettavuus säilyy. Toteutus kielioppiin ja dataan myöhemmin, kohdan 3 (relatiivilauseet) jälkeen.

### 9.4 Kuinka monta asteikkoa

Mallissa asteikot ovat enimmäkseen toisistaan riippumattomia suuntia (83 asteikkoa ≈ 43 efektiivistä ulottuvuutta), joten niitä ei voi johtaa muutamasta yleisestä tekijästä (Osgoodin arvo, voima, aktiivisuus näkyvät, mutta selittävät vain 17 %). Ihmiskielissä pienin adjektiiviluokka kattaa koon, iän, arvon ja värin (Dixon 1977; igbossa noin neljä paria). Kielessä on siksi noin 40 **ydinasteikkoa** Dixonin tyyppien mukaan (`designed_scales.md`), ja muut ominaisuudet ovat niiden yhdistelmiä (määritelmät, §7) tai luokittelevia sanoja.

## 10. Tiedon lähde ja varmuus (suunnitelma, 2026-11-25)

Henrin valinta (2026-11-25): ajattelun selkeys vaatii, että väitteestä näkyy, mistä tieto on peräisin ja kuinka varma se on. Suunnittelu Clauden; ei vielä toteutettu eikä datassa. Tarinoissa merkkejä on vähän (~4 % lauseista: epävarmuus 1,6 %, päätelty 1,0 %, kuultu, varma, nähty ja uskottu kukin 0,3 %), joten data tulee argumentti- ja selitysteksteistä.

### 10.1 Kaksi erillistä ulottuvuutta

1. **Lähde** (evidentiaali), kieliopillinen merkki väitteen tapahtumassa:

   | merkki | pinta | merkitys | englanniksi (esim.) |
   | --- | --- | --- | --- |
   | (ei merkkiä) | | haltija esittää tosiasiana (kerronnan oletus) | |
   | `~seen` | `za` | haltija havaitsi itse | *saw that, I watched* |
   | `~told` | `te` | haltija kuuli toiselta; kertoja `:source`-roolissa, jos tiedetään | *heard that, according to, it was said, legend says* |
   | `~inf` | `jo` | haltija päätteli; perusteet `:cause`-roolissa, jos sanotaan | *must have, so it must, realized from* |
   | `~assume` | `re` | haltija olettaa tai uskoo ilman perusteita | *I think, probably assumed, supposed* |

   Pinnan partikkelit muistuttavat Lojbanin evidentiaaleja (*za'a* havaitsen, *ti'e* kuulen, *ja'o* päättelen).

2. **Varmuus**, asteikko `likely / unlikely` (molemmat navat omia sanojaan, portaat `~lo ~hi ~max`, §9): todennäköisyys, että väite on tosi. Ei kieltoa: `+unlikely` = luultavasti ei, `+not` = ei.

   | englanniksi | kielessä |
   | --- | --- |
   | *maybe, perhaps, might, may (epist.)* | `+likely ~lo` |
   | *probably* | `+likely` |
   | *must (epist.), surely* | `+likely ~hi` (ja usein `~inf`) |
   | *certainly, definitely, of course* | `+likely ~max` |
   | *probably not, doubt that* | `+unlikely` |

   Modaaliverbit menettävät nykyisen merkityksettömän tarkennerooliinsa (§4.6): episteeminen *must/might/may* → varmuus, **deonttinen** *must/should* (velvollisuus) erikseen (oma merkki myöhemmin, esim. `~oblig`). Englannin *must* on näiden kahden sauma (*he must be home* vs. *you must go*), ja kieli erottaa ne.

### 10.2 Haltija: kenen tieto

Merkit ovat suhteessa **sisimpään haltijaan**: ylimmällä tasolla kertoja, `:quote`-argumentissa lainattu puhuja (kuten deiksis, §4.6), kognitioverbin (`THINK, BELIEVE, KNOW, SEE, HEAR`) `:topic`-argumentissa verbin agentti. Esim. *Mia thought the bridge was probably broken* → `THINK :agent «Mia» :topic BE ~assume +likely :theme bridge :attribute broken`: Mia olettaa, ei kertoja.

### 10.3 Merkitys päättelylle (DRS, tarkistin)

- Tosiasia = merkitsemätön tai `~seen`, varmuus vähintään perusaste. Vain tosiasiat voivat olla ristiriidassa keskenään (selkeyden testi).
- `~told`, `~assume` ja `+likely ~lo` ovat **tietoa jonkun uskomuksesta**, eivät maailmasta: kerrotun ja havaitun ristiriita on kertomuksen sisältöä (huhu osoittautuu vääräksi), ei ajatuksen vika.
- `~inf` ilman `:cause`-perusteita on tarkistimelle huomautus (päätelmä ilman perusteita), ei virhe.

### 10.4 Toteutus (myöhemmin)

1. Muunnin englannin vihjeistä (sanalista + spaCy, Haiku tarkistaa monitulkintaiset: *must*, *may*, *saw that*). 2. Argumentti- ja selitystekstien otos (`language_experiment3.md`, kohta 3), jossa merkkejä on runsaasti. 3. Tarkistimeen tosiasian ehto. 4. Saumatestiin uusi sauma: "tietääkö kertoja vai joku muu, ja kuinka varmasti".

## 11. V1.11: yleistys, luokka, modaalisuus, johtopäätös, käsky (2026-11-25)

Argumentti-, selitys-, suunnitelma- ja prosessitekstien puutteista (`language_experiment3.md`). Muunnin `designed_v111.py` (V1.10-koodi + englannin spaCy-jäsennys; muutos rakenteeseen ja uudelleenkoodaus, kanoninen muoto säilyy). Clauden valinnat.

| merkki | paikka | merkitys | pinta | englanniksi |
| --- | --- | --- | --- | --- |
| `~gen` | olio | Laji eikä yksilö: väite koskee lajia yleisesti. | `ge` | *a plant, plants, water* preesensin subjektina |
| `~gen` attribuutissa | olio | Luokkaan kuuluminen: `BE :theme bear ~gen :attribute animal ~gen` = karhut ovat eläimiä (laji lajin sisällä). | `ge` | *A bear is (a kind of) an animal* |
| `~advise` | tapahtuma | Suositeltu (deonttinen, heikko). | `di` | *should, ought* |
| `~oblig` | tapahtuma | Vaadittu (deonttinen, vahva). | `bi` | *must* (velvoite) |
| `~able` | tapahtuma | Kyky tai yleinen mahdollisuus. | `ka` | *can* |
| `likely ~lo` | tapahtuma | Mahdollinen (episteeminen varmuus, §10). | `likely-e vi` | *might, may* |
| `~inf likely ~hi` | tapahtuma | Päätelty, todennäköinen. | `jo likely-e gi` | *must have, must be* (päätelmä) |
| `~so` | tapahtuma (viestin pääl.) | Johtopäätös: viesti seuraa edeltävistä viesteistä (premisseistä). | `lu` | *So, Therefore, Thus* |
| `~imp` | tapahtuma (viestin pääl.) | Käsky tai ohje kuulijalle. | `ga` | *Clean the walls.* |

Säilyy toistaiseksi: *could, would* (mennyt kyky / ehto / kohteliaisuus erottelematta), *need to / have to* (verbeinä). Ei vielä: tuntemattomien sanojen hallittu lainaus (vaatii kirjoittajaan kopiointimekanismin), viestien välinen perustelu (*because* viestin alussa), keino (*by …ing*), lähde-evidentiaalien muunnin (§10; merkit ja pinnan partikkelit valmiina).

## 12. V1.12: lainasanat (2026-11-25)

Sana, jolle sanastossa ei ole symbolia, **kopioidaan** englannista lainaukseksi luokkansa kanssa: `«nutrient»/N`, `«scrub»/V`, `«stain-resistant»/M`. Aiemmin kirjoittaja korvasi tuntemattoman sanan lähimmällä tutulla symbolilla, mikä muutti merkitystä huomaamatta (*nutrients* → `nut`, *larvae* → `mother`); lainaus näyttää, että sana on vieras, eikä teeskentele tuttua merkitystä.

- **Nimi vai lainasana:** iso alkukirjain = nimi (yksilö, sama olio kaikkialla, `designed_lang.is_name`); pieni = lainattu yleissana (laji, rekisteri käsittelee kuten muut substantiivit, `@ «trampoline»` sallittu).
- **Kirjoittaja:** lainaus avataan luokan omalla merkillä (`«` substantiiville, `«V`, `«M`), sitten mallin omat BPE-tokenit, sulkeutuu `»`. Kielioppimaski ja purku tietävät luokan.
- **Pinta:** `«scrub»-i`, `«vinyl»-e`, `«nutrient»-o`; nimet ennallaan (`Mia`, `«Mr. Brown»`).
- **Data:** sisältölekseemi, jolla on koulutusdatassa alle 5 käyttöä, kirjoitetaan lainauksena (3 297 lekseemiä, 9 375 tokenia, `designed_v112.py`). Suljettujen luokkien kielioppisanoja ei lainata.
- **Myöhemmin (V2.0):** lainasana on ehdokas määritelmälle (`= «nutrient»/N substance +food …`), jolloin siitä tulee kielen oma sana.
