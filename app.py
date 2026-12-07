"""Application de démonstration du service de scolarité."""

import argparse
import csv
import getpass
import hmac
import os
import re
import secrets
import sqlite3
from collections import Counter
from contextlib import closing
from html import escape
from io import StringIO
from pathlib import Path
from socketserver import ThreadingMixIn
from urllib.parse import parse_qs, urlencode, urlsplit
from wsgiref.simple_server import WSGIServer, make_server

from pedagogie import handle_academics, initialize_academics, suggested_year, year_is_valid
from securite import current_account, hash_password, initialize_security, migrate_account_roles, secure_application
from importation import handle_import
from suivi import handle_followup, initialize_attendance
from portail import handle_portal, initialize_portal

ROOT = Path(__file__).resolve().parent
FIELDS = {
    "matricule": ("Matricule", 24, "ETU-003"),
    "nom": ("Nom", 80, "El Amrani"),
    "prenom": ("Prénom", 80, "Lina"),
    "filiere": ("Filière", 80, "Informatique"),
    "niveau": ("Niveau", 30, "S5"),
}
DEMO = [
    ("ETU-001", "El Amrani", "Lina", "Informatique", "S5"),
    ("ETU-002", "El Amrani", "Lina", "Mathématiques", "S3"),
    ("ETU-004", "Benali", "Adam", "Gestion", "S1"),
    ("ETU-005", "Alaoui", "Yasmine", "Informatique", "S5"),
    ("ETU-006", "Bennis", "Mehdi", "Informatique", "S3"),
    ("ETU-007", "Idrissi", "Nour", "Mathématiques", "S3"),
    ("ETU-008", "Tazi", "Amine", "Gestion", "S5"),
    ("ETU-009", "Fassi", "Salma", "Physique", "S1"),
    ("ETU-010", "Cherkaoui", "Ilyas", "Physique", "S3"),
    ("ETU-011", "Rami", "Inès", "Informatique", "S1"),
    ("ETU-012", "Mansouri", "Omar", "Gestion", "S3"),
    ("ETU-013", "Azizi", "Meryem", "Mathématiques", "S5"),
]


class DemoServer(ThreadingMixIn, WSGIServer):
    """Servir les requêtes même si un navigateur garde une connexion inactive."""

    daemon_threads = True

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(10)
        return connection, address


def connect(path):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def init_db(path, seed=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(path)) as db, db:
        migrate_account_roles(db)
        db.execute("""
            CREATE TABLE IF NOT EXISTS etudiants (
                id INTEGER PRIMARY KEY,
                matricule TEXT NOT NULL COLLATE NOCASE UNIQUE,
                nom TEXT NOT NULL,
                prenom TEXT NOT NULL,
                filiere TEXT NOT NULL,
                niveau TEXT NOT NULL
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS inscriptions (
                etudiant_id INTEGER NOT NULL REFERENCES etudiants(id) ON DELETE RESTRICT,
                annee TEXT NOT NULL,
                filiere TEXT NOT NULL,
                niveau TEXT NOT NULL,
                PRIMARY KEY (etudiant_id, annee)
            )
        """)
        if seed:
            db.executemany(
                "INSERT INTO etudiants (matricule, nom, prenom, filiere, niveau) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT(matricule) DO NOTHING", DEMO,
            )
            db.executemany("""
                INSERT INTO inscriptions (etudiant_id, annee, filiere, niveau)
                SELECT id, ?, ?, ? FROM etudiants WHERE matricule = ?
                ON CONFLICT(etudiant_id, annee) DO NOTHING
            """, [
                ("2025-2026", "Informatique", "S3", "ETU-001"),
                ("2026-2027", "Informatique", "S5", "ETU-001"),
                ("2025-2026", "Gestion", "S1", "ETU-004"),
            ])
        initialize_security(db, seed)
        initialize_academics(db, seed)
        initialize_attendance(db, seed)
        initialize_portal(db, seed)


def page(title, content):
    account = current_account.get()
    navigation = '<a href="/connexion">Connexion</a>'
    if account:
        admin = ""
        if account["role"] == "admin":
            admin = '<a href="/modules">Modules</a><a href="/importer">Import CSV</a><a href="/utilisateurs">Comptes</a><a href="/journal">Journal</a>'
        navigation = f"""<a href="/tableau-de-bord">Accueil</a><a href="/">Étudiants</a>
<a href="/inscriptions">Inscriptions</a><a href="/resultats">Résultats</a>
<a href="/absences">Absences</a><a href="/pilotage">Pilotage</a>
<a href="/demandes">Documents</a>
<a href="/statistiques">Statistiques</a>{admin}<a href="/compte">Mon compte</a>
<form class="logout" action="/deconnexion" method="post">
<input type="hidden" name="token" value="{account['csrf']}"><button>Déconnexion</button></form>"""
        if account["role"] == "etudiant":
            navigation = f"""<a href="/espace-etudiant">Mon espace</a><a href="/espace-etudiant/notes">Mes notes</a>
<a href="/espace-etudiant/absences">Mes absences</a><a href="/espace-etudiant/documents">Mes documents</a>
<a href="/compte">Mon compte</a><form class="logout" action="/deconnexion" method="post">
<input type="hidden" name="token" value="{account['csrf']}"><button>Déconnexion</button></form>"""
    return f"""<!doctype html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)} · Scolarité</title>
<link rel="stylesheet" href="/style.css"></head><body>
<header><div class="wrap masthead"><a class="brand" href="/">Scolarité</a>
<nav aria-label="Navigation principale">{navigation}</nav>
</div></header>
<main class="wrap">{content}</main>
<footer class="wrap">Environnement de démonstration · Fiches fictives</footer>
</body></html>"""


def filter_select(key, label, students, selected):
    values = sorted({student[key] for student in students}, key=str.casefold)
    options = ['<option value="">Tous</option>']
    for value in values:
        text = escape(value)
        selection = " selected" if value == selected else ""
        options.append(f'<option value="{text}"{selection}>{text}</option>')
    return (
        f'<div><label for="{key}">{label}</label><select id="{key}" name="{key}">'
        f'{"".join(options)}</select></div>'
    )


def filter_students(students, q, nom, filiere, niveau):
    matricule_query = q.upper()
    name_query = " ".join(nom.casefold().split())
    return [
        student for student in students
        if matricule_query in student["matricule"]
        and (not filiere or student["filiere"] == filiere)
        and (not niveau or student["niveau"] == niveau)
        and (
            name_query in f'{student["nom"]} {student["prenom"]}'.casefold()
            or name_query in f'{student["prenom"]} {student["nom"]}'.casefold()
        )
    ]


def listing(students, rows, filters, notice):
    query = filters["q"]
    name = filters["nom"]
    filiere = filters["filiere"]
    niveau = filters["niveau"]
    export_url = escape("/etudiants.csv?" + urlencode(filters))
    messages = {"added": "Fiche enregistrée.", "edited": "Fiche mise à jour.", "deleted": "Fiche supprimée.", "imported": "Le lot CSV a été importé."}
    banner = f'<p class="notice" role="status">{messages[notice]}</p>' if notice in messages else ""
    body = []
    for student in rows:
        student_id = student["id"]
        cells = "".join(f"<td>{escape(student[key])}</td>" for key in FIELDS)
        delete_link = ""
        account = current_account.get()
        if account and account["role"] == "admin":
            delete_link = f'<a href="/etudiants/{student_id}/supprimer">Supprimer</a>'
        body.append(
            f'<tr>{cells}<td class="actions"><a href="/etudiants/{student_id}/inscriptions">Parcours</a>'
            f'<a href="/etudiants/{student_id}/notes">Notes</a>'
            f'<a href="/etudiants/{student_id}/absences">Absences</a>'
            f'<a href="/etudiants/{student_id}/modifier">Modifier</a>'
            f'{delete_link}</td></tr>'
        )
    if not body:
        body.append('<tr><td colspan="6">Aucune fiche trouvée.</td></tr>')
    headings = "".join(f'<th scope="col">{label}</th>' for label, _, _ in FIELDS.values())
    return page("Registre", f"""
<p class="eyebrow">Service de scolarité</p>
<div class="intro"><div><h1>Registre des étudiants</h1>
<p>Inscrivez un étudiant ou retrouvez sa fiche par matricule, nom ou prénom.</p></div>
<a class="button" href="/etudiants/nouveau">Ajouter un étudiant</a></div>
{banner}
<section class="panel" aria-label="Liste des étudiants">
<form class="search" action="/" method="get">
<div class="search-fields">
<div><label for="q">Matricule</label>
<input id="q" name="q" value="{escape(query)}" placeholder="ETU-001" maxlength="24"></div>
<div><label for="nom">Nom ou prénom</label>
<input id="nom" name="nom" value="{escape(name)}" placeholder="Lina El Amrani" maxlength="161"></div>
{filter_select("filiere", "Filière", students, filiere)}
{filter_select("niveau", "Niveau", students, niveau)}
</div>
<div class="actions"><button type="submit">Rechercher</button><a href="/">Réinitialiser</a></div>
</form>
<div class="results"><p class="count">{len(rows)} fiche(s)</p>
<a href="{export_url}">Exporter les résultats en CSV</a></div>
<div class="table-scroll"><table><thead><tr>{headings}<th scope="col">Actions</th></tr></thead>
<tbody>{''.join(body)}</tbody></table></div></section>""")


def statistics(students):
    tables = []
    for key, heading in (("filiere", "Filière"), ("niveau", "Niveau")):
        counts = Counter(student[key] for student in students)
        rows = "".join(
            f'<tr><th scope="row">{escape(label)}</th><td>{counts[label]}</td></tr>'
            for label in sorted(counts, key=str.casefold)
        ) or '<tr><td colspan="2">Aucune fiche enregistrée.</td></tr>'
        tables.append(f"""
<section class="panel"><h2>Par {heading.lower()}</h2>
<table><thead><tr><th scope="col">{heading}</th><th scope="col">Étudiants</th></tr></thead>
<tbody>{rows}</tbody></table></section>""")
    return page("Statistiques", f"""
<p class="eyebrow">Service de scolarité</p>
<h1>Statistiques du registre</h1>
<p><strong>{len(students)}</strong> fiche(s) dans le registre.</p>
<div class="statistics">{''.join(tables)}</div>""")


def enrollment_table(enrollments, show_student=False):
    student_heading = '<th scope="col">Étudiant</th>' if show_student else ""
    rows = []
    for enrollment in enrollments:
        student_cell = ""
        if show_student:
            student_id = enrollment["etudiant_id"]
            student_name = escape(f'{enrollment["matricule"]} · {enrollment["prenom"]} {enrollment["nom"]}')
            student_cell = f'<td><a href="/etudiants/{student_id}/inscriptions">{student_name}</a></td>'
        cells = "".join(f'<td>{escape(enrollment[key])}</td>' for key in ("annee", "filiere", "niveau"))
        result_url = f'/etudiants/{enrollment["etudiant_id"]}/notes?' + urlencode({"annee": enrollment["annee"]})
        attendance_url = f'/etudiants/{enrollment["etudiant_id"]}/absences?' + urlencode({"annee": enrollment["annee"]})
        rows.append(f'<tr>{student_cell}{cells}<td class="actions"><a href="{escape(result_url)}">Notes et bulletin</a><a href="{escape(attendance_url)}">Absences</a></td></tr>')
    if not rows:
        rows.append(f'<tr><td colspan="{5 if show_student else 4}">Aucune inscription.</td></tr>')
    return f"""<div class="table-scroll"><table><thead><tr>{student_heading}
<th scope="col">Année universitaire</th><th scope="col">Filière</th><th scope="col">Niveau</th><th scope="col">Résultats</th>
</tr></thead><tbody>{''.join(rows)}</tbody></table></div>"""


def enrollments_page(db, year):
    enrollments = db.execute("""
        SELECT inscriptions.*, matricule, nom, prenom
        FROM inscriptions JOIN etudiants ON etudiants.id = inscriptions.etudiant_id
        ORDER BY annee DESC, matricule
    """).fetchall()
    rows = [row for row in enrollments if not year or row["annee"] == year]
    return page("Inscriptions", f"""
<p class="eyebrow">Service de scolarité</p><h1>Inscriptions universitaires</h1>
<p>Ouvrez le parcours d’un étudiant depuis le registre pour ajouter une inscription.</p>
<section class="panel" aria-label="Liste des inscriptions">
<form class="actions" method="get">
{filter_select("annee", "Année universitaire", enrollments, year)}
<button type="submit">Filtrer</button><a href="/inscriptions">Réinitialiser</a></form>
<p>{len(rows)} inscription(s)</p>{enrollment_table(rows, show_student=True)}</section>""")


def enrollment_page(db, student, token, values=None, error="", added=False, continuation=""):
    enrollments = db.execute("""
        SELECT etudiant_id, annee, filiere, niveau FROM inscriptions WHERE etudiant_id = ? ORDER BY annee DESC
    """, (student["id"],)).fetchall()
    if values is None:
        values = {"annee": suggested_year(), "filiere": student["filiere"], "niveau": student["niveau"]}
    message = f'<p class="error" role="alert">{escape(error)}</p>' if error else ""
    if added:
        message = '<p class="notice" role="status">Inscription enregistrée.</p>'
    return page("Parcours étudiant", f"""
<a class="back" href="/">← Retour au registre</a>
<h1>{escape(student["prenom"])} {escape(student["nom"])}</h1>
<p>Matricule {escape(student["matricule"])}</p>
{message}
<div class="statistics">
<section class="panel"><h2>Historique des inscriptions</h2>{enrollment_table(enrollments)}</section>
<form class="panel editor" method="post"><h2>Nouvelle inscription</h2>
<input type="hidden" name="token" value="{token}"><input type="hidden" name="continuer" value="{escape(continuation)}">
<label for="annee">Année universitaire</label>
<input id="annee" name="annee" value="{escape(values["annee"])}" placeholder="2026-2027" maxlength="9" required>
<label for="filiere">Filière</label>
<input id="filiere" name="filiere" value="{escape(values["filiere"])}" maxlength="80" required>
<label for="niveau">Niveau</label>
<input id="niveau" name="niveau" value="{escape(values["niveau"])}" maxlength="30" required>
<button type="submit">Inscrire l’étudiant</button></form></div>""")


def student_csv(students):
    output = StringIO(newline="")
    output.write("\ufeff")
    writer = csv.writer(output, delimiter=";")
    writer.writerow(label for label, _, _ in FIELDS.values())
    for student in students:
        values = [student[key] for key in FIELDS]
        writer.writerow(
            "'" + value if value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(("=", "+", "-", "@")) else value
            for value in values
        )
    return output.getvalue()


def student_form(title, values, token, error=""):
    fields = "".join(
        f'<label for="{key}">{label}</label><input id="{key}" name="{key}" '
        f'value="{escape(values.get(key, ""))}" maxlength="{length}" '
        f'placeholder="{example}" required>'
        for key, (label, length, example) in FIELDS.items()
    )
    message = f'<p class="error" role="alert">{escape(error)}</p>' if error else ""
    return page(title, f"""<a class="back" href="/">← Retour au registre</a>
<h1>{title}</h1><p>Les cinq champs sont obligatoires.</p>{message}
<form class="panel editor" method="post">
<input type="hidden" name="token" value="{token}">{fields}
<div class="actions"><button type="submit">Enregistrer</button><a href="/">Annuler</a></div>
</form>""")


def validate(form):
    values = {key: form.get(key, [""])[0].strip() for key in FIELDS}
    values["matricule"] = values["matricule"].upper()
    for key, (label, limit, _) in FIELDS.items():
        if not 1 <= len(values[key]) <= limit:
            return values, f"Le champ « {label} » doit contenir entre 1 et {limit} caractères."
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9-]*", values["matricule"]):
        return values, "Le matricule doit commencer par une lettre ou un chiffre et peut contenir des tirets."
    return values, ""


def create_app(path):
    init_db(path)
    stylesheet = (ROOT / "style.css").read_bytes()
    script = (ROOT / "plateforme.js").read_bytes()
    import_key = secrets.token_bytes(32)

    def app(environ, start_response):
        token = environ.get("scolarite.csrf", "")
        def send(status, body="", content_type="text/html; charset=utf-8", extra=()):
            if isinstance(body, str):
                body = body.encode("utf-8")
            start_response(status, [
                ("Content-Type", content_type), ("Content-Length", str(len(body))),
                ("X-Content-Type-Options", "nosniff"), ("Cache-Control", "no-store"), *extra,
            ])
            return [body]

        def fail(status, message):
            return send(status, page("Scolarité", f'<h1>{message}</h1><p><a href="/">Retour au registre</a></p>'))

        def redirect(notice):
            return send("303 See Other", extra=(("Location", f"/?notice={notice}"),))

        method = environ["REQUEST_METHOD"]
        route = environ.get("PATH_INFO", "/")
        if route in {"/espace-etudiant", "/espace-etudiant/notes", "/espace-etudiant/absences", "/espace-etudiant/documents", "/demandes"} or re.fullmatch(r"/demandes/[0-9]{1,19}/traiter", route) or re.fullmatch(r"/documents/[0-9]{1,19}/imprimer", route):
            with closing(connect(path)) as db, db:
                return handle_portal(environ, db, page, send)
        if route == "/importer":
            environ["scolarite.import_key"] = import_key
            with closing(connect(path)) as db, db:
                return handle_import(environ, db, page, send, validate)
        if route in {"/absences", "/pilotage"} or re.fullmatch(r"/absences/[0-9]{1,19}/modifier", route) or re.fullmatch(r"/etudiants/[0-9]{1,19}/absences", route):
            with closing(connect(path)) as db, db:
                return handle_followup(environ, db, page, send)
        if route in {"/tableau-de-bord", "/modules", "/resultats"} or re.fullmatch(r"/modules/[0-9]{1,19}/(modifier|supprimer)", route) or re.fullmatch(r"/etudiants/[0-9]{1,19}/(notes|bulletin)", route):
            with closing(connect(path)) as db, db:
                return handle_academics(environ, db, page, send)
        if method == "GET":
            if route == "/style.css":
                return send("200 OK", stylesheet, "text/css; charset=utf-8")
            if route == "/plateforme.js":
                return send("200 OK", script, "text/javascript; charset=utf-8")
            if route == "/health":
                try:
                    with closing(connect(path)) as db:
                        db.execute("SELECT id FROM etudiants LIMIT 1").fetchone()
                        db.execute("SELECT etudiant_id FROM inscriptions LIMIT 1").fetchone()
                        db.execute("SELECT id FROM utilisateurs LIMIT 1").fetchone()
                        db.execute("SELECT id FROM modules LIMIT 1").fetchone()
                        db.execute("SELECT module_id FROM notes LIMIT 1").fetchone()
                        db.execute("SELECT empreinte FROM sessions LIMIT 1").fetchone()
                        db.execute("SELECT id FROM journal LIMIT 1").fetchone()
                        db.execute("SELECT id FROM absences LIMIT 1").fetchone()
                        db.execute("SELECT utilisateur_id FROM profils_etudiants LIMIT 1").fetchone()
                        db.execute("SELECT id FROM demandes_documents LIMIT 1").fetchone()
                except sqlite3.Error:
                    return send("503 Service Unavailable", '{"status":"unavailable"}', "application/json")
                return send("200 OK", '{"status":"ok"}', "application/json")
            if route == "/inscriptions":
                params = parse_qs(environ.get("QUERY_STRING", ""))
                with closing(connect(path)) as db:
                    return send("200 OK", enrollments_page(db, params.get("annee", [""])[0].strip()[:9]))
            if route in {"/", "/statistiques", "/etudiants.csv"}:
                with closing(connect(path)) as db:
                    students = db.execute("SELECT * FROM etudiants ORDER BY matricule").fetchall()
                if route == "/statistiques":
                    return send("200 OK", statistics(students))
                params = parse_qs(environ.get("QUERY_STRING", ""))
                filters = {
                    key: params.get(key, [""])[0].strip()[:limit]
                    for key, limit in (("q", 24), ("nom", 161), ("filiere", 80), ("niveau", 30))
                }
                rows = filter_students(students, **filters)
                if route == "/etudiants.csv":
                    return send("200 OK", student_csv(rows), "text/csv; charset=utf-8",
                                (("Content-Disposition", 'attachment; filename="etudiants.csv"'),))
                return send("200 OK", listing(students, rows, filters, params.get("notice", [""])[0]))

        match = re.fullmatch(r"/etudiants/([0-9]{1,19})/(modifier|supprimer|inscriptions)", route)
        if route != "/etudiants/nouveau" and not match:
            return fail("404 Not Found", "Page introuvable")
        if method not in {"GET", "POST"}:
            return send("405 Method Not Allowed", extra=(("Allow", "GET, POST"),))

        form = {}
        if method == "POST":
            origin = environ.get("HTTP_ORIGIN")
            if origin and urlsplit(origin).netloc != environ.get("HTTP_HOST"):
                return fail("403 Forbidden", "Origine de la requête refusée")
            try:
                length = int(environ.get("CONTENT_LENGTH") or 0)
                if not 0 <= length <= 8192:
                    return fail("413 Content Too Large", "Formulaire trop volumineux")
                form = parse_qs(environ["wsgi.input"].read(length).decode("utf-8"), max_num_fields=12)
            except ValueError:
                return fail("400 Bad Request", "Formulaire illisible")
            if not hmac.compare_digest(form.get("token", [""])[0].encode("utf-8"), token.encode("ascii")):
                return fail("403 Forbidden", "Rechargez la page avant de réessayer")

        with closing(connect(path)) as db, db:
            student = None
            if match:
                student = db.execute("SELECT * FROM etudiants WHERE id = ?", (match[1],)).fetchone()
                if student is None:
                    return fail("404 Not Found", "Fiche introuvable")
            if match and match[2] == "inscriptions":
                params = parse_qs(environ.get("QUERY_STRING", ""))
                continuation = (form if method == "POST" else params).get("continuer", [""])[0]
                if continuation not in {"notes", "bulletin", "absences"}:
                    continuation = ""
                if method == "GET":
                    added = params.get("notice") == ["added"]
                    selected_year = params.get("annee", [""])[0]
                    values = {"annee": selected_year if year_is_valid(selected_year) else suggested_year(),
                              "filiere": student["filiere"], "niveau": student["niveau"]}
                    return send("200 OK", enrollment_page(db, student, token, values, added=added, continuation=continuation))
                values = {key: form.get(key, [""])[0].strip() for key in ("annee", "filiere", "niveau")}
                year = re.fullmatch(r"([1-9][0-9]{3})-([1-9][0-9]{3})", values["annee"])
                if not year or int(year[2]) != int(year[1]) + 1:
                    return send("422 Unprocessable Content", enrollment_page(
                        db, student, token, values, "Indiquez deux années consécutives, par exemple 2026-2027.", continuation=continuation
                    ))
                if any(not 1 <= len(values[key]) <= FIELDS[key][1] for key in ("filiere", "niveau")):
                    return send("422 Unprocessable Content", enrollment_page(
                        db, student, token, values, "Vérifiez la filière et le niveau.", continuation=continuation
                    ))
                result = db.execute("""
                    INSERT INTO inscriptions (etudiant_id, annee, filiere, niveau) VALUES (?, ?, ?, ?)
                    ON CONFLICT(etudiant_id, annee) DO NOTHING
                """, (student["id"], values["annee"], values["filiere"], values["niveau"]))
                if not result.rowcount:
                    return send("409 Conflict", enrollment_page(
                        db, student, token, values, "Cet étudiant est déjà inscrit pour cette année.", continuation=continuation
                    ))
                db.commit()
                if continuation:
                    target = f"/etudiants/{student['id']}/{continuation}?" + urlencode({"annee": values["annee"]})
                    return send("303 See Other", extra=(("Location", target),))
                return send("303 See Other", extra=(("Location", f"{route}?notice=added"),))
            if match and match[2] == "supprimer":
                if db.execute("SELECT 1 FROM inscriptions WHERE etudiant_id = ?", (student["id"],)).fetchone():
                    return fail("409 Conflict", "Cette fiche possède un historique d’inscriptions.")
                if db.execute("SELECT 1 FROM profils_etudiants WHERE etudiant_id = ?", (student["id"],)).fetchone():
                    return fail("409 Conflict", "Cette fiche est liée à un compte étudiant.")
                if method == "GET":
                    return send("200 OK", page("Supprimer", f"""
<a class="back" href="/">← Retour au registre</a>
<h1>Supprimer la fiche</h1>
<p>Confirmer la suppression de {escape(student['prenom'])} {escape(student['nom'])}
({escape(student['matricule'])}) ?</p>
<form class="actions" method="post"><input type="hidden" name="token" value="{token}">
<button class="danger" type="submit">Confirmer la suppression</button><a href="/">Annuler</a></form>"""))
                result = db.execute("""
                    DELETE FROM etudiants WHERE id = ?
                    AND NOT EXISTS (SELECT 1 FROM inscriptions WHERE etudiant_id = etudiants.id)
                """, (student["id"],))
                if not result.rowcount:
                    return fail("409 Conflict", "La fiche a changé. Rechargez le registre.")
                db.commit()
                return redirect("deleted")

            title = "Modifier la fiche" if student else "Nouvel étudiant"
            if method == "GET":
                return send("200 OK", student_form(title, dict(student) if student else {}, token))
            values, error = validate(form)
            if error:
                return send("422 Unprocessable Content", student_form(title, values, token, error))
            fields = tuple(values.values())
            try:
                if student:
                    result = db.execute(
                        "UPDATE etudiants SET matricule=?, nom=?, prenom=?, filiere=?, niveau=? WHERE id=?",
                        (*fields, student["id"]),
                    )
                    if not result.rowcount:
                        return fail("404 Not Found", "Fiche introuvable")
                else:
                    db.execute(
                        "INSERT INTO etudiants (matricule, nom, prenom, filiere, niveau) VALUES (?, ?, ?, ?, ?)",
                        fields,
                    )
                db.commit()
            except sqlite3.IntegrityError as exc:
                if exc.sqlite_errorcode != sqlite3.SQLITE_CONSTRAINT_UNIQUE:
                    raise
                return send("409 Conflict", student_form(title, values, token, "Ce matricule est déjà utilisé."))
            return redirect("edited" if student else "added")

    return secure_application(app, path, connect, page)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    parser.add_argument("--port", default=int(os.environ.get("PORT", "8000")), type=int)
    parser.add_argument("--db", default=os.environ.get("STUDENT_DB", ROOT / "data" / "etudiants.db"), type=Path)
    parser.add_argument("--seed", action="store_true", help="Ajouter des fiches fictives au démarrage.")
    parser.add_argument("--create-admin", action="store_true", help="Créer le premier administrateur, puis quitter.")
    args = parser.parse_args()
    if args.create_admin:
        init_db(args.db)
        with closing(connect(args.db)) as db, db:
            if db.execute("SELECT 1 FROM utilisateurs WHERE role = 'admin' AND actif = 1").fetchone():
                parser.error("Un administrateur existe déjà. Utilisez la page Comptes.")
            login = input("Identifiant administrateur : ").strip().lower()
            password = getpass.getpass("Mot de passe (12 à 128 caractères) : ")
            confirmation = getpass.getpass("Confirmer le mot de passe : ")
            if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{2,39}", login) or not 12 <= len(password) <= 128 or password != confirmation:
                parser.error("Identifiant ou mot de passe invalide. Les deux saisies doivent correspondre.")
            try:
                db.execute("INSERT INTO utilisateurs (identifiant, nom, mot_de_passe, role) VALUES (?, ?, ?, 'admin')",
                           (login, "Administrateur", hash_password(password)))
            except sqlite3.IntegrityError:
                parser.error("Cet identifiant existe déjà.")
        print("Administrateur créé. Vous pouvez démarrer le serveur.")
        parser.exit()
    if args.seed:
        init_db(args.db, seed=True)
    with make_server(args.host, args.port, create_app(args.db), server_class=DemoServer) as server:
        print(f"Scolarité · http://{args.host}:{args.port}", flush=True)
        server.serve_forever()
