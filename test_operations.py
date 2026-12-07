import re
from contextlib import closing

from app import connect
from test_app import RegisterClient


class OperationsTests(RegisterClient):
    def preview(self, text):
        code, body, _ = self.submit("/importer", {"action": "previsualiser", "csv": text})
        self.assertEqual(code, 200)
        return re.search(r'name="preuve" value="([^"]+)"', body)[1]

    def confirm(self, text, proof):
        return self.submit("/importer", {"action": "confirmer", "csv": text, "preuve": proof})

    def test_import_preview_then_confirm_is_atomic_and_replay_safe(self):
        text = "matricule;nom;prenom;filiere;niveau\nIMP-001;Alaoui;Sara;Informatique;S5\nIMP-002;Bennis;Yassine;Gestion;S3"
        proof = self.preview(text)
        self.assertIn("Aucune fiche trouvée.", self.request("/?q=IMP-")[1])
        self.assertEqual(self.confirm(text, proof)[0], 303)
        self.assertIn("<td>IMP-001</td>", self.request("/?q=IMP-001")[1])
        self.assertEqual(self.confirm(text, proof)[0], 409)
        with closing(connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM etudiants WHERE matricule LIKE 'IMP-%'").fetchone()[0], 2)

    def test_import_rejects_every_row_when_one_is_invalid(self):
        text = "matricule;nom;prenom;filiere;niveau\nIMP-001;Alaoui;Sara;Informatique;S5\nETU-001;Doublon;Test;Gestion;S1"
        code, body, _ = self.submit("/importer", {"csv": text})
        self.assertEqual(code, 422)
        self.assertIn("Aucune fiche importée", body)
        self.assertIn("Aucune fiche trouvée.", self.request("/?q=IMP-001")[1])

    def test_import_accepts_accented_reordered_headers_and_quoted_commas(self):
        text = '\ufeffNom,Prénom,Matricule,Niveau,Filière\n"Dupont, Test",Sara,IMP-003,S5,Informatique'
        self.assertEqual(self.confirm(text, self.preview(text))[0], 303)
        self.assertIn("<td>Dupont, Test</td>", self.request("/?q=IMP-003")[1])

    def test_import_tampering_and_concurrent_duplicate_are_rejected(self):
        text = "matricule;nom;prenom;filiere;niveau\nIMP-004;Alaoui;Sara;Informatique;S5"
        proof = self.preview(text)
        self.assertEqual(self.confirm(text.replace("Sara", "Lina"), proof)[0], 409)
        self.assertEqual(self.submit("/etudiants/nouveau", dict(self.student, matricule="IMP-004"))[0], 303)
        self.assertEqual(self.confirm(text, proof)[0], 409)
        self.assertIn("<td>Lina</td>", self.request("/?q=IMP-004")[1])

    def test_import_limits_headers_and_duplicates(self):
        for text in (
            "matricule;nom;prenom;filiere;niveau",
            "matricule;nom;nom;filiere;niveau\nI-1;A;B;C;D",
            "matricule;nom;prenom;filiere;niveau\nI-1;A;B;C;D\ni-1;A;B;C;D",
            "matricule;nom;prenom;filiere;niveau\n" + "\n".join(f"I-{i};A;B;C;D" for i in range(201)),
        ):
            with self.subTest(text=text[:50]):
                self.assertEqual(self.submit("/importer", {"csv": text})[0], 422)

    def test_import_is_admin_only(self):
        self.login("agent", "AgentDemo!2026")
        self.assertEqual(self.request("/importer")[0], 403)
        token = re.search(r'name="token" value="([^"]+)"', self.request("/compte")[1])[1]
        self.assertEqual(self.request("/importer", {"token": token, "action": "confirmer", "csv": "x"})[0], 403)

    def attendance(self, **overrides):
        return dict({"module_id": "1", "jour": "2026-11-10", "debut": "09:00", "heures": "2", "justifiee": "0", "motif": ""}, **overrides)

    def test_attendance_creation_overlap_and_adjacent_sessions(self):
        route = "/etudiants/1/absences?annee=2026-2027"
        self.assertEqual(self.submit(route, self.attendance())[0], 303)
        self.assertEqual(self.submit(route, self.attendance(debut="10:00", module_id="2"))[0], 409)
        self.assertEqual(self.submit(route, self.attendance(debut="11:00", module_id="2"))[0], 303)
        self.assertIn("4 absence(s)", self.request("/absences?justifiee=0")[1])

    def test_justifying_attendance_preserves_duration_and_removes_alert(self):
        route = "/etudiants/1/absences?annee=2026-2027"
        self.assertIn("Seuil de suivi atteint", self.request(route)[1])
        with closing(connect(self.path)) as db:
            absence = db.execute("SELECT * FROM absences WHERE justifiee = 0 ORDER BY id LIMIT 1").fetchone()
        form = self.attendance(
            module_id=str(absence["module_id"]), jour=absence["jour"], debut="09:00",
            heures="3", justifiee="1", motif="Justificatif reçu",
        )
        self.assertEqual(self.submit(f"/absences/{absence['id']}/modifier", form)[0], 303)
        _, body, _ = self.request(route)
        self.assertNotIn("Seuil de suivi atteint", body)
        self.assertIn("8,0 h au total, dont 3,0 h non justifiées", body)

    def test_attendance_validation_and_enrollment_scope(self):
        route = "/etudiants/1/absences?annee=2026-2027"
        for values in (
            self.attendance(heures="NaN"), self.attendance(heures="0"),
            self.attendance(heures="1.25"), self.attendance(jour="2024-01-01"),
            self.attendance(jour="2099-12-31"), self.attendance(debut="23:30", heures="2"),
            self.attendance(justifiee="1", motif=""), self.attendance(module_id="999"),
        ):
            with self.subTest(values=values):
                self.assertEqual(self.submit(route, values)[0], 422)
        self.assertEqual(self.request("/etudiants/2/absences?annee=2026-2027")[0], 200)

    def test_agent_can_record_attendance_and_history_links_to_it(self):
        self.login("agent", "AgentDemo!2026")
        self.assertEqual(self.submit("/etudiants/1/absences?annee=2026-2027", self.attendance())[0], 303)
        self.assertIn("/etudiants/1/absences?annee=2026-2027", self.request("/etudiants/1/inscriptions")[1])
        self.assertIn("8,0 h au total", self.request("/absences?q=ETU-001&annee=2026-2027&justifiee=0")[1])

    def test_pilotage_uses_complete_bulletins_and_cohort_ranks(self):
        fields = {"annee": "2026-2027", "filiere": "Informatique", "niveau": "S5"}
        self.assertEqual(self.submit("/etudiants/2/inscriptions", fields)[0], 303)
        route = "/pilotage?annee=2026-2027&filiere=Informatique&niveau=S5"
        _, body, _ = self.request(route)
        self.assertIn("100.0 %", body)
        self.assertIn("3 note(s) manquante(s)", body)
        self.assertIn("6,0 h non justifiées", body)
        self.assertIn('<td>1</td><td>ETU-001</td>', body)
        self.assertNotIn('<td>2</td><td>ETU-002</td>', body)
        with closing(connect(self.path)) as db, db:
            db.execute("INSERT INTO notes SELECT 2, annee, module_id, centiemes FROM notes WHERE etudiant_id = 1")
        body = self.request(route)[1]
        self.assertIn('<td>1</td><td>ETU-002</td>', body)

    def test_module_with_only_attendance_is_protected(self):
        with closing(connect(self.path)) as db, db:
            db.execute("DELETE FROM notes")
        self.assertEqual(self.request("/modules/1/modifier")[0], 409)
        self.assertEqual(self.request("/modules/1/supprimer")[0], 409)
