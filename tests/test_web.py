import pytest
from fastapi.testclient import TestClient

from hrapp import auth
from hrapp.web import create_app

PAGES = ["/", "/sarcini", "/angajari", "/angajari/1", "/angajari/1/editeaza", "/angajati", "/angajati/9", "/angajati/9/editeaza",
         "/concedii", "/calendar?luna=2027-01", "/documente", "/jurnal", "/setari", "/rapoarte", "/import", "/plecari",
         "/notificari", "/intreaba", "/cont", "/health"]


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("HR_DB", str(tmp_path / "hr.db"))
    return create_app(str(tmp_path / "hr.db"))


def client_as(app, employee_id: int | None = None) -> TestClient:
    client = TestClient(app)
    if employee_id:
        client.post("/login/demo", data={"employee_id": employee_id})
    return client


def test_pages_need_a_login_and_the_password_is_checked(app):
    anonymous = client_as(app)
    assert anonymous.get("/concedii").url.path == "/login"
    assert anonymous.get("/health").status_code == 200
    bad = anonymous.post("/login", data={"username": "elena.ciobanu", "password": "gresit"})
    assert bad.url.path == "/login" and "eroare" in str(bad.url)
    good = anonymous.post("/login", data={"username": "elena.ciobanu", "password": auth.DEMO_PASSWORD})
    assert good.url.path == "/" and "Bună, Elena" in good.text
    assert anonymous.post("/logout").url.path == "/login"
    assert anonymous.get("/").url.path == "/login"


def test_a_forged_session_cookie_is_refused(app):
    client = client_as(app)
    client.cookies.set(auth.SESSION_COOKIE, "1.9999999999.forged")
    assert client.get("/").url.path == "/login"


@pytest.mark.parametrize("url", PAGES)
def test_every_page_opens_for_the_director(app, url):
    assert client_as(app, 1).get(url).status_code == 200


def test_an_employee_sees_only_their_own_things(app):
    ana = client_as(app, 8)
    assert ana.get("/").url.path == "/concedii"
    assert ana.get("/angajati/2").url.path == "/angajati/8"
    assert ana.get("/jurnal").url.path == "/concedii"
    assert ana.get("/angajari").url.path == "/concedii"
    assert "38 000" not in ana.get("/angajati/8").text      # nu vede salariul directoarei nicăieri


def test_the_whole_story_through_the_interface(app):
    director = client_as(app, 1)
    r = director.post("/angajari/1/candidati", data={"name": "Ion Test", "email": "ion@example.com",
                      "cv_text": "3 ani suport clienți, română și rusă fluent, CRM, engleză de bază, full-time, comunicare scrisă"})
    assert "evaluat automat" in r.text
    candidate = r.url.params["c"]
    r = director.post(f"/candidati/{candidate}/invita", data={"when": "2027-01-05T10:00", "place": "Sediul"})
    assert "fișierul pentru calendar" in r.text
    r = director.post(f"/candidati/{candidate}/angajeaza", data={"start": "2027-01-11", "salary": "13000", "idnp": "2001234567890"})
    assert "e angajat" in r.text and "•••••••••7890" in r.text and "2001234567890" not in r.text and "parola temporară" in r.text

    cristina = client_as(app, 6)
    assert "aprobat automat" in cristina.post("/concedii", data={"kind": "odihnă", "start": "2027-02-01", "end": "2027-02-05"}).text
    vlad = client_as(app, 9)
    assert "a ajuns la șef" in vlad.post("/concedii", data={"kind": "odihnă", "start": "2027-01-18", "end": "2027-01-22"}).text

    mihai = client_as(app, 7)
    assert "Ai de decis concediul lui Vlad" in mihai.get("/notificari").text
    page = mihai.get("/concedii").text
    leave_id = page.split("/concedii/")[1].split("/decizie")[0]
    assert "salvată" in mihai.post(f"/concedii/{leave_id}/decizie", data={"approve": "1"}).text
    assert "ți-a aprobat concediul" in vlad.get("/notificari").text

    r = mihai.post("/plecari", data={"employee_id": "9", "reason": "demisie", "notified": "2026-12-14", "last_day": "2026-12-28"})
    assert "Plecarea e înregistrată" in r.text and "Calculul final" in r.text
    assert "salvată" not in mihai.post("/angajati/9/discutie", data={"category": "salariu", "notes": "Oferta altei firme"}).text
    doc = director.get("/documente?tip=ordin").text.split('href="/documente/')[1].split('"')[0]
    word = director.get(f"/documente/{doc}/word")
    assert word.status_code == 200 and word.content[:2] == b"PK"


def test_a_manager_cannot_decide_for_another_department(app):
    irina = client_as(app, 4)       # vânzări
    vlad = client_as(app, 9)        # suport clienți
    vlad.post("/concedii", data={"kind": "odihnă", "start": "2027-01-18", "end": "2027-01-22"})
    r = irina.post("/concedii/5/decizie", data={"approve": "1"})
    assert "nu e din echipa ta" in r.text


def test_first_login_with_a_temporary_password_asks_for_a_new_one(app):
    director = client_as(app, 1)
    text = director.post("/angajati/8/parola").text
    password = text.split("Parolă temporară: ")[1].split(" ")[0]
    ana = client_as(app)
    r = ana.post("/login", data={"username": "ana.grosu", "password": password})
    assert r.url.path == "/cont"
    assert ana.get("/concedii").url.path == "/cont"
    r = ana.post("/cont/parola", data={"current": password, "new": "parola-noua-1", "repeat": "parola-noua-1"})
    assert "Parola e schimbată" in r.text and ana.get("/concedii").status_code == 200


def test_russian_interface(app):
    director = client_as(app, 1)
    director.post("/limba", data={"limba": "ru", "next_url": "/"})
    page = director.get("/concedii").text
    assert "Отпуска" in page and "Concedii" not in page.split("<main")[0]


def test_ask_hr_answers_from_own_data(app):
    ana = client_as(app, 8)
    page = ana.post("/intreaba", data={"question": "Câte zile de concediu mai am?"}).text
    assert "mai ai 14 zile" in page
