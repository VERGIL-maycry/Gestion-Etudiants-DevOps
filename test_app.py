import csv
import re
import unittest
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode
from wsgiref.util import setup_testing_defaults
from wsgiref.validate import validator

from app import connect, create_app, init_db
from sauvegarde import copy_database
from contextlib import closing


class RegisterClient(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.path = Path(temp) / "etudiants.db"
        init_db(self.path, seed=True)
        self.app = validator(create_app(self.path))
        self.cookie = ""
        self.login()
        self.student = dict(matricule="ETU-003", nom="El Amrani", prenom="Lina", filiere="Informatique", niveau="S5")

    def request(self, path, form=None, extra=None):
        route, _, query = path.partition("?")
        payload = urlencode(form).encode() if form is not None else b""
        environ = {}
        setup_testing_defaults(environ)
        environ.update(
            PATH_INFO=route, QUERY_STRING=query,
            REQUEST_METHOD="GET" if form is None else "POST",
            CONTENT_LENGTH=str(len(payload)), HTTP_HOST="localhost",
            HTTP_COOKIE=self.cookie,
        )
        environ.update(extra or {})
        environ["wsgi.input"] = BytesIO(payload)
        response = {}

        def start_response(status, headers, exc_info=None):
            response.update(code=int(status.split()[0]), headers=dict(headers))

        result = self.app(environ, start_response)
        try:
            body = b"".join(result).decode("utf-8")
        finally:
            result.close()
        if "Set-Cookie" in response["headers"]:
            self.cookie = response["headers"]["Set-Cookie"].split(";", 1)[0]
        return response["code"], body, response["headers"]

    def login(self, username="admin", password="AdminDemo!2026"):
        self.cookie = ""
        code, _, _ = self.submit("/connexion", {"identifiant": username, "password": password})
        self.assertEqual(code, 303)

    def submit(self, path, fields):
        code, page, _ = self.request(path)
        self.assertEqual(code, 200)
        token = re.search(r'name="token" value="([^"]+)"', page)[1]
        return self.request(path, dict(fields, token=token))


class RegisterTests(RegisterClient):
    def test_create_search_and_persist(self):
        code, _, headers = self.submit("/etudiants/nouveau", self.student)
        self.assertEqual((code, headers["Location"]), (303, "/?notice=added"))
        self.app = validator(create_app(self.path))
        code, page, _ = self.request("/?q=etu-003")
        self.assertEqual(code, 200)
        self.assertIn("<td>ETU-003</td>", page)
        self.assertNotIn("<td>ETU-001</td>", page)

    def test_duplicate_preserves_existing_record(self):
        duplicate = dict(self.student, matricule=" etu-001 ", filiere="Physique")
        code, page, _ = self.submit("/etudiants/nouveau", duplicate)
        self.assertEqual(code, 409)
        self.assertIn("Ce matricule est déjà utilisé.", page)
        _, page, _ = self.request("/?q=ETU-001")
        self.assertIn("<td>Informatique</td>", page)
        self.assertNotIn("<td>Physique</td>", page)

    def test_validation(self):
        code, page, _ = self.submit("/etudiants/nouveau", dict(self.student, nom="   "))
        self.assertEqual(code, 422)
        self.assertIn("Le champ « Nom »", page)
        self.assertEqual(self.submit("/etudiants/nouveau", dict(self.student, matricule="ETU / 003"))[0], 422)

    def test_edit_and_confirm_delete(self):
        _, page, _ = self.request("/?q=ETU-002")
        student_id = re.search(r"/etudiants/(\d+)/modifier", page)[1]
        edit = f"/etudiants/{student_id}/modifier"
        delete = f"/etudiants/{student_id}/supprimer"
        self.assertEqual(self.submit(edit, dict(self.student, matricule="ETU-001"))[0], 409)
        self.assertEqual(self.submit(edit, dict(self.student, matricule="ETU-002", niveau="S4"))[0], 303)
        self.assertIn("<td>S4</td>", self.request("/?q=ETU-002")[1])
        self.assertEqual(self.request(delete)[0], 200)
        self.assertIn("<td>ETU-002</td>", self.request("/?q=ETU-002")[1])
        self.assertEqual(self.submit(delete, {})[0], 303)
        self.assertIn("Aucune fiche trouvée", self.request("/?q=ETU-002")[1])

    def test_health_and_missing_route(self):
        self.assertEqual(self.request("/health")[:2], (200, '{"status":"ok"}'))
        self.assertEqual(self.request("/introuvable")[0], 404)

    def test_csv_exports_the_filtered_rows(self):
        filters = urlencode({"nom": "lina", "filiere": "Mathématiques", "niveau": "S3"})
        _, page, _ = self.request("/?" + filters)
        self.assertIn("<td>ETU-002</td>", page)
        self.assertNotIn("<td>ETU-001</td>", page)
        code, body, headers = self.request("/etudiants.csv?" + filters)
        self.assertEqual(code, 200)
        self.assertIn("attachment", headers["Content-Disposition"])
        self.assertEqual(list(csv.reader(body.lstrip("\ufeff").splitlines(), delimiter=";")), [
            ["Matricule", "Nom", "Prénom", "Filière", "Niveau"],
            ["ETU-002", "El Amrani", "Lina", "Mathématiques", "S3"],
        ])

    def test_statistics_follow_new_entries(self):
        self.assertEqual(self.submit("/etudiants/nouveau", self.student)[0], 303)
        code, body, _ = self.request("/statistiques")
        self.assertEqual(code, 200)
        self.assertIn("<strong>13</strong>", body)
        self.assertIn('<th scope="row">Informatique</th><td>5</td>', body)

    def test_enrollment_history_and_duplicate_year(self):
        _, page, _ = self.request("/?q=ETU-001")
        route = re.search(r"/etudiants/\d+/inscriptions", page)[0]
        fields = {"annee": "2027-2028", "filiere": "Informatique", "niveau": "M1"}
        code, _, headers = self.submit(route, fields)
        self.assertEqual(code, 303)
        self.app = validator(create_app(self.path))
        _, history, _ = self.request(headers["Location"])
        self.assertIn("<td>2025-2026</td>", history)
        self.assertIn("<td>2027-2028</td>", history)
        self.assertEqual(self.submit(route, dict(fields, niveau="M2"))[0], 409)
        self.assertEqual(self.submit(route, dict(fields, annee="2028-2030"))[0], 422)
        _, results, _ = self.request("/inscriptions?annee=2027-2028")
        self.assertIn("ETU-001", results)
        self.assertIn("<td>M1</td>", results)
        self.assertNotIn("<td>2025-2026</td>", results)
        self.assertNotIn("<td>M2</td>", results)

    def test_delete_rejects_student_with_enrollments(self):
        _, page, _ = self.request("/?q=ETU-001")
        route = re.search(r"/etudiants/\d+/supprimer", page)[0]
        self.assertEqual(self.request(route)[0], 409)
        self.assertIn("<td>ETU-001</td>", self.request("/?q=ETU-001")[1])

    def test_rejects_post_without_token_and_escapes_text(self):
        self.assertEqual(self.request("/etudiants/nouveau", self.student)[0], 403)
        self.assertEqual(self.submit("/etudiants/nouveau", dict(self.student, nom="<script>"))[0], 303)
        page = self.request("/?q=ETU-003")[1]
        self.assertIn("&lt;script&gt;", page)
        self.assertNotIn("<script>", page)

    def test_backup_restore_preserves_history_and_existing_files(self):
        backup = self.path.parent / "sauvegarde.db"
        restored = self.path.parent / "restauration.db"
        copy_database(self.path, backup)
        copy_database(backup, restored)
        self.app = validator(create_app(restored))
        self.login()
        self.assertIn("<td>ETU-001</td>", self.request("/?q=ETU-001")[1])
        self.assertIn("<td>2026-2027</td>", self.request("/inscriptions")[1])
        original = backup.read_bytes()
        with self.assertRaises(FileExistsError):
            copy_database(restored, backup)
        self.assertEqual(backup.read_bytes(), original)
        with self.assertRaises(ValueError):
            copy_database(self.path, self.path)

    def test_csv_protects_formula_and_control_prefixes(self):
        for index, name in enumerate(("=SUM(1,2)", "  +1", "\t=1", "\n=1")):
            with self.subTest(name=name):
                matricule = f"CSV-{index}"
                with closing(connect(self.path)) as db, db:
                    db.execute(
                        "INSERT INTO etudiants (matricule, nom, prenom, filiere, niveau) VALUES (?, ?, ?, ?, ?)",
                        (matricule, name, "Lina", "Informatique", "S5"),
                    )
                rows = list(csv.reader(StringIO(self.request("/etudiants.csv?q=" + matricule)[1].lstrip("\ufeff")), delimiter=";"))
                self.assertEqual(rows[1][1], "'" + name)

    def test_health_detects_unavailable_enrollment_table(self):
        with closing(connect(self.path)) as db, db:
            db.execute("DROP TABLE notes")
            db.execute("DROP TABLE absences")
            db.execute("DROP TABLE demandes_documents")
            db.execute("DROP TABLE inscriptions")
        self.assertEqual(self.request("/health")[0], 503)

    def test_existing_student_database_migrates_without_data_loss(self):
        with closing(connect(self.path)) as db, db:
            db.execute("DROP TABLE notes")
            db.execute("DROP TABLE absences")
            db.execute("DROP TABLE demandes_documents")
            db.execute("DROP TABLE inscriptions")
        self.app = validator(create_app(self.path))
        self.assertIn("<td>ETU-001</td>", self.request("/?q=ETU-001")[1])
        self.assertIn("Aucune inscription.", self.request("/inscriptions")[1])


if __name__ == "__main__":
    unittest.main()
