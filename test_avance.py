import re
import time
from contextlib import closing
from decimal import Decimal

from app import connect, create_app
from pedagogie import assessment
from securite import password_matches
from test_app import RegisterClient
from wsgiref.validate import validator


class AdvancedTests(RegisterClient):
    # Réutiliser le client HTTP et les parcours existants sur les mêmes comptes.
    def test_login_cookie_rotation_and_logout(self):
        self.cookie = ""
        code, page, headers = self.request("/")
        self.assertEqual((code, headers["Location"]), (303, "/connexion"))
        anonymous_cookie = self.cookie
        self.assertIn("HttpOnly", headers["Set-Cookie"])
        self.assertIn("SameSite=Lax", headers["Set-Cookie"])
        self.submit("/connexion", {"identifiant": "admin", "password": "AdminDemo!2026"})
        authenticated_cookie = self.cookie
        self.assertNotEqual(anonymous_cookie, authenticated_cookie)
        self.assertEqual(self.request("/tableau-de-bord")[0], 200)
        token = re.search(r'name="token" value="([^"]+)"', self.request("/compte")[1])[1]
        self.assertEqual(self.request("/deconnexion", {"token": token})[0], 303)
        self.cookie = authenticated_cookie
        self.assertEqual(self.request("/")[2]["Location"], "/connexion")

    def test_login_rate_limit_and_password_hash(self):
        with closing(connect(self.path)) as db:
            encoded = db.execute("SELECT mot_de_passe FROM utilisateurs WHERE identifiant = 'admin'").fetchone()[0]
        self.assertNotIn("AdminDemo", encoded)
        self.assertTrue(password_matches("AdminDemo!2026", encoded))
        self.cookie = ""
        for _ in range(5):
            self.assertEqual(self.submit("/connexion", {"identifiant": "admin", "password": "incorrect"})[0], 401)
        self.assertEqual(self.submit("/connexion", {"identifiant": "admin", "password": "AdminDemo!2026"})[0], 429)

    def test_agent_permissions_on_direct_urls(self):
        self.login("agent", "AgentDemo!2026")
        for route in ("/utilisateurs", "/journal", "/modules", "/etudiants/2/supprimer"):
            with self.subTest(route=route):
                self.assertEqual(self.request(route)[0], 403)
        self.assertEqual(self.submit("/etudiants/nouveau", self.student)[0], 303)
        self.assertNotIn(">Supprimer</a>", self.request("/")[1])
        self.assertEqual(self.request("/resultats")[0], 200)
        _, page, _ = self.request("/compte")
        token = re.search(r'name="token" value="([^"]+)"', page)[1]
        self.assertEqual(self.request("/modules", {"token": token, "code": "TEST"})[0], 403)

    def test_create_and_suspend_account_revokes_session(self):
        account = {"identifiant": "gestionnaire", "nom": "Agent test", "password": "MotDePasse!2026", "role": "agent"}
        self.assertEqual(self.submit("/utilisateurs", account)[0], 303)
        self.assertEqual(self.submit("/utilisateurs", account)[0], 409)
        admin_cookie = self.cookie
        self.login("gestionnaire", account["password"])
        agent_cookie = self.cookie
        self.cookie = admin_cookie
        with closing(connect(self.path)) as db:
            user_id = db.execute("SELECT id FROM utilisateurs WHERE identifiant = 'gestionnaire'").fetchone()[0]
        token = re.search(r'name="token" value="([^"]+)"', self.request("/utilisateurs")[1])[1]
        self.assertEqual(self.request(f"/utilisateurs/{user_id}/activer", {"token": token})[0], 303)
        self.cookie = agent_cookie
        self.assertEqual(self.request("/resultats")[2]["Location"], "/connexion")
        self.cookie = admin_cookie
        self.assertEqual(self.request("/utilisateurs/1/activer", {"token": token})[0], 409)

    def test_password_change_revokes_other_sessions_and_session_expiry(self):
        old_cookie = self.cookie
        self.login()
        self.assertEqual(self.submit("/compte", {"actuel": "AdminDemo!2026", "nouveau": "NouveauSecret!2026"})[0], 303)
        new_cookie = self.cookie
        self.cookie = old_cookie
        self.assertEqual(self.request("/")[2]["Location"], "/connexion")
        self.login("admin", "NouveauSecret!2026")
        with closing(connect(self.path)) as db, db:
            db.execute("UPDATE sessions SET expiration = ?", (int(time.time()) - 1,))
        self.assertEqual(self.request("/")[2]["Location"], "/connexion")
        self.cookie = new_cookie
        self.assertEqual(self.request("/")[2]["Location"], "/connexion")

    def test_csrf_cannot_cross_sessions_and_cross_origin_is_refused(self):
        token = re.search(r'name="token" value="([^"]+)"', self.request("/etudiants/nouveau")[1])[1]
        self.login("agent", "AgentDemo!2026")
        self.assertEqual(self.request("/etudiants/nouveau", dict(self.student, token=token))[0], 403)
        token = re.search(r'name="token" value="([^"]+)"', self.request("/etudiants/nouveau")[1])[1]
        self.assertEqual(self.request("/etudiants/nouveau", dict(self.student, token=token), {"HTTP_ORIGIN": "https://exemple.invalid"})[0], 400)

    def test_weighted_average_and_grade_update_survive_restart(self):
        route = "/etudiants/1/notes?annee=2026-2027"
        with closing(connect(self.path)) as db:
            result = assessment(db, 1, "2026-2027")
            module_id = db.execute("SELECT id FROM modules WHERE code = 'WEB'").fetchone()[0]
        self.assertEqual(result["decision"], "Validé")
        self.assertAlmostEqual(result["moyenne"], Decimal(100) / 7)
        self.assertIn("14.29 /20", self.request(route)[1])
        self.assertEqual(self.submit(route, {"module_id": str(module_id), "note": "17,50"})[0], 303)
        self.app = validator(create_app(self.path))
        self.assertIn('value="17.50"', self.request(route)[1])
        self.assertIn("15.29 /20", self.request("/etudiants/1/bulletin?annee=2026-2027")[1])
        self.assertIn("notes?annee=2026-2027", self.request("/etudiants/1/inscriptions")[1])

    def test_zero_grade_and_missing_grades_remain_distinct(self):
        route = "/etudiants/1/notes?annee=2026-2027"
        with closing(connect(self.path)) as db, db:
            db.execute("DELETE FROM notes WHERE module_id != (SELECT id FROM modules WHERE code = 'WEB')")
            module_id = db.execute("SELECT id FROM modules WHERE code = 'WEB'").fetchone()[0]
        self.assertEqual(self.submit(route, {"module_id": str(module_id), "note": "0"})[0], 303)
        with closing(connect(self.path)) as db:
            result = assessment(db, 1, "2026-2027")
        self.assertEqual(result["moyenne"], 0)
        self.assertFalse(result["complet"])
        self.assertEqual(result["decision"], "En attente")
        self.assertIn("Moyenne provisoire", self.request(route)[1])

    def test_grade_validation_and_wrong_enrollment(self):
        route = "/etudiants/1/notes?annee=2026-2027"
        for mark in ("-1", "20.01", "NaN", "Infinity", "12.345", ""):
            with self.subTest(mark=mark):
                self.assertEqual(self.submit(route, {"module_id": "1", "note": mark})[0], 422)
        self.assertEqual(self.submit(route, {"module_id": "999", "note": "15"})[0], 422)
        self.assertEqual(self.request("/etudiants/2/notes?annee=2026-2027")[0], 200)
        self.assertEqual(self.request("/etudiants/1/bulletin?annee=2020-2021")[0], 200)

    def test_module_scope_duplicate_and_frozen_definition(self):
        values = {"code": "MATH", "libelle": "Mathématiques", "annee": "2026-2027", "filiere": "Mathématiques", "niveau": "S3", "coefficient": "2"}
        self.assertEqual(self.submit("/modules", values)[0], 303)
        self.assertEqual(self.submit("/modules", values)[0], 409)
        self.assertEqual(self.submit("/modules", dict(values, code="BAD", coefficient="0"))[0], 422)
        self.assertEqual(self.request("/modules/1/modifier")[0], 409)
        self.assertEqual(self.request("/modules/1/supprimer")[0], 409)
        with closing(connect(self.path)) as db:
            other = db.execute("SELECT id FROM modules WHERE code = 'MATH'").fetchone()[0]
        self.assertEqual(self.submit("/etudiants/1/notes?annee=2026-2027", {"module_id": str(other), "note": "12"})[0], 422)
        self.assertEqual(self.submit(f"/modules/{other}/modifier", dict(values, libelle="Algèbre"))[0], 303)
        self.assertEqual(self.submit(f"/modules/{other}/supprimer", {})[0], 303)

    def test_journal_contains_actor_without_passwords(self):
        self.submit("/etudiants/nouveau", self.student)
        code, page, _ = self.request("/journal")
        self.assertEqual(code, 200)
        self.assertIn("/etudiants/nouveau", page)
        self.assertIn("admin", page)
        self.assertNotIn("AdminDemo!2026", page)
