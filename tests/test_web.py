import importlib

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("HR_DB", str(tmp_path / "hr.db"))
    from hrapp import main
    importlib.reload(main)
    return TestClient(main.app)


PAGES = ["/", "/angajari", "/angajari/1", "/angajati", "/angajati/9", "/concedii", "/calendar?luna=2027-01", "/documente",
         "/jurnal", "/setari", "/plecari", "/health"]


@pytest.mark.parametrize("url", PAGES)
def test_every_page_opens_for_the_director(client, url):
    assert client.get(url).status_code == 200


def test_the_whole_story_through_the_interface(client):
    r = client.post("/angajari/1/candidati", data={"name": "Ion Test", "email": "ion@example.com",
                                                  "cv_text": "3 ani suport clienți, română și rusă fluent, CRM, engleză de bază, full-time, comunicare scrisă"})
    assert r.status_code == 200 and "evaluat automat" in r.text
    candidate = r.url.params["c"]
    r = client.post(f"/candidati/{candidate}/angajeaza", data={"start": "2027-01-11", "salary": "13000", "idnp": "2001234567890"})
    assert "e angajat" in r.text and "•••••••••7890" in r.text and "2001234567890" not in r.text

    client.cookies.set("rol", "angajat:6")  # Cristina, Vânzări
    r = client.post("/concedii", data={"kind": "odihnă", "start": "2027-02-01", "end": "2027-02-05"})
    assert "aprobat automat" in r.text
    client.cookies.set("rol", "angajat:9")  # Vlad, Suport clienți: Ana lipsește în aceeași perioadă
    r = client.post("/concedii", data={"kind": "odihnă", "start": "2027-01-18", "end": "2027-01-22"})
    assert "a ajuns la șef" in r.text
    assert client.get("/angajati/2").url.path == "/angajati/9"   # un angajat nu vede fișa altuia

    client.cookies.set("rol", "sef:7")      # Mihai, șeful suportului
    page = client.get("/concedii").text
    assert "Vlad Țurcanu" in page and "Aprobă" in page
    leave_id = page.split('/concedii/')[1].split('/decizie')[0]
    assert "salvată" in client.post(f"/concedii/{leave_id}/decizie", data={"approve": "1"}).text

    r = client.post("/plecari", data={"employee_id": "9", "reason": "demisie", "notified": "2026-12-14", "last_day": "2026-12-28"})
    assert "Plecarea e înregistrată" in r.text and "Calculul final" in r.text
    doc = client.get("/documente?tip=ordin").text.split('href="/documente/')[1].split('"')[0]
    word = client.get(f"/documente/{doc}/word")
    assert word.status_code == 200 and word.content[:2] == b"PK"
