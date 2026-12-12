# Asistent HR: angajări, concedii și plecări fără specialist HR

Specialista HR pleacă în concediu de maternitate. Aplicația preia munca ei de rutină: evaluează CV-urile, numără zilele de
concediu, verifică regulile, scrie ordinele și emailurile, împarte sarcinile și amintește termenele. Oamenilor le rămân
doar **deciziile, semnăturile și lucrurile fizice**: interviul, „angajează”, aprobarea unei cereri care încalcă o regulă,
predarea unui laptop.

Pagina principală arată exact asta, în două coloane: **„A făcut aplicația singură”** și **„Așteaptă un om”**.

**Stack:** Python · FastAPI · SQLite · Jinja · OpenRouter (gratuit), Gemini, Claude sau OpenAI (opțional) · python-docx ·
openpyxl · Telegram Bot API · pytest · Docker · GitHub Actions

## Ce face aplicația și ce face omul

| Proces | Automat | Omul |
|---|---|---|
| **Angajare** | Scrie anunțul postului. Evaluează CV-urile (până la 20 deodată, PDF, Word sau text): notă, ce acoperă, ce lipsește, întrebări de interviu. Face clasamentul. Trimite invitația la interviu cu fișier de calendar (.ics). După angajare: fișa, contul în aplicație, contractul și ordinul cu număr din registru, planul primelor zile, emailul de bun venit, sarcinile cu termen. Refuzul politicos pentru ceilalți. | Face interviul. Decide pe cine invită, pe cine refuză și pe cine angajează. Pregătește laptopul. Semnează. |
| **Concediu** | Numără zilele după Codul muncii (28 de zile calendaristice, fără sărbători). Verifică soldul, termenul de cerere și cine mai lipsește din departament. Dacă totul e în regulă, **aprobă singur** și scrie ordinul. Altfel trimite la șef, cu motivul. Anunță pe toți cei implicați. | Angajatul cere, din aplicație sau din Telegram. Șeful decide doar cererile care încalcă o regulă, dintr-un clic. |
| **Plecare** | Verifică preavizul. Calculează zilele de concediu nefolosite și compensația estimată. Scrie ordinul de încetare, calculul final și întrebările pentru discuția de plecare. Anulează concediile de după ultima zi. Blochează contul în ultima zi. Din discuțiile notate, arată de ce pleacă oamenii. | Înregistrează plecarea. Preia echipamentul. Contabilul face plata. Directoarea semnează. Șeful face discuția de plecare. |

**În plus:**

- **intrare cu parolă** și trei roluri (directoare, șef de departament, angajat), fiecare vede doar ce îl privește;
- **notificări** în aplicație, pe email și pe Telegram, plus amintiri pentru sarcinile întârziate;
- **„Întreabă HR”**: angajatul întreabă „câte zile mai am?” sau „ce fac dacă sunt bolnav?” și primește răspuns din datele
  lui și din regulamentul firmei (română sau rusă), cu AI sau fără;
- **botul de Telegram**: `/zile`, `/concediu 2027-01-11 2027-01-15`, `/cereri`, iar șefii `/deaprobat`, `/aproba`,
  `/respinge`;
- **registrul ordinelor**, cu numerotare pe an (1-p/2026, 1-c/2026, 1-CIM/2026);
- **import din Excel** al tuturor angajaților, cu raport pe rânduri și conturi create;
- **rapoarte**: oameni pe departamente, concedii, fluctuație, cât din muncă face aplicația, motivele plecărilor;
- **interfață în română și rusă**, comutată dintr-un clic;
- editarea fișelor și a posturilor, calendarul echipei (concedii, interviuri, sărbători), documente în Word, jurnalul
  complet, backup zilnic, ștergerea datelor candidaților respinși după 6 luni.

## Instalare

**Windows: dublu-clic pe `start.bat`.** E nevoie doar de [Python 3.11+](https://www.python.org/downloads/), instalat cu
opțiunea „Add Python to PATH”. Prima pornire instalează tot ce trebuie, apoi deschide aplicația în browser, pe
http://localhost:8000. Pe Linux sau macOS: `./start.sh`.

**Server: `docker compose up -d`.** Baza de date și backup-urile stau în folderul `data/`, lângă `docker-compose.yml`.

Prima pornire creează o firmă de test cu 10 angajați, 2 posturi și 3 candidați. Toate datele sunt fictive. Pe pagina de
intrare sunt conturile de test (parola tuturor: `demo1234`); se intră dintr-un clic. Pentru folosire reală, în
`reguli.toml` se pune `conturi_pe_login = false`, iar fiecare angajat primește parola lui temporară la angajare sau la
import și o schimbă la prima intrare.

## Configurare (toate opționale)

Se copiază `.env.example` ca `.env` și se completează doar ce se folosește. Fișierul `.env` nu ajunge niciodată în GitHub.

| Variabilă | Pentru ce |
|---|---|
| `OPENROUTER_API_KEY` | AI gratuit: cont pe https://openrouter.ai → Keys → Create key, fără card |
| `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` | alți furnizori AI, dacă firma are deja cont |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` | trimiterea reală a emailurilor |
| `TELEGRAM_BOT_TOKEN` | botul de Telegram (se creează la @BotFather) |
| `HR_PUBLIC_URL` | adresa aplicației, pentru linkurile din email și Telegram |
| `HR_SECRET` | cheia sesiunilor; dacă lipsește, se generează singură |

**AI-ul e opțional.** Fără cheie, aplicația merge pe reguli: calculele, aprobările și documentele nu au nevoie de AI, CV-urile
se evaluează după cuvinte cheie, iar pe ecran scrie „fără AI”. Cu OpenRouter, aplicația folosește `openrouter/free`, un
router care alege singur un model gratuit disponibil. Limita gratuită e de aproximativ 50 de cereri AI pe zi. Dacă AI-ul
nu răspunde, aplicația trece singură pe reguli și scrie asta lângă evaluare. Modelele gratuite pot păstra datele trimise:
sunt potrivite pentru test; cu CV-uri reale se folosește un plan plătit.

## Mentenanță

- **Regulile se schimbă fără cod,** în [`reguli.toml`](reguli.toml): zilele de concediu, cu câte zile înainte se cere,
  câți colegi pot lipsi deodată, preavizul, pragurile pentru candidați, sărbătorile, furnizorul AI. Din 1 ianuarie 2028,
  Codul muncii trece la minimum 22 de zile lucrătoare de concediu: atunci se modifică doar acest fișier.
- **Sărbătorile:** Paștele se schimbă în fiecare an, așa că lista se completează o dată pe an.
- **Documentele și regulamentul intern** sunt fișiere text în [`hrapp/sabloane/`](hrapp/sabloane), editabile fără programare.
  Din `regulament.md` răspunde și „Întreabă HR”.
- **Backup:** câte o copie a bazei de date pe zi, în `backups/` (păstrate 14 zile). Restaurarea înseamnă copierea unei
  copii peste `hr.db`.
- **Actualizarea aplicației:** se înlocuiesc fișierele, iar datele din `hr.db` rămân. Tabelele și coloanele noi se adaugă
  singure.
- **Testele:** `pip install pytest httpx && pytest` (71 de teste). Pe GitHub rulează la fiecare modificare, împreună cu
  verificarea codului (ruff) și un test că imaginea Docker pornește.

## Structura

```text
hrapp/
  rules.py         regulile de HR (fără AI): zile de concediu, aprobare, preaviz, calculul final
  services.py      procesele: angajare, concediu, plecare, sarcini și amintiri programate
  ai.py            CV-uri, anunțuri, analiza plecărilor: OpenRouter / Gemini / Claude / OpenAI, cu trecere pe reguli
  assistant.py     „Întreabă HR”: doar datele celui care întreabă + regulamentul
  auth.py          parole (scrypt), sesiuni semnate, roluri
  notify.py        notificări: aplicație, email (SMTP), Telegram
  telegram_bot.py  botul: concediu, sold, aprobări din telefon
  importer.py      importul din Excel/CSV
  reports.py       rapoartele
  i18n.py          traducerea interfeței în rusă
  documents.py     documentele din șabloane, Word și calendar (.ics)
  web/             paginile, pe procese
  sabloane/        contract, ordine, emailuri, regulament: text editabil
reguli.toml        toate setările firmei
tests/             71 de teste: reguli, procese, AI, interfața de la cap la coadă, funcțiile noi
```

## Limite cunoscute

- **Documentele sunt proiecte.** Contractul și ordinele le verifică juristul înainte de semnare. Compensația pentru
  concediul nefolosit e o estimare din salariul de funcție, iar suma exactă o calculează contabilul.
- **Documentele oficiale și jurnalul rămân în română,** limba actelor; în rusă se traduce interfața.
- **Fără SMTP și Telegram configurate,** emailurile se păstrează în aplicație, la „Documente → Emailuri trimise”, iar
  notificările apar doar la clopoțel.
- **CV-urile scanate ca imagine** nu se pot citi; aplicația spune care fișiere n-au text.

---

Autor: **Dicusară Marius** · construit cu ajutorul AI · Licență MIT
