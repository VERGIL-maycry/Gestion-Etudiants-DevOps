from contextlib import closing
from html import unescape
import re

from app import connect
from test_app import RegisterClient


class EmptyStateTests(RegisterClient):
    def test_every_student_followup_opens_without_creating_data(self):
        with closing(connect(self.path)) as db:
            ids = [row[0] for row in db.execute("SELECT id FROM etudiants")]
            before = db.execute("SELECT COUNT(*) FROM inscriptions").fetchone()[0]
        for student_id in ids:
            for feature in ("notes", "bulletin", "absences"):
                with self.subTest(student=student_id, feature=feature):
                    self.assertEqual(self.request(f"/etudiants/{student_id}/{feature}")[0], 200)
        with closing(connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM inscriptions").fetchone()[0], before)
        for feature in ("notes", "bulletin", "absences"):
            self.assertEqual(self.request(f"/etudiants/999999/{feature}")[0], 404)

    def test_missing_enrollment_offers_working_return_flow(self):
        for feature in ("notes", "bulletin", "absences"):
            year = {"notes": "2027-2028", "bulletin": "2028-2029", "absences": "2029-2030"}[feature]
            route = f"/etudiants/2/{feature}?annee={year}"
            code, body, _ = self.request(route)
            self.assertEqual(code, 200)
            self.assertIn("Inscription à compléter", body)
            target = unescape(re.search(r'href="([^"]+)">Créer une inscription', body)[1])
            fields = dict(annee=year, filiere="Informatique", niveau="S5", continuer=feature)
            invalid = self.submit(target, dict(fields, annee="2027-2027"))
            self.assertEqual(invalid[0], 422)
            self.assertIn(f'name="continuer" value="{feature}"', invalid[1])
            response = self.submit(target, fields)
            self.assertEqual(response[0], 303)
            self.assertEqual(response[2]["Location"], route)
            self.assertIn("Modules à configurer", self.request(route)[1])

    def test_existing_year_is_available_and_modules_are_prefilled(self):
        body = self.request("/etudiants/1/absences?annee=2030-2031")[1]
        self.assertIn("/etudiants/1/absences?annee=2026-2027", body)
        self.assertIn('id="annee-suivi"', self.request("/etudiants/1/notes")[1])
        route = "/etudiants/1/notes?annee=2025-2026"
        body = self.request(route)[1]
        target = unescape(re.search(r'href="([^"]+)">Configurer les modules', body)[1])
        page = self.request(target)[1]
        self.assertIn('name="annee" value="2025-2026"', page)
        self.login("agent", "AgentDemo!2026")
        self.assertIn("Demandez à un administrateur", self.request(route)[1])
        self.assertEqual(self.request(target)[0], 403)

    def test_missing_enrollment_writes_rejected_and_redirect_whitelisted(self):
        for feature in ("notes", "absences"):
            route = f"/etudiants/2/{feature}"
            self.assertEqual(self.submit(route, {"module_id": "1", "note": "15"})[0], 422)
        response = self.submit("/etudiants/2/inscriptions", dict(
            annee="2030-2031", filiere="Informatique", niveau="S5", continuer="https://evil.invalid"))
        self.assertEqual(response[2]["Location"], "/etudiants/2/inscriptions?notice=added")
