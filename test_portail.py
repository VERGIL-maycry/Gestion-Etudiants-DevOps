import hashlib
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from wsgiref.validate import validator

from app import connect, create_app, init_db
from securite import hash_password, password_matches
from test_app import RegisterClient


class PortalTests(RegisterClient):
    def student_login(self):
        self.login("etudiant", "EtudiantDemo!2026")

    def document_request(self, kind="attestation", year="2026-2027"):
        response = self.submit("/espace-etudiant/documents?annee=" + year, {"type": kind})
        self.assertEqual(response[0], 303)
        with closing(connect(self.path)) as db:
            return db.execute("SELECT MAX(id) FROM demandes_documents").fetchone()[0]

    def approve(self, request_id, decision="approuvee", reply=""):
        self.login("agent", "AgentDemo!2026")
        return self.submit(f"/demandes/{request_id}/traiter", {"decision": decision, "reponse": reply})

    def test_student_only_sees_own_data_and_cannot_access_staff_routes(self):
        self.student_login()
        self.assertEqual(self.request("/")[2]["Location"], "/espace-etudiant")
        page = self.request("/espace-etudiant/notes?annee=2026-2027&etudiant_id=2")[1]
        self.assertIn("ETU-001", page)
        self.assertIn("14.29 /20", page)
        self.assertNotIn("ETU-002", page)
        self.assertNotIn('name="note"', page)
        self.assertIn("8,0 h au total", self.request("/espace-etudiant/absences?annee=2026-2027")[1])
        for route in ("/resultats", "/pilotage", "/absences", "/utilisateurs", "/journal", "/modules",
                      "/importer", "/demandes", "/etudiants/1/notes", "/etudiants/2/notes",
                      "/etudiants/1/absences", "/etudiants/nouveau"):
            with self.subTest(route=route):
                self.assertEqual(self.request(route)[0], 403)
        self.assertEqual(self.request("/espace-etudiant/notes?annee=2020-2021")[0], 404)

    def test_student_cannot_post_notes_absences_or_document_decisions(self):
        self.student_login()
        token = re.search(r'name="token" value="([^"]+)"', self.request("/espace-etudiant")[1])[1]
        for route in ("/espace-etudiant/notes", "/espace-etudiant/absences", "/etudiants/1/notes", "/absences/1/modifier", "/demandes/1/traiter"):
            with self.subTest(route=route):
                self.assertIn(self.request(route, {"token": token, "note": "20", "module_id": "1"})[0], {403, 405})

    def test_attestation_workflow_is_private_and_single_use(self):
        self.student_login()
        request_id = self.document_request()
        route = f"/documents/{request_id}/imprimer"
        self.assertEqual(self.request(route)[0], 409)
        self.assertEqual(self.submit("/espace-etudiant/documents?annee=2026-2027", {"type": "attestation"})[0], 409)
        self.assertEqual(self.approve(request_id)[0], 303)
        self.assertEqual(self.request(f"/demandes/{request_id}/traiter")[0], 409)
        self.student_login()
        code, page, headers = self.request(route)
        self.assertEqual(code, 200)
        self.assertIn("Attestation d’inscription", page)
        self.assertIn("Lina", page)
        self.assertIn("sans signature officielle", page)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertIn("Disponible", self.request("/espace-etudiant/documents")[1])

    def test_another_student_cannot_read_document_even_by_identifier(self):
        self.student_login()
        request_id = self.document_request()
        self.assertEqual(self.approve(request_id)[0], 303)
        self.login()
        fields = {"identifiant": "etudiant2", "nom": "Second étudiant", "password": "EtudiantDeux!2026", "role": "etudiant", "etudiant_id": "2"}
        self.assertEqual(self.submit("/utilisateurs", fields)[0], 303)
        self.login("etudiant2", fields["password"])
        self.assertEqual(self.request(f"/documents/{request_id}/imprimer")[0], 404)
        self.assertIn("ne possède pas encore d’inscription", self.request("/espace-etudiant")[1])
        self.assertNotIn(f"DOC-{request_id:06d}", self.request("/espace-etudiant/documents")[1])

    def test_rejection_requires_reply_and_allows_a_new_request(self):
        self.student_login()
        request_id = self.document_request()
        self.assertEqual(self.approve(request_id, "refusee")[0], 422)
        self.assertEqual(self.submit(f"/demandes/{request_id}/traiter", {"decision": "refusee", "reponse": "Merci de vérifier votre inscription."})[0], 303)
        self.student_login()
        self.assertIn("Merci de vérifier votre inscription.", self.request("/espace-etudiant/documents")[1])
        self.assertNotEqual(self.document_request(), request_id)

    def test_transcript_requires_complete_marks_and_keeps_approved_snapshot(self):
        self.student_login()
        self.assertEqual(self.submit("/espace-etudiant/documents?annee=2025-2026", {"type": "releve"})[0], 422)
        request_id = self.document_request("releve")
        self.assertEqual(self.approve(request_id)[0], 303)
        self.login()
        self.assertEqual(self.submit("/etudiants/1/notes?annee=2026-2027", {"module_id": "2", "note": "17.50"})[0], 303)
        self.student_login()
        self.assertIn("15.29 /20", self.request("/espace-etudiant/notes")[1])
        document = self.request(f"/documents/{request_id}/imprimer")[1]
        self.assertIn("14.29 /20", document)
        self.assertNotIn("15.29 /20", document)

    def test_transcript_cannot_be_approved_if_marks_become_incomplete(self):
        self.student_login()
        request_id = self.document_request("releve")
        with closing(connect(self.path)) as db, db:
            db.execute("DELETE FROM notes WHERE module_id = 2")
        self.assertEqual(self.approve(request_id)[0], 409)
        with closing(connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT etat FROM demandes_documents WHERE id = ?", (request_id,)).fetchone()[0], "en_attente")

    def test_creating_student_accounts_is_atomic_and_profiles_are_unique(self):
        fields = {"identifiant": "etudiant3", "nom": "Compte étudiant", "password": "EtudiantTrois!2026", "role": "etudiant", "etudiant_id": "1"}
        self.assertEqual(self.submit("/utilisateurs", fields)[0], 409)
        with closing(connect(self.path)) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM utilisateurs WHERE identifiant = 'etudiant3'").fetchone())
        self.assertEqual(self.submit("/utilisateurs", dict(fields, etudiant_id="999"))[0], 422)
        self.assertEqual(self.submit("/utilisateurs", dict(fields, etudiant_id="2"))[0], 303)
        self.assertEqual(self.request("/etudiants/2/supprimer")[0], 409)
        self.assertEqual(self.request("/espace-etudiant")[0], 403)

    def test_student_requests_are_bound_to_own_inscription(self):
        self.student_login()
        self.assertEqual(self.submit("/espace-etudiant/documents?annee=2026-2027", {"type": "attestation", "etudiant_id": "2"})[0], 303)
        with closing(connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT etudiant_id FROM demandes_documents").fetchone()[0], 1)
        self.assertNotIn(">Étudiants</a>", self.request("/espace-etudiant")[1])

    def test_old_account_schema_migration_preserves_hashes_ids_and_sessions(self):
        legacy = Path(self.path.parent) / "ancien-schema.db"
        encoded = hash_password("AncienSecret!2026")
        fingerprint = hashlib.sha256(b"session-ancienne").hexdigest()
        with closing(sqlite3.connect(legacy)) as db, db:
            db.execute("""CREATE TABLE utilisateurs (
                id INTEGER PRIMARY KEY, identifiant TEXT NOT NULL COLLATE NOCASE UNIQUE,
                nom TEXT NOT NULL, mot_de_passe TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('admin', 'agent')),
                actif INTEGER NOT NULL DEFAULT 1 CHECK (actif IN (0, 1)))""")
            db.execute("INSERT INTO utilisateurs VALUES (42, 'ancien', 'Ancien admin', ?, 'admin', 1)", (encoded,))
            db.execute("""CREATE TABLE sessions (empreinte TEXT PRIMARY KEY,
                utilisateur_id INTEGER REFERENCES utilisateurs(id) ON DELETE CASCADE,
                csrf TEXT NOT NULL, expiration INTEGER NOT NULL)""")
            db.execute("INSERT INTO sessions VALUES (?, 42, 'ancien-csrf', 9999999999)", (fingerprint,))
        init_db(legacy)
        with closing(connect(legacy)) as db:
            user = db.execute("SELECT * FROM utilisateurs WHERE id = 42").fetchone()
            self.assertTrue(password_matches("AncienSecret!2026", user["mot_de_passe"]))
            self.assertEqual(db.execute("SELECT utilisateur_id FROM sessions").fetchone()[0], 42)
            self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertIsNone(db.execute("PRAGMA foreign_key_check").fetchone())
        self.app = validator(create_app(legacy))
        self.cookie = "scolarite_session=session-ancienne"
        self.assertEqual(self.request("/tableau-de-bord")[0], 200)
