# Asistent HR: angajări, concedii și plecări fără specialist HR

Specialista HR pleacă în concediu de maternitate. Aplicația preia munca ei de rutină: evaluează CV-urile, numără zilele de
concediu, verifică regulile, scrie ordinele și emailurile și împarte sarcinile. Oamenilor le rămân doar **deciziile,
semnăturile și lucrurile fizice**: interviul, „angajează”, aprobarea unei cereri care încalcă o regulă, predarea unui laptop.

Pagina principală arată exact asta, în două coloane: **„A făcut aplicația singură”** și **„Așteaptă un om”**.

**Stack:** Python · FastAPI · SQLite · Jinja · OpenRouter (gratuit), Gemini, Claude sau OpenAI (opțional) · python-docx · pytest · Docker · GitHub Actions

## Ce face aplicația și ce face omul

| Proces | Automat | Omul |
|---|---|---|
| **Angajare** | Evaluează fiecare CV față de cerințe (notă, ce acoperă, ce lipsește). Face clasamentul și propune întrebări de interviu. După angajare: fișa, proiectul contractului, ordinul, planul primelor zile, emailul de bun venit, sarcinile cu termen. Răspunsul de refuz pentru ceilalți candidați. | Face interviul. Decide pe cine invită, pe cine refuză și pe cine angajează. Pregătește laptopul. Semnează. |
| **Concediu** | Numără zilele după Codul muncii (28 de zile calendaristice, fără sărbători). Verifică soldul, termenul de cerere și cine mai lipsește din departament. Dacă totul e în regulă, **aprobă singur** și scrie ordinul. Altfel trimite la șef, cu motivul. | Angajatul cere. Șeful decide doar cererile care încalcă o regulă, dintr-un clic. |
| **Plecare** | Verifică preavizul. Calculează zilele de concediu nefolosite și compensația estimată. Scrie ordinul de încetare, calculul final și întrebările pentru discuția de plecare. Anulează concediile de după ultima zi. Blochează conturile în ultima zi. Arhivează fișa. | Înregistrează plecarea. Preia echipamentul. Contabilul face plata. Directoarea semnează. Șeful face discuția de plecare. |

**În plus:**
- trei roluri (directoare, șef de departament, angajat), fiecare cu ce îl privește;
- calendarul echipei;
- toate documentele descărcabile în Word, din șabloane pe care firma le poate edita;
- jurnalul complet: cine a decis ce și ce a făcut aplicația;
- backup zilnic;
- ștergerea automată a datelor candidaților respinși după 6 luni.

## Instalare

**Windows: dublu-clic pe `start.bat`.** E nevoie doar de [Python 3.11+](https://www.python.org/downloads/), instalat cu
opțiunea „Add Python to PATH”. Prima pornire instalează tot ce trebuie, apoi deschide aplicația în browser, pe
http://localhost:8000. Pe Linux sau macOS: `./start.sh`.

**Server: `docker compose up -d`.** Baza de date și backup-urile stau în folderul `data/`, lângă `docker-compose.yml`.

Prima pornire creează o firmă de test cu 10 angajați, 2 posturi și 3 candidați. Toate datele sunt fictive. Rolul se
schimbă din meniul „Vezi ca”, din colțul din dreapta sus.

## AI-ul e opțional

Fără nicio cheie, aplicația merge pe reguli. Calculele, aprobările și documentele nu au nevoie de AI. Evaluarea CV-urilor
se face atunci după cuvinte cheie și pe ecran scrie „fără AI”.

Pentru AI, copiați `.env.example` ca `.env` și puneți o cheie:

```
OPENROUTER_API_KEY=...    # gratuit: cont pe https://openrouter.ai → Keys → Create key, fără card
```

Cu OpenRouter, aplicația folosește `openrouter/free`. E un router care alege singur un model gratuit disponibil, așa că
aplicația merge în continuare și când un model anume iese din oferta gratuită. Limita gratuită e de aproximativ 50 de
cereri AI pe zi: ajunge pentru o firmă mică și pentru demonstrație.

Merge la fel cu `GEMINI_API_KEY`, `ANTHROPIC_API_KEY` sau `OPENAI_API_KEY`. Furnizorul și modelul se aleg în `reguli.toml`. Dacă AI-ul nu
răspunde, aplicația trece singură pe reguli și scrie asta lângă evaluare, ca procesul să nu se oprească.

Modelele gratuite (OpenRouter, Gemini) pot păstra și folosi datele trimise. Pentru test și demonstrație sunt potrivite;
cu CV-uri reale se folosește un plan plătit.

## Mentenanță

- **Regulile se schimbă fără cod,** în [`reguli.toml`](reguli.toml):
  - zilele de concediu;
  - cu câte zile înainte se cere concediul;
  - câți colegi pot lipsi deodată;
  - preavizul;
  - pragurile pentru candidați;
  - sărbătorile.

  Din 1 ianuarie 2028, Codul muncii trece la minimum 22 de zile lucrătoare de concediu: atunci se modifică doar acest fișier.
- **Sărbătorile:** Paștele se schimbă în fiecare an, așa că lista se completează o dată pe an.
- **Documentele** se generează din șabloanele text din [`hrapp/sabloane/`](hrapp/sabloane). Se pot edita fără programare.
- **Backup:** câte o copie a bazei de date pe zi, în `backups/` (păstrate 14 zile). Restaurarea înseamnă copierea unei
  copii peste `hr.db`.
- **Actualizarea aplicației:** se înlocuiesc fișierele, iar datele din `hr.db` rămân. Tabelele se creează singure.
- **Testele:** `pip install pytest httpx && pytest`. Pe GitHub rulează la fiecare modificare, împreună cu un test că
  imaginea Docker pornește.

## Structura

```text
hrapp/
  rules.py      regulile de HR (fără AI): zile de concediu, aprobare, preaviz, calculul final
  services.py   procesele: angajare, concediu, plecare, sarcini programate
  ai.py         evaluarea CV-urilor cu OpenRouter / Gemini / Claude / OpenAI, cu trecere automată pe reguli
  documents.py  documentele din șabloane și exportul în Word
  main.py       interfața web și rolurile
  sabloane/     contract, ordine, emailuri: text editabil
reguli.toml     toate setările firmei
tests/          39 de teste: reguli, procese, interfața de la cap la coadă
```

## Limite cunoscute

Lucrurile de mai jos sunt **următorii pași**, nu goluri ascunse:

- **Documentele sunt proiecte.** Contractul și ordinele le verifică juristul înainte de semnare. Compensația pentru
  concediul nefolosit e o estimare din salariul de funcție, iar suma exactă o calculează contabilul.
- **Emailurile nu pleacă efectiv.** Se salvează la „Documente → Emailuri trimise”. Trimiterea reală înseamnă un server
  SMTP în setări.
- **Rolurile se aleg dintr-un meniu, ca în demonstrație.** Pentru folosire reală se adaugă autentificarea, de exemplu
  cu contul Google sau Microsoft al firmei.
- **Următorii pași:**
  - cererea de concediu din Telegram;
  - un chat pentru întrebări de tipul „câte zile mai am?”;
  - importul angajaților din Excel;
  - rapoarte despre concedii și fluctuația personalului.

---

Autor: **Dicusară Marius** · construit cu ajutorul AI · Licență MIT
