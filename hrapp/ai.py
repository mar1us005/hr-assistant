"""AI pentru evaluarea CV-urilor și pentru întrebările de interviu/plecare.

Furnizorul se alege din reguli.toml ([ai] furnizor) și din cheile din .env: OpenRouter (are modele gratuite),
Gemini, Claude sau OpenAI.
Fără cheie, sau dacă AI-ul nu răspunde, aplicația merge mai departe cu reguli simple și o spune pe ecran:
procesele de HR nu se opresc niciodată din cauza AI-ului."""
from __future__ import annotations

import json
import os
import re
import unicodedata
import urllib.request
from dataclasses import dataclass, field

from .config import settings, today

TIMEOUT = 60


@dataclass
class Evaluation:
    score: int
    summary: str
    strengths: list[str]
    gaps: list[str]
    questions: list[str]
    mode: str                      # ex. „Gemini (gemini-flash-latest)” sau „Reguli, fără AI”
    warnings: list[str] = field(default_factory=list)


def provider() -> tuple[str, str] | None:
    """(nume, model) sau None când nu e configurat niciun AI."""
    ai = settings().ai
    choice = ai.get("furnizor", "auto")
    keys = {"openrouter": "OPENROUTER_API_KEY", "gemini": "GEMINI_API_KEY", "claude": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}
    if choice == "fara":
        return None
    names = [choice] if choice in keys else list(keys)
    for name in names:
        if os.environ.get(keys[name]):
            return name, ai.get(f"model_{name}", "")
    return None


NAMES = {"openrouter": "OpenRouter", "gemini": "Gemini", "claude": "Claude", "openai": "OpenAI"}


def label(found: tuple[str, str]) -> str:
    return f"{NAMES[found[0]]} ({found[1]})"


def status() -> str:
    found = provider()
    return label(found) if found else "oprit, merge pe reguli"


# ---- apelul către furnizor ----------------------------------------------------------------------------------------

def _post(url: str, body: dict, headers: dict) -> dict:
    request = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"content-type": "application/json", **headers})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        return json.loads(response.read())


def ask_json(system: str, prompt: str) -> dict:
    name, model = provider()
    if name == "openrouter":
        # openrouter/free alege singur un model gratuit disponibil; modelele gratuite se schimbă des.
        data = _post("https://openrouter.ai/api/v1/chat/completions",
                     {"model": model, "temperature": 0.2,
                      "messages": [{"role": "system", "content": system},
                                   {"role": "user", "content": prompt + "\n\nRăspunde doar cu un obiect JSON valid, fără alt text."}]},
                     {"authorization": f"Bearer {os.environ['OPENROUTER_API_KEY']}",
                      "http-referer": "https://github.com/mar1us005/hr-assistant", "x-title": "Asistent HR"})
        text = data["choices"][0]["message"]["content"]
    elif name == "gemini":
        data = _post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                     {"systemInstruction": {"parts": [{"text": system}]},
                      "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                      "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2}},
                     {"x-goog-api-key": os.environ["GEMINI_API_KEY"]})
        text = data["candidates"][0]["content"]["parts"][0]["text"]
    elif name == "claude":
        data = _post("https://api.anthropic.com/v1/messages",
                     {"model": model, "max_tokens": 1500, "system": system,
                      "messages": [{"role": "user", "content": prompt + "\n\nRăspunde doar cu JSON."}]},
                     {"x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01"})
        text = data["content"][0]["text"]
    else:
        data = _post("https://api.openai.com/v1/chat/completions",
                     {"model": model, "response_format": {"type": "json_object"}, "temperature": 0.2,
                      "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]},
                     {"authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"})
        text = data["choices"][0]["message"]["content"]
    return parse_json(text)


def parse_json(text: str) -> dict:
    """Primul obiect JSON din răspuns: unele modele îl pun între ``` sau adaugă text înainte și după."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("Răspunsul AI-ului nu conține JSON.")
    return json.loads(text[start:end + 1])


# ---- evaluarea unui CV ----------------------------------------------------------------------------------------------

SYSTEM_EVAL = (
    "Ești recrutor într-o firmă din Republica Moldova. Evaluezi un CV față de cerințele unui post, corect și fără "
    "prejudecăți: nu ții cont de vârstă, sex, naționalitate, stare civilă sau aspect, chiar dacă apar în CV. "
    "Nu inventa experiență care nu e scrisă în CV. Răspunzi în română, doar cu JSON."
)


def evaluate(job_title: str, requirements: list[str], cv_text: str) -> Evaluation:
    found = provider()
    if found:
        prompt = (
            f"Postul: {job_title}\nCerințe:\n" + "\n".join(f"- {r}" for r in requirements) +
            f"\n\nCV-ul candidatului:\n{cv_text[:12000]}\n\n"
            'Întoarce JSON: {"score": 0-100, "summary": "2 propoziții", "strengths": ["cerință acoperită: dovada din CV"], '
            '"gaps": ["cerință neacoperită sau neclară"], "questions": ["3 întrebări de interviu care verifică golurile"]}'
        )
        try:
            data = ask_json(SYSTEM_EVAL, prompt)
            return Evaluation(
                score=max(0, min(100, int(data["score"]))), summary=str(data["summary"]),
                strengths=[str(x) for x in data.get("strengths", [])][:6], gaps=[str(x) for x in data.get("gaps", [])][:6],
                questions=[str(x) for x in data.get("questions", [])][:4], mode=label(found))
        except Exception as error:  # noqa: BLE001 - orice eroare de AI trece pe reguli
            result = evaluate_with_rules(requirements, cv_text)
            result.warnings.append(f"AI-ul nu a răspuns ({type(error).__name__}); evaluarea e făcută pe reguli.")
            return result
    return evaluate_with_rules(requirements, cv_text)


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c))


STOP = {"de", "si", "in", "cu", "la", "pe", "minim", "minimum", "un", "o", "a", "al", "ale", "experienta", "bun", "buna",
        "nivel", "cel", "putin", "sau", "pentru", "fluent", "ani", "an", "lucru", "baza", "disponibilitate"}


def _keywords(requirement: str) -> list[str]:
    words = re.findall(r"[a-z0-9+#]{3,}", _plain(requirement))
    return [w[:6] for w in words if w not in STOP]


NEGATIONS = ("nu am", "nu stiu", "nu cunosc", "fara ", "nu ")


def _mentioned(word: str, cv: str) -> bool:
    """Cuvântul apare în CV și nu e negat chiar înainte („nu am lucrat cu CRM”)."""
    for match in re.finditer(re.escape(word), cv):
        before = cv[max(0, match.start() - 25):match.start()]
        sentence = re.split(r"[.!?\n]", before)[-1]
        if not any(n in sentence for n in NEGATIONS):
            return True
    return False


def _years(text: str) -> int:
    """Cea mai lungă experiență scrisă ca „3 ani” sau ca perioadă „2021–2024” / „2023–prezent”."""
    plain = _plain(text)
    found = [int(n) for n in re.findall(r"(\d{1,2})\s*(?:\+\s*)?(?:ani|an)\b", plain)]
    current = today().year
    for start, end in re.findall(r"\b((?:19|20)\d{2})\s*[-\u2013\u2014]\s*((?:19|20)\d{2}|prezent|azi|present)", plain):
        found.append((int(end) if end[0].isdigit() else current) - int(start))
    return max(found) if found else 0


def low(text: str) -> str:
    return text[:1].lower() + text[1:]


def evaluate_with_rules(requirements: list[str], cv_text: str) -> Evaluation:
    """Fără AI: o cerință e acoperită dacă CV-ul conține cuvintele ei cheie. Mai slab decât AI-ul, dar previzibil."""
    cv = _plain(cv_text)
    strengths, gaps = [], []
    for requirement in requirements:
        words = _keywords(requirement)
        hits = [w for w in words if _mentioned(w, cv)]
        (strengths if words and len(hits) >= max(1, len(words) // 2) else gaps).append(requirement)
    score = round(100 * len(strengths) / max(len(requirements), 1))
    wanted = max((_years(r) for r in requirements), default=0)
    has = _years(cv_text)
    if wanted and has < wanted:
        score = max(score - 15, 0)
        gaps.append(f"Experiența cerută e de {wanted} an(i); în CV nu se vede clar.")
    questions = [f"Cum stai cu cerința „{low(g)}”? Spune-mi un exemplu concret." for g in gaps[:2]]
    questions += [f"Povestește o situație din ultimul job care arată: {low(s)}." for s in strengths[: 3 - len(questions)]]
    summary = (f"Acoperă {len(strengths)} din {len(requirements)} cerințe." +
               (f" Lipsesc sau nu se văd clar: {'; '.join(low(g) for g in gaps[:2])}." if gaps else " Acoperă tot ce cere postul."))
    return Evaluation(score, summary, strengths, gaps, questions, "Reguli, fără AI")


# ---- întrebări pentru discuția de plecare --------------------------------------------------------------------------

def exit_questions(position: str, reason: str, years: float) -> tuple[list[str], str]:
    found = provider()
    if found:
        try:
            data = ask_json("Ești specialist HR. Scrii în română, doar JSON.",
                            f"Un angajat pe postul „{position}” pleacă din firmă (motiv: {reason}, vechime {years:.1f} ani). "
                            'Propune 5 întrebări scurte pentru discuția de plecare, ca firma să afle ce poate îmbunătăți. '
                            'JSON: {"questions": ["..."]}')
            return [str(q) for q in data["questions"]][:6], label(found)
        except Exception:  # noqa: BLE001
            pass
    return [
        "Ce te-a făcut să decizi să pleci?",
        "Ce ți-a plăcut cel mai mult în munca de aici?",
        "Ce ar fi trebuit să se schimbe ca să rămâi?",
        "Cum a fost colaborarea cu șeful direct și cu echipa?",
        "Ai recomanda firma unui prieten? De ce?",
    ], "Reguli, fără AI"


# ---- anunțul de angajare ----------------------------------------------------------------------------------------------

def job_ad(title: str, department: str, requirements: list[str], salary: float) -> tuple[str | None, str]:
    """Text de anunț gata de publicat; None când nu e AI (atunci se folosește șablonul anunt.txt)."""
    found = provider()
    if not found:
        return None, "șablon, fără AI"
    company = settings().company
    try:
        data = ask_json(
            "Ești specialist HR în Republica Moldova. Scrii anunțuri de angajare clare, oneste și prietenoase, în română, fără "
            "superlative goale și fără cerințe discriminatorii (vârstă, sex, aspect). Răspunzi doar cu JSON.",
            f"Firma: {company['nume']}, {company['oras']}. Postul: {title}, departamentul {department}. Salariu de la {salary:.0f} lei.\n"
            "Cerințe:\n" + "\n".join(f"- {r}" for r in requirements) +
            '\n\nScrie anunțul pentru rabota.md: un titlu, 2 propoziții despre post, „Ce vei face” (4 puncte), „Ce cerem” '
            '(din cerințe), „Ce oferim” (3–4 puncte realiste) și cum se aplică (CV pe email). JSON: {"text": "..."}')
        return str(data["text"]).strip(), label(found)
    except Exception:  # noqa: BLE001
        return None, "șablon (AI-ul nu a răspuns)"


# ---- concluzii din discuțiile de plecare ------------------------------------------------------------------------------

def exit_insights(notes: list[str]) -> tuple[str | None, str]:
    found = provider()
    if not found or not notes:
        return None, "fără AI"
    try:
        data = ask_json(
            "Ești consultant HR. Analizezi notițele din discuțiile de plecare ale unei firme mici. Nu numești persoane. "
            "Răspunzi în română, doar cu JSON.",
            "Notițe:\n" + "\n".join(f"- {n}" for n in notes[:50]) +
            '\n\nJSON: {"text": "3–5 teme care se repetă, fiecare cu o recomandare concretă pentru firmă"}')
        return str(data["text"]).strip(), label(found)
    except Exception:  # noqa: BLE001
        return None, "AI-ul nu a răspuns"
