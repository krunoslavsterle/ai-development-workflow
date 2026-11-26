# Plan popravaka AI Development Frameworka za v1.0

Polazište je commit `0fe407d`. Dokument služi kao radni nalog implementatoru. Cilj je da se kroz javni CLI može zatvoriti samo stvarno pregledana, validirana i prihvaćena implementacija te da se potrošnja za taj ishod može izmjeriti. Rezultati navedeni kao **reprodukcija** odnose se na pregledanu reviziju. Testovi i provjere opisani u nastavku tek se trebaju implementirati ili izvršiti.

## Uputa koju možeš dati agentu

> Otvori IMPLEMENTATION_PLAN.md. Izvrši zadatak koji sam ti dodijelio. Ako sam ti dodijelio cijeli plan, kreni od T01 i radi redom. Prvo pročitaj navedene simbole i postojeće pozivatelje. Reproduciraj problem testom, napravi najmanju potrebnu izmjenu i pokreni ciljani test te cijeli dotad izgrađen suite. U odgovoru navedi ID, promijenjene putanje, izvršene naredbe, rezultat i eventualni blocker. Sačuvaj korisnikove postojeće promjene. Runtime provjeru koja zahtijeva stvarnu sesiju označi zasebno. Objavu izdanja i taga prepusti vlasniku projekta.

Za pojedinačnu dodjelu dovoljni su ID zadatka, ovaj dokument i rezultati izravnih preduvjeta. Za rad na shared stateu neka jedan implementator piše u isti radni direktorij. Implementacija, korisničke CLI poruke, projektna dokumentacija i nazivi testova nastavljaju postojeći engleski stil repozitorija.

| ID | Ishod | Preduvjeti | Nalaz reviewa |
|---|---|---|---|
| T01 | Testovi nad instaliranom radnom verzijom | — | nedostajući regresijski suite |
| T02 | Pouzdano vlasništvo working treeja | T01 | C1 |
| T03 | Izvršava se odobrena verzija plana | T01 | C2 |
| T04 | Dokaz za točan validacijski korak | T01 | B2 |
| T05 | Neovisan reviewer kroz cijelu povijest taska | T01 | B3 |
| T06 | Odluka reviewa vezana uz artefakt i rundu | T03, T05 | C3 |
| T07 | Isti sadržaj na tehničkom završetku, prihvatu i closeoutu | T02–T06 | B1 |
| T08 | Izvršiv sljedeći korak za svaki podržani mod | T03, T04, T06, T07 | C4, batch |
| T09 | Pouzdan session reuse i kratak handover | T05, T08 | D3, D4 |
| T10 | Potrošnja pripada pravoj sesiji i razdoblju | T01, T09 | D1, D2 |
| T11 | Manje ponavljanja u uputama i predlošcima | T06–T10 | D5, proceduralni overhead |
| T12 | Provjerljive upute za instalaciju i pilot | T01–T11 | C5, runtime i mjerenje |

## T01 — Izradi testni temelj koji ispituje lokalne izmjene

**Ulazne točke** su `install.sh`, `update.sh`, `installer/install.py`, `scripts/aidf_lib/cli.py` i `examples/dotnet-service/agent-work-example/increments/INC-007`. Koristi Pythonov `unittest`, `tempfile` i `subprocess` uz postojeći PyYAML. Za redovni suite dovoljno je imati Git, Bash i Python. Stvarne Codex vjerodajnice, rolloutovi korisnika, Unity i .NET nisu potrebni.

1. Uvedi `tests/` s otkrivanjem preko `python3 -m unittest discover -s tests -v`. Jedan zajednički fixture treba napraviti privremeni framework repo i ciljnu Git radnu kopiju. **Installer čita iz Git arhive tražene revizije.** U privremeni framework staging prenesi aktualne relevantne izvore, uključujući novododane izvorne datoteke, i commitaj ih samo tamo. Instaliraj taj SHA u cilj. Tako testiraš i necommitane izmjene koje upravo radiš. Ne pokreći instalaciju iz izvornog HEAD-a kao zamjenu za taj test.
2. U cilju napravi početni commit, lokalno konfiguriraj Git identitet, postavi izolirani privremeni Codex home i pozivaj instalirani `.ai-framework/scripts/aidf --json …`. Pomoćna funkcija vraća exit code i parsirani odgovor. Na padu testa pokaži naredbu i razlog. Za vrijeme provjera mijenjaj samo datoteke fixturea.
3. Dodaj tvornicu minimalnog standalonea i incrementa s T01 → T02, pravim base commitom i eksplicitnim approvalom. Za build/test koristi kratke lokalne naredbe s poznatim izlazom. Piši rezultat i review tamo gdje ih brief traži. Greške izazovi kroz CLI i projektne ulaze. Nemoj ručno upisivati željeni status u state.
4. Početni pozitivni prolaz mora obuhvatiti prepare → start → submit → review → validation → complete → accept → closeout → cleanup. Sačuvaj testove za odbijeni prepare bez approval reference, rani start ovisnog taska, complete bez obveznog reviewa ili dokaza, closeout s pending syncom i cleanup nedovršenog paketa. Posebno provjeri abandon s pogrešnom potvrdom i ponovljeni cleanup završenog paketa.

**Gotovo kada** suite pronalazi stvarne testove i prolazi iz čistog checkouta. Novu reprodukciju iz T02–T10 dodaj uz pripadajući popravak. Dokaži da taj test pada na početnom ponašanju. Za jedinične testove parsera koristi izravni poziv funkcije, a za lifecycle koristi CLI.

## T02 — Uskladi writer lock i package transition

**Otvori** `packages.py` u `scripts/aidf_lib/`, funkcije `acquire_writer`, `release_writer`, `require_writer`, `package_event`, `closeout` i `cleanup`. Pregledaj `state.mutate` i `common.file_lock` prije promjene redoslijeda lockova.

**Reprodukcija:** start A uspije, start B padne, ponovljeni start A padne, zatim start B pogrešno uspije. U tom trenutku oba paketa imaju status running.

1. Provjeri dopušteni prijelaz i vlasnika pod istom writer zaštitom. Definiraj jedan redoslijed stjecanja writer i package lockova za pozivatelje koji trebaju oba. Izbjegni ponovno zaključavanje iste datoteke unutar pomoćne funkcije. Odbijeni start/resume mora ostaviti prije postojeće vlasništvo netaknutim.
2. Uspješan pause/block/closeout oslobađa samo svoje vlasništvo. Utvrdi tko zadržava vlasništvo u awaiting_acceptance prema postojećem lifecycleu i osiguraj da reopen u running ne može stvoriti drugog writera. Konflikt prljavih datoteka i provjera vlasništva moraju se primjenjivati i pri povratku na rad.
3. Provjeri ponašanje kod pogreške spremanja statea. Ako su promijenjene dvije datoteke, sljedeći pokušaj mora moći sigurno nastaviti ili javiti točan blocker. Nemoj obećati atomarnost više datoteka samo zato što je pojedini rename atomaran.

**Testovi:** gornja reprodukcija završava odbijenim B i vlasnikom A. Paralelno pokreni start dvaju pripremljenih paketa pomoću dvaju procesa i prikupi oba izlaza; točno jedan smije uspjeti. Provjeri start/pause/resume i pogrešno ponovljen resume. Odbijeni prijelaz mora ostaviti prethodni state čitljivim. Sačuvaj konfigurirano ponašanje za `single_writer: false`.

## T03 — Veži prijelaze uz odobreni plan

**Otvori** `packages._spec_hashes`, `_manifest_sha`, `validate_package`, `prepare`, `tasks._load`, `_deps_status`, `resume_cmd` i `manifest.validate_manifest`.

1. Iskoristi već pohranjene hashove manifesta i specifikacija. Za lokalni required context koji prenosi odobreni ugovor spremi otisak pri prepareu. Razlikuj lokalnu plansku datoteku od referenciranog projektnog izvora koji worker legitimno mijenja. Automatsko ponovno odobravanje nakon svake promjene projektnog koda razbilo bi normalan tijek.
2. Prije čitanja routing pravila ili korištenja dokaza, potvrdi da manifest i relevantni planski ulazi odgovaraju pripremljenom stanju. Provjeri task prijelaze, `next`, resume, package validation/review i closeout. Read-only dijagnostika mora prikazati razlog i uputu za oporavak. Obični `prepare` i izričiti `--refresh` moraju i dalje moći popraviti stanje.
3. Refresh promijenjenog odobrenog sadržaja traži novu reviziju i approval prema politici projekta. Usporedi stari i novi razriješeni task, uključujući dependencies, required context i validation/review policy. Ponovno otvori pogođeni rad i poništi zastarjeli prihvat. Sačuvaj broj potrošenih pokušaja i postojeće eksplicitno proširenje budgeta. Ne pripisuj starom PASS-u novi tehnički ugovor.
4. Uskladi plannerov slijed s validatorom koji za obvezni approval traži stvarnu referencu. Ako zadržiš provjeru nacrta prije odobrenja, jasno ograniči taj put na dijagnostiku; `prepare` za izvršavanje mora ostati strog.

**Testovi:** pripremi T02 s ovisnošću o T01, ukloni ovisnost nakon preparea bez nove revizije. `resume` mora prijaviti drift, start T02 mora pasti. Ponovi promjenom samo task specifikacije i samo obveznog lokalnog ugovora. Odobreni refresh omogućuje nastavak uz nova pravila. Neizmijenjeni taskovi zadržavaju valjan napredak.

## T04 — Izoliraj validation evidence

**Otvori** `validation.run_validation`, `run_step`, `config._normalize_profile`, `state.evidence_gate`, `task_gate_steps`, `package_gate_steps` i `packages.retain_evidence`.

1. Task koristi dodijeljeni profil. Identičan eksplicitni profil je dopušten. Različit profil odbij prije pokretanja naredbe ili stvaranja evidencea. Direct i dalje bira proizvoljan postojeći projektni profil. Za integraciju koristi razriješeni package profil.
2. Zapiši profile, ime koraka, snapshot i SHA-256 kanonskog JSON-a razriješene definicije koraka. Očuvaj razliku shell string / argv i redoslijed argumenata. Uključi naredbu, vlasnika, timeout, obveznost i konfiguraciju izvještaja. Jasno odredi kako se tretira eksplicitni timeout s CLI-ja. Zajednička mala funkcija mora dati isti identitet pri pokretanju i pri provjeri.
3. Pri završetku biraj najnoviji dokaz za taj točan identitet i snapshot. Kasniji FAIL mora srušiti prethodni PASS iste provjere. Zadrži te identifikatore i u sažetku nakon cleanupa. Stari dokaz bez identiteta zahtijeva ciljano ponovno izvršavanje.
4. Sačuvaj kratke izlaze, puni log na disku i stvarni exit code. Promjena working treeja tijekom koraka mora biti vidljiva i ne smije dati dokaz za novonastali snapshot.

**Testovi:** `default.test=false` mora pasti, `quick.test=true` ne može dovršiti isti task. Ispravni default korak prolazi. Izoliranim testom `evidence_gate` promijeni naredbu/argument ili owner uz isti snapshot i dokaži da stari dokaz više ne vrijedi. Pokrij i integration gate, ponovni FAIL i legitimni Direct override.

## T05 — Sačuvaj identitet autora i provjeri svaki review entrypoint

**Otvori** `tasks.set_session`, `_start`, `_fix_start`, `_escalate`, `_review_start`, `_review_done`, `integration_review` te `state.new_task_state` i `validate_state`.

1. Evidentiraj sve poznate worker session ID-eve koji su radili na tasku, uključujući workstream reuse. Aktivna sesija može se zamijeniti ili zatvoriti. Povijest autorstva ostaje uz task. Pri ponovnoj dodjeli provjeri i suprotan smjer, kada postojeći reviewer pokušava postati worker iste pregledavane implementacije.
2. Jednom provjerom pokrij eksplicitni `session`, `review-start --session`, implicitni reviewer reuse, batch članove i nastavak nakon resumea. Zadrži postojeću zaštitu od trenutačnih worker sesija. Za integracijski pregled provjeri odnos prema autorima obuhvaćenih taskova.
3. Početak reviewa danas može prethoditi stvaranju review sesije. Dopusti taj slijed: brief → spawn → registracija → verdict. Prije prihvaćanja odluke zabilježi konkretni reviewer ID za tu rundu i provjeri neovisnost. Dodaj minimalni CLI put za registraciju integracijskog reviewera. Dokumentiraj da ID identificira prijavljenu runtime sesiju; helper ne autentificira osobu niti sam pokreće model.

**Testovi:** aktivni W odbijen na oba entrypointa. Nakon W1 → eskalacija → W2, odbij W1 kao reviewera i nakon zatvaranja W1 te ponovnog učitavanja statea. Ispravni R može pregledati početnu i delta rundu. Nedostajući ID ne može dovršiti obvezni review. Batch i integration odbijaju autora jednog od članova.

## T06 — Učini odluku reviewera strojno provjerljivom

**Otvori** `templates/review-result.md`, `skills/review-task/SKILL.md`, `tasks._review_done`, `_review_pass`, `_review_fail` i `integration_review`. Za parsiranje provjeri postojeći front-matter helper u `common.py`.

1. Na vrh postojećeg Markdown artefakta dodaj mali strukturirani zapis. Obvezni sadržaj su execution ID, ID runde, obuhvaćeni taskovi ili integration, ciljani snapshot, odluka i blocking finding ID-evi. Tekst nalaza ostaje u istom dokumentu. Koristi stvarne ID-eve i putanje iz briefa.
2. Na `pass/fail` učitaj zapis i usporedi ga s aktivnom rundom i snapshotom. PASS zahtijeva prazan popis blokirajućih nalaza. FAIL zahtijeva barem jedan. Ako postojeća naredba prosljeđuje finding ID-eve, provjeri da se podudaraju. Greška ostavlja rundu otvorenom i daje precizan razlog. Batch provjeri u cijelosti prije zapisivanja članova.
3. Zadrži stabilne ID-eve i delta bazu. Ako reviewer ne može upisati datoteku, orkestrator može spremiti njegov verbatim rezultat i ponovno koristiti istu provjeru.

**Testovi:** datoteka s `FAIL` ili bez strukturirane odluke + `review-pass` mora pasti. Pogrešan task, runda ili snapshot padaju čak i uz PASS. Dodaj valjane full, delta, zajednički batch i integration rezultate. Nakon greške mora biti moguće ispraviti artefakt i nastaviti bez izgubljenog pokušaja.

## T07 — Veži završetak i korisnički prihvat uz pregledani sadržaj

**Otvori** `tasks._complete`, `_reopen`, `packages.package_event`, `package_gates`, `closeout`, `retain_evidence`, `state.new_state`, `gitops.capture_snapshot` i oba close skilla.

1. Kad prijelaz posljednjeg nezavršenog taska na completed uspije, unutar istog ažuriranja statea spremi njegov potvrđeni snapshot kao tehnički završetak paketa. Usporedba svih ranije završenih taskova s posljednjim snapshotom pogrešno bi odbila normalan increment u kojem se sadržaj mijenja između taskova.
2. Na await-acceptance, accept i closeout izračunaj aktualni snapshot istom postojećom metodom. Zahtijevaj podudaranje sa završnim snapshotom, a uz obvezni prihvat spremi i provjeri `acceptance.snapshot`. Nastavi provjeravati integration evidence, blokere, sync i stvarni korisnički ref. Kad je manual acceptance isključen, završni snapshot je i dalje obvezan.
3. Na reopen/refresh koji ponovno otvara rad očisti tehnički završetak i prethodni prihvat, uključujući manual checks. Ako je i paket awaiting_acceptance, oporavak ide kroz package reopen pa reopen pogođenog taska. Novi ciklus mora proizvesti novi review, evidence i po potrebi prihvat. U closeout uputama pomakni izmjene praćene arhitekture i lokalne dokumentacije prije tehničkog završetka, u opseg pregledanog taska. Kasnija relevantna promjena zahtijeva reopen.
4. Zaključaj ponovnu provjeru package statea i konačni prijelaz tako da se pending sync ili reopen između provjere i upisa ne može neopaženo izgubiti. Sačuvaj završni i prihvaćeni SHA u retained evidence. Provjeri slijed s prilagođenim retention direktorijem kako izlazi samog frameworka ne bi lažno mijenjali pregledani sadržaj.

**Testovi:** drift prije await, između await i accept, te poslije accept prije closeout. Svaki mora pasti na svojoj granici i ostaviti upotrebljivo stanje. Pokrij izmjenu praćene datoteke, novu neignoriranu datoteku, package bez integracijskih koraka, package bez manual acceptance te pozitivan višezadaćni increment. Izmjene ignoriranog statea, logova i ispravno konfiguriranih generiranih izlaza moraju proći. Dovrši jedan puni reopen → nova provjera → novi accept → closeout.

**Zajednički ugovor o kompatibilnosti za T03–T07:** uz kod ažuriraj `schemas/execution-state.schema.json`, relevantne primjere i `templates/execution-state.json`. Novi state piši u konzistentnom obliku. Stari završeni dokaz mora ostati čitljiv za izvještaj. Za aktivni stariji state dopuni samo dokazive podatke; kad nedostaje dokaz za novi gate, vrati konkretan podržani put oporavka ili dovršavanja na prethodnoj verziji. Dodaj fixture prethodnog formata. Ne generiraj retroaktivni PASS ili korisnički prihvat iz trenutačnog stabla. Zadrži postojeću zaštitu installera od updatea s aktivnim paketom.

## T08 — Neka next vrati akciju koja se stvarno može izvršiti

**Otvori** `tasks.next_tasks`, `_ready_batches`, `_review_pass`, `state.next_action_for`, `manifest.validate_manifest`, `validation.run_validation` te oba execute i close skilla.

1. Za validating task iz istih definicija korištenih u gateu izračunaj koji obvezni koraci još nemaju prolazni dokaz za aktualni snapshot i tko ih izvodi. Ako su svi zadovoljeni, vrati complete. Ako nedostaje worker/reviewer korak, vrati naziv i vlasnika. Orkestrator smije dobiti naredbu za vlastitu validaciju samo kad postoji odabrani korak. Eksplicitna korisnička naredba s pogrešnim filtrom i dalje treba prijaviti grešku.
2. Za paket sa završenim taskovima vrati prvu konkretnu akciju: konfiguriranu integracijsku validaciju ili review, potreban prihvat, pending sync ili closeout. Koristi isto pravilo obveznosti kao closeout. Kad prihvat nije obvezan, oba moda moraju moći do closeouta bez pitanja korisniku. Očuvaj kratki defaultni izlaz i detaljniji izlaz na zahtjev.
3. Batch može do reviewa tek kad su svi članovi predani. Odbij batch u kojem jedan član izravno ili tranzitivno ovisi o završetku drugog člana. Za dopušteni batch `next` mora dati prioritet startu preostalih spremnih članova i potom zajedničkom reviewu. Pojedinačni review-start koji će `_check_batch` odbiti nije valjana sljedeća akcija.
4. Prođi standalone i jednostavan increment redom **prateći izlaz next**, uz simulirane worker/reviewer odgovore. Time testiraš stvarni recept koji čita slabiji agent.

**Gotovo kada:** worker-only profil vodi iz review PASS izravno na complete; profil s dodatnim ownerom traži točan korak; konfigurirani integration gate se izvršava; odsutni gate ne uzrokuje prazan run. Batch s dva neovisna člana napreduje do završetka, a nemoguć plan pada pri validate. Direct ostaje jedna neposredna projektna validacija.

## T09 — Uskladi session reuse, model i handover

**Otvori** `tasks.spawn_parameters`, `next_tasks`, `_start`, `_fix_start`, `_escalate`, `set_session`, `write_checkpoint`, `docs/MODEL_SELECTION.md` i `docs/SESSION_MANAGEMENT.md`.

1. Koristi jedan kriterij kompatibilnosti za najavu u next i odluku na startu. Usporedi workstream, logičku ulogu, efektivni model i reasoning dobivene nakon fallbacka. Odvoji tražene vrijednosti od prijavljenih runtime vrijednosti. Opcionalni argument koji nedostaje ne smije prebrisati već poznatu vrijednost s null. Kada je model eksplicitno zadan, ne tvrdi da je nepoznat model potvrđeno kompatibilan. Za nemapirani zadani profil dokumentiraj kako se tretira nasljeđivanje.
2. Kod fix pokušaja u živoj kompatibilnoj sesiji vrati samo finding ID-eve, referencu i potrebnu poruku. Nakon eskalacije, zatvorene ili izgubljene sesije vrati puni kratki brief: task, spec, required/optional reference, result_ref, validacijske korake, prethodni review i checkpoint. Increment checkpoint mora omogućiti nalaženje specifikacije i poslije restarta. Ne umnožavaj tekst specifikacije.
3. Za resume razlikuj ID zapisan na disku od runtime potvrde da je sesija dostupna. Ako runtime ne može nastaviti sesiju, koristi replacement worker/reviewer s istim budgetom i relevantnim checkpointom. Zadrži ranu eskalaciju, ograničenje fix pokušaja i usmjeravanje osporenog nalaza revieweru.
4. Zadrži strong/medium kao postojeći početni izbor za značajniji rad. U generički TOML ne upisuj stvarni model. Ako projektni agent zaključava vlastiti model i to se kosi s traženim, prijavi konkretan konflikt ili ograničenje u briefu/uputi. Za delegiranje razdvoji semantičke podatke briefa od stvarnih parametara dostupnog runtime alata. Dokumentiraj podržanu pilot površinu na temelju T12 provjere.

**Testovi:** isti workstream/profil vraća reuse; promjena mape modela uz isti alias ili nekompatibilni reasoning traži novu sesiju; izostavljen opcionalni podatak ne gubi poznatu vrijednost. Fix nakon eskalacije ima dovoljan brief, novi worker ne dobiva novi budget i prethodni reviewer može nastaviti delta review ako je neovisan. Ovi testovi potvrđuju izlaze helpera; stvarni spawn provjerava se odvojeno.

## T10 — Izmjeri stvarni trošak do prihvaćenog rezultata

**Otvori** `metrics.parse_rollout`, `collect`, `_windows`, `_phase_for`, `_workflow_stats`, `packages._write_init`, `closeout`, `tasks.set_session` i `docs/METRICS.md`.

1. Za pouzdan paketni zbroj odaberi registrirane stabilne session/thread ID-eve, uključujući glavnu/planner sesiju i prethodne zatvorene ili zamijenjene workere. Sačuvaj već evidentirane session događaje pri promjeni workstream mape. Prijateljsko ime, zajednički cwd ili preklapanje vremena nisu dokaz pripadnosti. Ako zadržiš cwd procjenu, izdvoji je iz potvrđenog zbroja i označi način odabira.
2. Dedupliciraj odgovore po stabilnom response ID-u kroz parent/child kopije. Za kumulativni fallback prati prethodni total po izvornoj sesiji. Isti total s drugim timestampom daje prirast nula. Razliku izračunaj zasebno za brojčana polja. Na granici mjernog prozora treba prethodni uzorak ili pouzdan pojedinačni response. Ne pripisuj cijelu povijest sesije prvom uzorku unutar prozora. Za reset, nejasno kopiran parent prefix, miješane formate ili rupu čiji se trošak ne može razriješiti označi obuhvat kao djelomičan. Rate-limit zapis nije modelski poziv.
3. Odredi početak prije prve planske analize. Iskoristi postojeći `--since` i registraciju root sessiona gdje su dovoljni. Ako closeout ne može sačuvati isto razdoblje, dodaj najmanji potreban neobavezni ulaz za početak prozora pri initu i koristi ga pri završnom collectu. Kod obveznog prihvata izdvoj trošak do konačnog važećeg accepta. Označi dodatne troškove do trenutka prikupljanja i nedostajući završetak. Za Direct pilot zabilježi isti početak i kraj preko session loga bez otvaranja paketa samo radi mjerenja.
4. Izvijesti input, cached, uncached, output i reasoning. Reasoning je dio outputa, cached dio inputa. Razdvoji broj registriranih sesija, broj sesija s evidenceom i broj pouzdano prepoznatih odgovora. Odvojeno prikaži review cycles, fixes i first-pass rate. Planning/package generation ostaju jedna procijenjena faza dok nema pouzdane granice. Faze mora biti moguće označiti nepripisanima. Bez dovoljnog signala vrati `partial` ili `unavailable` i razlog.

**Obvezni fixture:** dva registrirana rollouta s kopijom istog response ID-a od 10 tokena i nepovezana sesija istog cwd s dva jednaka kumulativna zapisa. Potvrđeni paketni total mora biti **10**, jedan jedinstveni odgovor. U zasebnom testu registrirana sesija s totalima 10, 10, 15 od početka sesije mora dati 15. Pokrij i prozor usred dugovječne sesije, zamijenjenog workera, reset brojača i djelomičnu dostupnost logova. Neka izračun cijene nastavi koristiti razdvojeni cached/uncached input i cijeli output samo jednom.

## T11 — Skrati upute i sačuvaj tok informacija

**Otvori** svih pet `agents/*.toml`, `templates/AGENTS.md`, sedam `skills/*/SKILL.md` i predloške `implementation-overview.md`, `implementation-context.md`, `task-implementation-plan.md`, `local-task-specification.md`, `worker-result.md` i `review-result.md`.

| Podatak | Gdje ga autor upisuje | Što prima izvršitelj |
|---|---|---|
| Cilj incrementa, odluke, rizici | Globalni pregled | Pogođeni ugovor ili referencu |
| Zajedničko znanje planera i provjereni entrypointi | Potrebni implementation context | Samo navedene required reference; optional uz konkretno pitanje |
| Ovisnosti, worker, reviewer, reasoning i validacijski profil | Manifest ili standalone front matter | Razriješeni brief iz helpera |
| Zahtjevi taska i acceptance criteria | Jedna specifikacija taska | Specifikaciju i minimalni handover |
| Izmjene, dokazi i review | Git diff, evidence, strukturirani review | Status, reference i finding ID-eve |

1. U TOML-u ostavi svrhu, granice ovlasti i naziv skilla. U odgovarajućem skillu održi jednu aktualnu proceduru. AGENTS.md zadržava izbor moda i projektne globalne smjernice. Nemoj zahtijevati čitanje svih referentnih dokumenata na svakom tasku.
2. Svedi izradu task plana i izvoza lokalne specifikacije na jedan radni artefakt. Postojeće putanje predložaka možeš zadržati za kompatibilnost. Iz globalnog plana ukloni obvezno ručno prepisivanje routing tablica već dostupnih iz manifesta. Zajedničke ugovore prenesi referencom. Sačuvaj plannerovo ciljano čitanje Architecture Mape i provjeru aktualnog koda.
3. U worker rezultatu zadrži sažetak prema acceptance criteria, odstupanja, razlog, razriješene nalaze i blocker. Za dugi popis putanja, testni log i cijeli patch koristi reference. Reviewer i dalje dobiva dovoljno podataka za full review. U delta ciklusu polazi od prethodnih nalaza i delta diffa uz mogućnost obrazloženog proširenja.
4. Uskladi sve primjere poziva s T06–T09. Direct mora ostati bez paketa i subagenata, Standalone bez online recorda i increment plana. Sačuvaj vanjski provider i custom agent kao izborne projektne integracije.

**Prihvat:** ručno prati gdje planner upisuje jedan zajednički ugovor, gdje worker dobiva njegovu referencu i gdje reviewer vidi njegovu provjeru. Provjeri relativne putanje, obvezna polja iz predložaka i naredbe iz oba execution skilla na testnim fixtureima. Manji broj riječi je pomoćna informacija, a ne dokaz ostvarene uštede.

## T12 — Instalacija, runtime smoke i odluka o pilotu

1. **Release upute.** U `README.md`, `docs/INSTALLATION.md`, `docs/CODEX_COMPATIBILITY.md` i `CHANGELOG.md` navedi naredbu koja radi i prije objave taga. Za isprobavanje lokalnog checkouta može se razriješiti konkretni SHA s `git rev-parse HEAD` u framework repozitoriju i proslijediti installeru. Za reproducibilnu distribuciju zabilježi puni SHA. Razlikuj primjer budućeg taga od taga provjerenog na originu. Testiraj dry-run, instalaciju i update; provjeri da testni managed manifest odgovara sadržaju i da project-owned datoteke i custom agent/skill ostaju sačuvani. Lokalna izmjena managed datoteke ili nedovršeni paket mora zaustaviti update bez djelomičnog upisa. Za rollback koristi dvije lokalne fixture revizije.
2. **Provjera ugovora.** Pokreni cijeli suite s čistim privremenim odredištem. U primjerima zamijeni ilustrativni base SHA stvarnim fixture commitom. Provjeri konfiguracije i razriješene briefove za .NET/local i Unity/external primjer te custom workera/reviewera. Primjer može koristiti fixture naredbu za validaciju; pravo pokretanje enginea ili vanjskog providera evidentira se samo ako je stvarno izvedeno. Provjeri da JSON sheme, predlošci, CLI help i skillovi opisuju iste obvezne podatke. Ispravi tvrdnje o testovima tako da odgovaraju stvarnim testovima i njihovoj naredbi.
3. **Jedan mali runtime smoke na odabranoj površini.** Zabilježi verziju, feature postavke, dostupni spawn/follow-up parametar i projektni trust. Provjeri otkrivanje uloga i skillova. U kratkoj sesiji s neosjetljivim markerom u parent kontekstu provjeri fresh spawn bez parent razgovora, stvarno odabrani model/effort ako ih runtime prikazuje, worker follow-up i neovisni reviewer follow-up. Marker nemoj uključiti u brief. Ako runtime ne izlaže traženi identitet ili stvarni model, zapiši to ograničenje. Testirati na odobrenom runtimeu i budžetu; izvan njega ostavi provjeru kao pending. Opsežan AI increment nije preduvjet za ovaj smoke.
4. **Pilot mjerenje, poslije tehničkih popravaka.** Odaberi usporedive zadatke, jednake kriterije prihvata i validaciju te zabilježi težinu i način rada. Za osnovni tijek i framework računaj rad od zahtjeva do prihvaćene verzije, uz ponovne pokušaje, review, cache i eskalacije. Posebno evidentiraj blokirane ili napuštene pokušaje. Sačuvaj obuhvat podataka i first-pass rate uz tokene. Na tim rezultatima odluči o slabijem modelu, duljoj reuse sesiji ili batch reviewu. Detaljnije fazno pripisivanje i cijene mogu pričekati stvarnu potrebu.

## Završna provjera i predaja

| Razina | Dokaz koji treba priložiti |
|---|---|
| Tehnički popravci | Rezultat cijelog suitea, uključujući reprodukcije B1–B3 i C1–C4, plan drift, recovery, oba package moda i stariji state. Bez poznatog prolaza kroz obvezni gate. |
| Instalacija | Testirani SHA, install/update/rollback rezultati, očuvane prilagodbe projekta i točna naredba u README-u. |
| Token računovodstvo | Očekivani i dobiveni brojevi iz T10 fixturea te dokumentirane granice prozora i atribucije. |
| Kontrolirani pilot | Zasebno navedeni izvršeni i neizvršeni runtime smoke koraci. Ako ključne custom role ili neovisni review nisu ostvarivi na toj površini, navedi blocker za tu površinu. |
| Tvrdnja o učinkovitosti | Podaci stvarnih prihvaćenih implementacija uz usporedivu kvalitetu. Prolaz tehničkog suitea sam po sebi ne određuje postotak uštede. |

U završnoj predaji navedi ishod za svaki ID, točne naredbe za ponavljanje, poznata ograničenja i što čeka runtime ili pilot podatke. Odluka o objavi ostaje zasebna od završetka implementacije.
