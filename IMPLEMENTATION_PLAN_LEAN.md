# Implementacijski plan — jedan worker po inkrementu

**Status:** revidiran i odobren plan prvog Lean eksperimenta, 01. 12. 2026. Eksperimentalna grana: `experiment/lean-workstreams`. Referentni AIDF: `main@7c11d3a` prema analizi implementacijskog agenta. Prije početka potvrditi pin, stvarne mehanizme i postojeću review politiku u repozitoriju. O spajanju u main, daljnjim eksperimentima, migraciji i broju buduće verzije odlučuje direktor nakon rezultata. Ovaj dokument ne predstavlja dokaz izvršene implementacije.

[Izvorni Lean prijedlog](https://salt.md/p/058f9db2fa970a8aa06763786fe588c1) · [AIDF Overview](https://salt.md/p/499d134479823ef96905e414d382ae93) · [Execution 2.0](https://salt.md/p/747a6752e32c71db4cdc9d7ae5dd55dd) · [Planning 2.0](https://salt.md/p/f894621a6e85d0c0b84f19cc7ed8fe6a) · [Agents & Skills 2.0](https://salt.md/p/7ac680501f02677b97184ccf05d3199c) · [Review & Validation 2.0](https://salt.md/p/3b2fdefd14980b8b2be95f2a78c89a9d).

## 1. Cilj i granice prvog eksperimenta

Primarno pitanje: donosi li jedan worker s trajnom Pi sesijom za cijeli povezani inkrement manju potrošnju tokena i/ili kraće ukupno vrijeme do prihvata od referentnog task-oriented workflowa? Očuvati funkcionalnu kvalitetu, postojeće sigurnosne i projektne gateove te pouzdanost nastavka rada.

Taskovi ostaju jedinice planiranja, evidencije napretka i checkpointa, ali više nisu granice novih worker sesija, worktreeova ili zasebnih handovera. Jedan worker izvršava više povezanih taskova, uključujući bazu, API i UI kada pripadaju istoj funkcionalnosti.

**Prvi eksperiment obuhvaća isključivo:**

- Jednog implementacijskog workera po inkrementu, jednu dodjelu i worktree, nativni Pi session reuse i recovery.
- Context brief u postojećem execution packageu, checkpointove po taskovima, Salt status Implemented i pouzdanu sinkronizaciju.
- Integraciju s postojećim završnim reviewom, fixovima, validacijom i acceptanceom.
- Tehnički smoke test i usporedni pilot uz zabilježene metrike.

Prema analizi implementacijskog agenta, referentni pin već ima jedan završni neovisni review, zadani dokaz pada i prolaza ciljanog testa za reproducibilne bugove te ograničenje od jedne konzultacije s reviewerom po tasku. Potvrditi stvarni ugovor u kodu prije rada. **Istu postojeću review politiku primijeniti u oba kraka prvog pilota.** Jedan završni review nije novost Lean moda; ne pripisivati mu novu uštedu. Ne širiti dopuštene dokaze, mijenjati kriterije zatvaranja nalaza ili uklanjati postojeći limit konzultacija u prvom eksperimentu. Prilagoditi samo routing ispravaka na istog workera i evidenciju statusa, bez promjene semantike reviewa.

Selektivna paralelizacija i novi način dokazivanja ispravaka odobreni su kao naknadni smjer, ali **nisu dio scopea, tehničke spremnosti niti acceptance kriterija prvog pilota**. Ne implementirati drugi Lean worker prije provjere single-worker pristupa. Postojeći paralelni mehanizmi drugih modova ostaju nepromijenjeni.

Zadržati postojeće modele i reasoning, Pi harness, AI orkestrator, postojeće helpere i Skills. Ne redizajnirati Direct/Standalone, ne uvoditi advisor, automatski model escalation, novi scheduler, context manager, telemetry servis, reconciliation engine, distribuirane transakcije, dodatne runtime instrukcije ili novi execution adapter. Core ostaje stack- i harness-agnostic; osobni pilot koristi Pi i OpenAI. Ne mijenjati aktivne pakete ni kanonski AIDF 2.0.

## 2. Ciljani tijek prvog pilota

```mermaid
flowchart TD
 D["Director: cilj i odobrena ograničenja"] --> P["Planner: postojeći plan + context brief"]
 P --> A{"Director approval"}
 A -->|Approved| W["Jedan worker: isti worktree i Pi sesija"]
 W --> T["Task checkpoint: commit + Implemented"]
 T -->|Sljedeći povezani task| W
 T -->|Svi taskovi implementirani| I["Integracija kandidata"]
 I --> R["Postojeći završni review"]
 R -->|Blocking findings| F["Izvorni worker: fix prema postojećoj review politici"]
 F --> V["Postojeća provjera dokaza i finalni gateovi"]
 R -->|Approved| V
 V -->|Neriješeno| B["Postojeći fix / konsultacija / blocker postupak"]
 B -->|Nastavak prema postojećim pravilima| F
 V -->|Sve obvezno zadovoljeno| M["Propisani acceptance"]
 M --> C["Taskovi Done; Salt sync i closeout"]
```

Dijagram ne uvodi novi review protokol ni novu neovisnu validacijsku AI ulogu. Kod neslaganja s pojednostavljenim prikazom prednost ima potvrđena postojeća review politika referentnog pina.

1. Orkestrator predaje cilj, odobrena ograničenja i reference. Planner istražuje relevantni Salt, arhitekturu, kod i skillove, izrađuje postojeći plan, context brief, kriterije, granice izmjena, redoslijed i ovisnosti taskova te najmanji potreban skup provjera. Direktor odobrava plan.
2. Orkestrator evidentira početak prema projektnom protokolu. Jedan worker preuzima cijelu implementaciju i zadržava ownership kroz sve povezane taskove i fixove. Jedna logička sesija i worktree; native compaction i recovery dopušteni su bez gubitka rada ili stvaranja drugog aktivnog writera.
3. Worker donosi tehničke odluke unutar odobrenog ugovora, implementira, testira zaokruženo ponašanje i debugira. Po dovršetku taska sprema checkpoint s commitom, relevantnim dokazima i sljedećim korakom. Task postaje Implemented, a worker može nastaviti povezani task u istom checkoutu bez novog checkouta, predaje ili integracije. Promjene odobrenog scopea/ugovora zahtijevaju postojeći postupak odobrenja prije zahvaćenih izmjena.
4. Po dovršetku cjeline orkestrator integrira kandidata i pokreće postojeći završni review. Izvorni worker ispravlja nalaze u svojoj sesiji kad je dostupna. Primjenjuju se isti kriteriji, dokazivanje i pravila konzultacija kao na baselineu. Pogođeni task pri početku fixa prelazi u Active, nakon dovršenog fixa ponovno u Implemented.
5. Final validation i acceptance dio su postojeće closeout procedure: provjera svih obveznih dokaza, aktualnog integriranog kandidata, stvarnog prolaza obveznih provjera i projektnih odobrenja. Koristiti valjane postojeće dokaze, ponoviti samo preostale/pogođene provjere prema postojećim pravilima. Nije novi AI code review niti dodatni agent. Neriješeni nalazi blokiraju prihvat.
6. Nakon propisanog acceptancea taskovi prelaze u Done; izvršiti Salt/AIDF sync i sigurno zatvaranje. Ne čistiti nedovršeni ili blokirani paket.

## 3. Model profili i kontrola eksperimenta

Ciljni profili šireg Lean prijedloga ostaju:

| Uloga | Model ID | Reasoning |
| --- | --- | --- |
| Increment planner | gpt-6.2-astra | high |
| Standard worker | gpt-6.2-sol | medium |
| Complex worker | gpt-6.2-sol | high |
| Independent reviewer | gpt-6.2-sol | high |
| Critical architecture/security reviewer | gpt-6.2-astra | high |

Luna (`gpt-6-luna`, high) je ciljni Direct profil i kandidat za zasebnu evaluaciju implementacije nakon prvog eksperimenta. Luna Max samo ako je stvarno dostupan. Terra nije obvezni profil. Nema promjena Direct/Standalone modela u ovom scopeu.

**Ova tablica nije zahtjev za promjenu modela prvog pilota.** Očitati i zapisati stvarne modele, effort, mode, provider, Pi verziju i relevantnu konfiguraciju po ulozi iz referentne instalacije. Baseline i Lean koriste iste potvrđene postavke, uključujući orkestrator. Ako se referentni profili razlikuju od ciljne tablice, zadržati referentne profile u oba kraka. Ne uvoditi istodobno promjenu modela i ownershipa. Ako različita worker konfiguracija po tasku onemogućuje jednaku usporedbu s jednim workerom, odabrati reprezentativni inkrement s usporedivim profilom ili evidentirati odstupanje kao ograničenje; ne zaključivati uzročnost iz različitih modela.

Provjeriti stvarne ID-eve i effort mapping pomoću instaliranog Pi-ja (`pi --list-models`, `pi --help` i lokalna konfiguracija). Zapisati stvarno korišteni model/effort, ne samo željeni alias. Nema tihog fallbacka. Zadržati projektne overrideove i kanonsko generiranje native profila; ne hardkodirati OpenAI ID-eve u core.

## 4. Odgovornosti i orkestracija

U prvom eksperimentu zadržati postojeći AI orkestrator i postojeće helpere. Prilagoditi njihovo korištenje ownershipu na razini cijelog inkrementa, bez općeg redizajna orkestracije.

| Odgovornost | Izvršitelj |
| --- | --- |
| Plan, relevantni kontekst, tehnički ugovori, ovisnosti i test budget | Planner |
| Odobravanje scopea/plana i prihvat prema projektu | Director |
| Izbor sljedećeg taska, status, snapshot i checkpoint | Postojeći helperi; orkestrator koordinira |
| Pokretanje, nastavak, compaction i zaustavljanje sesije | Postojeći nativni Pi/pi-subagents mehanizmi; orkestrator koordinira |
| Implementacija, tehničke odluke unutar ugovora, testiranje, debugging i fix | Worker |
| Završni neovisni review i zatvaranje nalaza | Postojeći review protokol; bez promjene kriterija |
| Git integracija, ownership, Salt sync, validation evidence i closeout | Postojeći helperi i orkestrator |
| Promjena tehničkog plana / nerješivi problem ugovora | Planner, uz Director approval kada se mijenja odobreni scope |

Tek u zasebnom kasnijem eksperimentu prebacivati preostale mehaničke odgovornosti LLM orkestratora na skripte. Ne uvoditi puni scheduler, dodatni runtime sloj niti novog validacijskog agenta.

## 5. Context brief i Pi session lifecycle

Planer ostaje odgovoran za prijenos korisnog inicijalnog konteksta u postojeći execution package: relevantni zahtjevi i odluke, odgovornosti postojećih sustava, potvrđeni file/symbol entrypoints, reusable komponente, konkretni zajednički ugovori i rizici, relevantni skillovi i test budget. Zadržati postojeći plan/context brief i istu planning politiku u oba kraka; ne duplicirati cijeli plan ili dokumentaciju. Worker ima pristup aktualnom kodu i ciljano istražuje nedostajuće informacije. Reviewer dobiva postojeći review input prema referentnom protokolu, bez dodatnog obveznog worker transkripta.

Jedna logička implementacijska sesija ostaje vezana uz inkrement kroz taskove i fixove. Koristiti nativno nastavljanje iste sesije bez novog handovera za svaki task.

- Koristiti postojeći Pi context window/compaction mehanizam. Pri compactionu ili približavanju limitu postojeći checkpoint omogućuje rekonstrukciju odobrene revision plana, aktualnog taska, dovršenih taskova, odluka/ugovora, relevantnog diffa, dokaza, nedovršenog rada i sljedećeg koraka.
- Nakon compactiona/resumea provjeriti aktualnu reviziju plana, stanje i Git; ne ponavljati dovršeni task. Session reuse nije jamstvo token uštede: veći kontekst i cache uvjeti mogu povećati input.
- Ako sesija postane neupotrebljiva ili je izgubljena, sačuvati checkout i checkpoint, potvrditi da je stari writer zaustavljen, zatim nastaviti istu dodjelu u zamjenskoj sesiji. Očuvati necommitirani rad i jednog aktivnog writera; nema automatske model escalation.
- Sačuvati postojeće globalne/projektne skillove, uključujući postojeću Ponytail skill-only politiku za planner/worker. Ne mijenjati skillove kao zasebnu optimizaciju u ovom pilotu.

## 6. Review politika prvog pilota

Preflight potvrđuje točnu review politiku na referentnom pinu i njezine obvezne gateove. Ako kod odstupa od opisa implementacijskog agenta, zabilježiti razliku; oba kraka koriste potvrđenu postojeću politiku, a ne novu interpretaciju.

Zadržati jedan postojeći završni review integriranog kandidata, postojeće kriterije blokirajućih nalaza, postojeća pravila dokazivanja ispravka i postojeći limit/pravila konzultacija. Za reproducibilni bug koristiti ciljani pad testa prije i prolaz nakon ispravka prema referentnom protokolu. Za proceduralni nalaz vrijedi odgovarajući postojeći dokaz. Ne dodavati obvezni ponovni review ako ga referentni protokol ne traži, ali ne uklanjati njegove postojeće obvezne provjere. Ne mijenjati postojeću review semantiku zbog prikladnosti Lean implementacije.

Jedina potrebna prilagodba je da se ispravak usmjeri na izvornog vlasnika cijelog inkrementa, uz očuvanje finding ID-a, task veze, aktualnog kandidata i statusa. Existing review i njegovi dokazi ostaju vezani uz stvarne Git snapshotove; ne tvrditi da je reviewer pregledao noviji commit ako nije. Final validation provjerava postojeće dokaze i gateove, ne radi novi semantički review.

Odobrena buduća promjena review politike detaljno je opisana u odjeljku 11. Ne implementirati je prije prvog pilota. Time prvi pilot izolira promjenu organizacije workera od promjene kriterija reviewa.

## 7. Salt status Implemented

Uvesti jedan novi status taska `Implemented` (predloženi stabilni option ID: `implemented`) u odobrenoj izoliranoj/testnoj projektnoj Salt Tasks shemi gdje se uvodi Lean. Postojeće sheme provjerene 01. 12. 2026.: [Gangsters Tasks](https://salt.md/p/052bca0579946f377f4e688a70fbd17e) ima Planned/Active/Done, [QBranch Tasks](https://salt.md/p/59c1387791a4025d485e0deb7be1ed08) dodatno Cancelled. Ne brisati/mijenjati ID-eve postojećih opcija niti semantiku aktivnih paketa.

| Status | Semantika u Lean modu |
| --- | --- |
| Planned | Task nije započet. |
| Active | Worker radi na tasku ili njegovu popravku. |
| Implemented | Implementacija taska završena, checkpoint evidentiran; još nije konačno prihvaćena kroz obvezne gateove inkrementa. |
| Done | Task prihvaćen nakon relevantnog reviewa, zatvaranja blokera, obvezne validacije i propisanog acceptancea. |
| Cancelled | Postojeći projektni status gdje postoji; bez promjene semantike. |

```mermaid
flowchart LR
 P["Planned"] --> A["Active"]
 A --> I["Implemented"]
 I -->|Pogođeni task treba fix| A
 I -->|Inkrement prihvaćen| D["Done"]
```

Implemented ne blokira sljedeći ovisni task unutar istog worktreea kad je stvarni preduvjet dostupan. Pri početku fixa samo pogođeni task vraća se u Active; ostali ostaju Implemented. Nakon ispravka pogođeni task ponovno postaje Implemented. Neriješeni blocker ostaje vidljiv u postojećem blocker/evidence polju i lokalnom stanju. Nema novih Salt statusa Review, Fix Required, Testing ili Validated.

Na checkpointu sinkronizirati status i Git commit prema projektnom protokolu. Completed At i konačni accepted/Done zapis nastaju tek nakon acceptancea. Provjeriti da rollupi, boardovi, filteri, dependencies i automatizacije ne tretiraju Implemented kao Done ili Active. Legacy paketi zadržavaju staru semantiku. Prije promjene stvarnih projektnih baza provjeriti workspace pravila i ovlasti; ako shema nema Implemented, preflight prijavljuje potrebu za odobrenom migracijom umjesto tihog zapisivanja Done. Produkcijske baze ne mijenjati za pilot bez zasebno odobrenog opsega.

## 8. Pouzdan checkpoint, resume i Salt sinkronizacija

Git je autoritativan za stvarno stanje implementiranog koda, lokalni AIDF execution state za tijek izvršenja i checkpointove, Salt za evidenciju i prikaz napretka prema projektnom protokolu. Git commit, lokalni zapis i remote sync nisu jedna atomska operacija. Ne pretpostavljati da su svi koraci uspjeli samo zato što je jedan uspio.

Proširiti postojeće checkpoint/resume/sync mehanizme samo koliko je potrebno za sljedeća svojstva:

- Nakon prekida prepoznati već dovršeni Git checkpoint i njegov task/inkrement, uskladiti lokalno stanje i provjeriti stvarno stanje Salta. Ne ponoviti implementaciju, commit, task prijelaz ili merge koji je već uspješno izvršen.
- Ako je Salt prihvatio zapis, a proces pao prije lokalne potvrde, resume prepoznaje izvršenu sinkronizaciju i nastavlja točno jednom na sljedeći potreban korak.
- Ako je Salt privremeno nedostupan, lokalno stanje čuva dovršeni checkpoint i jasno označava što čeka sinkronizaciju. Korisni Git rad i lokalne izmjene ostaju sačuvani. Postupak nastavka poštuje postojeće obvezne approval/closeout gateove; nema lažnog statusa uspješne sinkronizacije.
- Zakašnjeli ili ponovljeni stari sync ne smije pregaziti noviji status. Primjer: task je nakon checkpointa bio Implemented, zatim je pri početku fixa postao Active; stari zahtjev za Implemented ne smije ga vratiti u zastarjelo stanje. Prije ponovnog slanja uskladiti aktualni checkpoint/status, odbaciti superseded promjenu i sinkronizirati aktualno stanje prema postojećem protokolu. Ako je stvarni remote status konfliktan i ne može se sigurno razriješiti, prijaviti blocker umjesto slijepog overwritea.
- Ponovljena naredba/resume idempotentna je za efekt koji je već izvršen. Nema paralelnih writera, dvostrukih Salt zapisa ili gubitka necommitiranih izmjena.

Ne propisivati novi reconciliation engine, distribuiranu transakciju, novi state store ili dodatni servis. Implementacijski agent utvrđuje najjednostavniji način ostvarivanja ovih provjerljivih svojstava s postojećim helperima i Salt mogućnostima. Ako stvarni protokol ne može pouzdano razlikovati već izvršenu ili zastarjelu operaciju, prijaviti konkretno ograničenje prije prihvata.

**Obvezni recovery acceptance:** uključiti prekid nakon stvarnog commita i uspješnog Salt upisa, prije lokalne potvrde; prepoznati checkpoint i nastaviti bez duplikacije. Pokriti i prolaznu nedostupnost Salta te odgođeni Implemented sync nakon povratka taska u Active. Koristiti postojeće fixturee za determinističke scenarije; jedan live Pi prekid dovoljan je za prvi tehnički pilot.

## 9. Redoslijed implementacije — samo prvi eksperiment

Prije izmjena provjeriti referentni Git commit, stvarni AIDF layout, postojeće config/manifest/state ugovore, Pi/pi-subagents capability, helper naredbe i Salt integraciju. Koristiti postojeće strukture; bez izmišljanja putanja prije inventure.

| Korak | Promjena i mjesto u repozitoriju | Dokaz dovršenosti |
| --- | --- | --- |
| 0. Baseline i preflight | Potvrditi main@7c11d3a ili dokumentirati stvarni referentni pin, postojeći workflow i review/consultation politiku, Pi verziju, modele/effort, session/resume/compaction, Salt sheme, logove i validation naredbe. Odabrati pilot i zabilježiti dostupne metrike. | Reproducibilne referentne postavke, ista review politika i modeli za oba kraka, poznati helperi/ovlasti; nedostupni podaci označeni. |
| 1. Izbor načina rada | Eksplicitan odabir Lean izvedbe u postojećoj projektnoj konfiguraciji/manifestu; pin moda i verzije u stanju. Uskladiti planning/execution skill samo za jednu dodjelu kroz povezane taskove, uz postojeći plan/context brief. | Postojeći projekti i pripremljeni paketi nastavljaju sadašnji tijek; novi Lean paket daje jednu dodjelu. |
| 2. Vlasništvo, radni prostor i status | Rezervaciju, ovlast pisanja, sesiju i worktree vezati uz cijeli inkrement; task zadržava ID, kriterije i dokaz. Prilagoditi postojeći Salt sync i odobrenu pilot shemu za Implemented; sačuvati legacy mapping. | Isti worker završava dva ili više povezanih taskova u istom checkoutu/sesiji; drugi koristi izmjene prvoga. Checkpoint daje Implemented, bez novog checkouta, handovera ili integracije; stari paket nije promijenjen. |
| 3. Checkpoint, compaction, resume i sync | Koristiti postojeći Git/state/Salt protokol uz recovery svojstva iz odjeljka 8. Nativni Pi nastavak; pri izgubljenoj sesiji potvrditi prestanak starog writera i sačuvati checkout. | Prekid između taskova i tijekom nezavršenog taska; native continuation/recovery i rekonstruirani kontekst, bez izgubljenog rada. Dodatni fixturei: pad između Salt upisa i lokalne potvrde, privremeno nedostupan Salt i zastarjeli Implemented sync nakon Active. Nastavak točno jednom. |
| 4. Integracija, postojeći review i fixovi | Prilagoditi postojeće integracijske/review helpere da routing svih nalaza vodi istom workeru uz postojeću politiku. Zadržati kriterije, dokazivanje, limit konzultacija, validaciju, change/approval i cleanup. | Jedan integrirani kandidat, jedan stvarni review nalaz, izvorni worker ga ispravi prema potvrđenom postojećem protokolu; Active → Implemented; svi obvezni gateovi i acceptance → Done. Ne zahtijevati novu review politiku. |
| 5. Prvi pilot i mjerenje | Postojeći CLI/Git fixturei, jedan stvarni Pi pokus u izoliranom projektu, usporedni baseline/Lean pokušaji s istim review pravilima i modelima. Prikupljati postojeće usage/log podatke bez telemetry servisa. | Tehnički smoke uspješan; zabilježeni end-to-end rezultati, tokeni/cache/pozivi gdje dostupni, kvaliteta, trošak, vrijeme i neuspješni pokušaji. Direktor odlučuje ima li smisla nastaviti. |

Koraci 0–5 su cijeli obvezni scope prvog eksperimenta. Nema implementacije paralelnih Lean workstreamova, review optimizacije, novih model profila ni zamjene AI orkestratora kao preduvjeta prvog pilota.

## 10. Validacija i odluka o pilotu

### Tehnička spremnost

Koristiti postojeće CLI/Git fixturee i jedan stvarni Pi pokus u izoliranom projektu. Uobičajena projektna pravila testiranja ostaju. Prednost imaju testovi ponašanja kroz javni ulaz, integracijski testovi za stvarne granice i obvezne provjere. Novi E2E testovi zadano su isključeni osim ako obvezni projektni zahtjev ili konkretan kritični rizik opravdava drukčije. Bez velikog novog test suitea radi eksperimenta.

Prvi live pilot: jedan worker, više povezanih taskova, jedan stvarni prekid i nastavak, jedan stvarni review nalaz, ispravak prema postojećoj politici i uspješan acceptance. Potvrditi jedan writer, očuvani checkout, Implemented/Active/Done mapping, aktualne dokaze i siguran closeout. Determinističkim fixtureima potvrditi kompatibilnost legacy paketa, recovery/sync scenarije iz odjeljka 8 i odbijanje nevaljanih dokaza prema postojećoj politici. Ako live runtime provjera nije izvediva, razlikovati fixture dokaz od neizvršene probe. Dva paralelna workera, integracijske ovisnosti između Lean workstreamova i nova review politika nisu kriteriji tehničke spremnosti.

### Usporedba ekonomičnosti

| Varijabla | Baseline | Lean |
| --- | --- | --- |
| Zahtjev, početni Git commit, acceptance kriteriji | Isti | Isti |
| Planning policy i context brief | Postojeći | Isti |
| Modeli, effort, provider, Pi i Skills | Postojeći | Isti |
| Review politika i zatvaranje nalaza | Postojeći | Isti |
| AI orkestrator | Postojeći | Isti |
| Worker ownership, session/worktree lifecycle | Referentni task-oriented tijek | Jedan worker po inkrementu, checkpointovi i ista sesija |
| Salt progress mapping | Referentni | Implemented odvojen od Done |

Ako je baseline paralelan, zabilježiti stvarnu paralelnost i njezin utjecaj na ukupno vrijeme; po potrebi napraviti dodatnu kontroliranu serijsku usporedbu s istim modelima. Ne pripisivati vremensku razliku samo context reuseu kad se razlikuje stvarna paralelnost. Ne implementirati Lean paralelizaciju kako bi se mogao izmjeriti prvi pilot.

U odvojenim izoliranim checkoutima usporediti isti zahtjev i početni commit. Za ranije inkremente sakriti gotovo referentno rješenje i held-out testove od workera gdje izvedivo; uspoređivati ponašanje, ne identičan diff. Jedan uspješan smoke test dokazuje tehničku izvedivost, ne ekonomičnost. Za odluku o uštedi koristiti nekoliko reprezentativnih povezanih inkremenata različite složenosti; proširiti uzorak ako je nejasan. Postojeći logovi dodatni su baseline, ne zamjena za kontroliranu usporedbu. Bilježiti cache uvjete, provider/rate-limit, čekanje na korisnika, planiranje i review/fix.

| Metrika | Bilježenje i tumačenje |
| --- | --- |
| Accepted / attempted | Isti kriteriji kvalitete i svi obvezni gateovi; evidentirati i neuspjele/blocked pokušaje. |
| Ukupno wall-clock vrijeme | Od početka planiranja do prihvata/closeouta; uključiti izvršavanje, merge, review, fix, validaciju i čekanja. Odvojiti aktivno korisničko vrijeme. |
| Token usage po ulozi i ukupno | Planner, worker, reviewer, orchestrator i sve konzultacije/fixovi; uncached/cached input, cache read/write, output i reasoning ako stvarno dostupni. Ne zbrajati kumulativne zapise ili reasoning dvaput kad je već uključen u output. |
| Broj modelskih poziva, sesija i handovera | Uključiti compaction/recovery, ponovljeno pregledavanje koda i provjere gdje podatak postoji. |
| API cost / accepted increment | Iz usage kategorije i cijena procijeniti trošak svih pokušaja uključujući rework; označiti estimated ako nije stvarno naplaćen. Ukupni trošak / broj prihvaćenih; ako nema prihvaćenih, nije definiran. |
| Subscription usage | Stvarna promjena pretplatničke kvote samo ako je pouzdano mjerljiva/atributabilna; odvojeno od procijenjenog API cost-a. |
| Rework / findings | First-pass acceptance, blokirajući nalazi, ispravci, konzultacije, ponovljene provjere, regresije, ručne intervencije. |
| Operational overhead | Worktreeovi, merge konflikti, stvarna paralelnost baselinea, korisničke intervencije, uspjeh nastavka i sync/recovery. |

Koristiti postojeće Pi/AIDF/Git logove i jednostavne agregate; bez novog telemetry servisa ili obveznog kompletnog transkripta. Razlikovati measured / estimated / unavailable. Ne izmišljati metrike koje Pi/provider ne izlaže; čuvati sažete podatke prije cleanupa. Prikazati rezultate i po vrsti inkrementa, uključiti neuspješne pokušaje i ograničenja malog uzorka.

### Kriteriji usvajanja

Za usvajanje tražimo mjerljivu ekonomsku ili vremensku korist uz istu ili bolju funkcionalnu kvalitetu, bez regresije sigurnosti/integriteta, pouzdanosti resumea, obveznih snapshot/approval gateova i prihvata. Poželjno manje tokena/troška po prihvaćenom inkrementu, kraće vrijeme te jednake ili manje korisničke intervencije.

Ne moraju se sve metrike poboljšati istodobno. Ako je Lean brži, ali skuplji, ili ekonomičniji, ali sporiji, prikazati konkretan tradeoff direktoru. Manje worktreeova ili intervencija samo po sebi nije dokaz manje potrošnje. Ako tokeni/usage nisu mjerljivi, ne proglašavati uštedu tokena; odluka može biti o drugim izmjerenim koristima uz jasno ograničenje. Nema unaprijed izmišljenog numeričkog praga niti automatskog mergea nakon pilota.

## 11. Odobreni naknadni eksperimenti — izvan prvog scopea

Redoslijed uvođenja i mjerenja, ne obveza stvaranja zasebnog velikog implementacijskog inkrementa za svaki korak:

| Redoslijed | Eksperiment | Sadržaj |
| --- | --- | --- |
| 1 | Single-worker execution | Jedan worker, više povezanih taskova, checkpoint/resume, Implemented status i postojeći review. Koraci 0–4 ovog plana. |
| 2 | Prvi pilot | Korak 5 ovog plana: tehnički smoke i usporedba ekonomičnosti; ista review politika, modeli i orkestrator. |
| 3 | Review optimization | Uvesti provjerljive kriterije ispravaka, fleksibilne dokaze i konzultacije temeljene na napretku; mjeriti dodatnu korist odvojeno. |
| 4 | Selective parallelism | Omogućiti više workera samo za stvarno neovisne workstreamove kad prvi serijski pilot pokaže vrijednost; zasebno dokazati integraciju i ekonomičnost. |
| 5 | Model optimization | Usporediti GPT-6.2 Sol Medium, Sol High, GPT-6 Luna High te Luna Max ako stvarno dostupan. Isti plan, Pi, baseline, acceptance i review policy; ukupni trošak uključuje fixove. |
| 6 | Orchestration optimization | Prebaciti preostale mehaničke odgovornosti AI orkestratora na postojeće determinističke skripte gdje izvedivo; bez novog scheduler/runtime wrappera. |

### 11.1. Review optimization — dogovoreni smjer nakon prvog pilota

Cilj: smanjiti worker–reviewer–worker loop, bez rutinskog re-reviewa. Reviewer tijekom prvog neovisnog pregleda definira za svaki blocker problem, lokaciju, zašto je blocker, očekivano ispravno ponašanje/ugovor i **što se mora moći objektivno opažati da bi nalaz bio zatvoren**. Uz nalaz navodi prikladan kriterij/dokaz, ne zahtijeva novu review sesiju samo zbog kategorije problema.

Za reproducibilan bug zadani dokaz je ciljani red/green: pad prije ispravka i prolaz nakon, koristeći postojeći test kad je dovoljan. Drugi dokaz (postojeća provjera, statička provjera, ručna reprodukcija ili acceptance) opravdan je prema prirodi nalaza. Nema obveznog novog automatiziranog testa za svaki blocker.

Ako objektivno provjerljiv kriterij dostaje, worker samostalno ispravlja i prilaže dokaz uz isti finding ID. Nema obveznog drugog review poziva ni za sigurnosne/arhitekturne nalaze koji imaju provjerljiv kriterij. Orkestrator provjerava prisutnost, ishod i primjenjivost dokaza na aktualnom kandidatu; ne provodi semantički code review. Workerova tvrdnja ili obrazloženje nije samo po sebi potvrda ispravnosti kompleksnog ponašanja.

**Iznimka:** ako je stručna prosudba jedini mogući odgovarajući dokaz, reviewer to eksplicitno navodi u izvornom nalazu i imenuje tko je odgovoran potvrditi ispravak (npr. odgovarajući stručni reviewer ili direktor za produktni acceptance). Ne propisivati obvezni delta review za cijelu kategoriju nalaza. Traži se samo konkretna stručna potvrda kada kriterij nije drugačije provjerljiv; bez nje nalaz nije zatvoren. Izvorni review snapshot ostaje zabilježen; ne tvrditi da je reviewer pregledao noviji commit ako nije.

**Pravilo napretka kod zastoja:** nakon uvođenja optimizirane review politike, ciljana nova konzultacija opravdana je samo kad worker donosi novu reprodukciju, novi relevantni dokaz ili konkretno novo pitanje. Ako worker ponovno dolazi s istim problemom i bez novih informacija, orkestrator evidentira blocker, sažima dosad pokušano i navodi koja je odluka potrebna i od koga. Nema umjetnog limita od jedne konzultacije po tasku u ovom naknadnom protokolu, ali nema ni beskonačnog ponavljanja istih pokušaja. Bez dokaza i potrebne stručne odluke nema automatskog zatvaranja nalaza.

Ove promjene **ne vrijede za prvi pilot**, gdje ostaje potvrđena postojeća review politika. Uvesti ih nakon rezultata prvog pilota uz zasebno evidentiranje troška, trajanja, kvalitete i učestalosti konzultacija; ne pripisivati njihove učinke single-worker promjeni.

### 11.2. Selective parallelism — nakon uspješnog single-worker pilota

Planer identificira stvarno neovisne cjeline, njihove granice, ovisnosti i očekivanu vremensku korist. Svaka cjelina dobiva jednog writera i svoj worktree, uz postojeće limite kapaciteta i serijsku integraciju. Ovisna cjelina čeka stvarno integrirani preduvjet; broj taskova sam po sebi ne utječe na broj workera. Jedan završni integrirani review. Dokaz: dvije sesije stvarno napreduju paralelno kad su neovisne, ovisnost se ne pokreće prije integracije i nema gubitka rada. Ovaj scenarij nije preduvjet prvog pilota.

## 12. Povratak i rollout

Pilot instalirati s eksperimentalnog commita u zaseban checkout. Produkcijski projekt ostaje na postojećem pinu dok direktor ne odobri migraciju. Za sljedeći inkrement može se odabrati postojeći tijek. Već otvoreni paket nastavlja s načinom i pinom uz koje je pripremljen. Očuvati project-owned datoteke, skillove, profile, state i dokaze. Pri rollbacku ne uklanjati status Implemented ili prepisivati stvarne task zapise dok postoji Lean paket koji ga koristi; završiti ili svjesno uskladiti nedovršeni paket prema odobrenom postupku.

Ne mijenjati main, aktivne projektne pakete, produkcijske Salt sheme ni kanonski AIDF 2.0 ovim zapisom. Ne otvarati naknadne implementacijske scopeove prije rezultata prvog pilota. Nakon pilota direktor odlučuje o nastavku, reviziji ili odustajanju od kandidata.
