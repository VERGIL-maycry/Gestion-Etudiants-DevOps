"""Espace étudiant personnel et demandes de documents."""

import json
import re
import sqlite3
from html import escape
from urllib.parse import parse_qs, urlencode

from pedagogie import assessment, average_text, format_mark
from securite import hash_password, read_form
from suivi import attendance_rows, clock, hours

DOCUMENT_TYPES = {"attestation": "Attestation d’inscription", "releve": "Relevé de notes"}
DOCUMENT_STATES = {"en_attente": "En attente", "approuvee": "Disponible", "refusee": "Refusée"}


def initialize_portal(db, seed):
    db.execute("""CREATE TABLE IF NOT EXISTS demandes_documents (
        id INTEGER PRIMARY KEY,
        etudiant_id INTEGER NOT NULL, annee TEXT NOT NULL,
        type TEXT NOT NULL CHECK (type IN ('attestation', 'releve')),
        etat TEXT NOT NULL DEFAULT 'en_attente' CHECK (etat IN ('en_attente', 'approuvee', 'refusee')),
        cree_le TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now')),
        traite_par INTEGER REFERENCES utilisateurs(id) ON DELETE RESTRICT,
        traite_le TEXT, reponse TEXT NOT NULL DEFAULT '', contenu TEXT,
        FOREIGN KEY (etudiant_id, annee) REFERENCES inscriptions(etudiant_id, annee) ON DELETE RESTRICT,
        CHECK (etat != 'approuvee' OR contenu IS NOT NULL))""")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS demande_document_active
        ON demandes_documents(etudiant_id, annee, type) WHERE etat IN ('en_attente', 'approuvee')""")
    if seed:
        student = db.execute("SELECT * FROM etudiants WHERE matricule = 'ETU-001'").fetchone()
        if student and not db.execute("SELECT 1 FROM utilisateurs WHERE identifiant = 'etudiant'").fetchone() and not db.execute("SELECT 1 FROM profils_etudiants WHERE etudiant_id = ?", (student["id"],)).fetchone():
            user = db.execute("""INSERT INTO utilisateurs (identifiant, nom, mot_de_passe, role)
                VALUES ('etudiant', ?, ?, 'etudiant')""",
                (student["prenom"] + " " + student["nom"], hash_password("EtudiantDemo!2026")))
            db.execute("INSERT INTO profils_etudiants VALUES (?, ?)", (user.lastrowid, student["id"]))


def personal_marks(result):
    rows = []
    for module in result["modules"]:
        mark = "Non saisie" if module["centiemes"] is None else format_mark(module["centiemes"])
        rows.append(f'<tr><td>{escape(module["code"])}</td><td>{escape(module["libelle"])}</td><td>{module["coefficient"]}</td><td>{mark}</td></tr>')
    label = "Moyenne générale" if result["complet"] else "Moyenne provisoire"
    return f"""<section class="panel"><h2>Mes résultats</h2><div class="table-scroll"><table>
<thead><tr><th>Code</th><th>Module</th><th>Coefficient</th><th>Note /20</th></tr></thead>
<tbody>{''.join(rows) or '<tr><td colspan="4">Aucun module pour cette inscription.</td></tr>'}</tbody></table></div>
<div class="result-summary"><div><span>{label}</span><strong>{average_text(result)} /20</strong></div>
<div><span>Notes saisies</span><strong>{result['saisies']} / {len(result['modules'])}</strong></div>
<div><span>Résultat</span><strong>{result['decision']}</strong></div></div>
<p class="help">Les notes manquantes laissent le résultat en attente. La règle du projet valide une moyenne complète non arrondie d’au moins 10/20, sans note éliminatoire.</p></section>"""


def personal_attendance(db, student_id, year):
    rows = attendance_rows(db, student_id, year)
    total = sum(row["minutes"] for row in rows)
    unjustified = sum(row["minutes"] for row in rows if not row["justifiee"])
    body = "".join(f"""<tr><td>{escape(row['jour'])}</td><td>{clock(row['debut'])}–{clock(row['debut'] + row['minutes'])}</td>
<td>{escape(row['code'])}</td><td>{hours(row['minutes'])} h</td><td>{"Justifiée" if row['justifiee'] else "Non justifiée"}</td><td>{escape(row['motif'])}</td></tr>""" for row in rows)
    return f"""<section class="panel"><h2>Mes absences</h2><p>{hours(total)} h au total, dont {hours(unjustified)} h non justifiées.</p>
<div class="table-scroll"><table><thead><tr><th>Date</th><th>Horaire</th><th>Module</th><th>Durée</th><th>État</th><th>Motif</th></tr></thead>
<tbody>{body or '<tr><td colspan="6">Aucune absence pour cette année.</td></tr>'}</tbody></table></div>
<p class="help">Pour faire vérifier une absence ou transmettre un justificatif, contactez votre service de scolarité.</p></section>"""


def document_snapshot(db, request):
    student = db.execute("SELECT * FROM etudiants WHERE id = ?", (request["etudiant_id"],)).fetchone()
    result = assessment(db, request["etudiant_id"], request["annee"])
    if not student or not result:
        raise ValueError("L’inscription n’est plus disponible.")
    if request["type"] == "releve" and not result["complet"]:
        raise ValueError("Le relevé exige un bulletin complet. Vérifiez les notes avant d’approuver.")
    return json.dumps({
        "version": 1, "matricule": student["matricule"], "nom": student["nom"], "prenom": student["prenom"],
        "annee": request["annee"], "filiere": result["inscription"]["filiere"], "niveau": result["inscription"]["niveau"],
        "modules": [dict(module) for module in result["modules"]] if request["type"] == "releve" else [],
        "moyenne": average_text(result) if request["type"] == "releve" else None,
        "decision": result["decision"] if request["type"] == "releve" else None,
    }, ensure_ascii=False)


def printable_document(request, page, return_url):
    snapshot = json.loads(request["contenu"])
    title = DOCUMENT_TYPES[request["type"]]
    body = f"""<p>La fiche de <strong>{escape(snapshot['prenom'])} {escape(snapshot['nom'])}</strong>,
matricule <strong>{escape(snapshot['matricule'])}</strong>, comporte une inscription pour l’année
<strong>{escape(snapshot['annee'])}</strong> en <strong>{escape(snapshot['filiere'])}</strong>,
niveau <strong>{escape(snapshot['niveau'])}</strong>.</p>"""
    if request["type"] == "releve":
        rows = "".join(f'<tr><td>{escape(module["code"])}</td><td>{escape(module["libelle"])}</td><td>{module["coefficient"]}</td><td>{format_mark(module["centiemes"])}</td></tr>' for module in snapshot["modules"])
        body += f"""<table><thead><tr><th>Code</th><th>Module</th><th>Coefficient</th><th>Note /20</th></tr></thead><tbody>{rows}</tbody></table>
<div class="result-summary"><div><span>Moyenne générale</span><strong>{escape(snapshot['moyenne'])} /20</strong></div>
<div><span>Résultat</span><strong>{escape(snapshot['decision'])}</strong></div></div>"""
    return page(title, f"""<p class="no-print"><a href="{return_url}">Retour aux documents</a></p>
<section class="panel document"><p class="eyebrow">Document pédagogique de démonstration</p><h1>{title}</h1>
<p>Référence DOC-{request['id']:06d} — Émis le {escape(request['traite_le'])} UTC</p>{body}
<p class="help">Les informations correspondent à la validation de la demande. Document de démonstration sans signature officielle.</p></section>
<p class="print-hint">Utilisez Ctrl+P pour imprimer ou enregistrer ce document au format PDF.</p>""")


def handle_portal(environ, db, page, send):
    route, method = environ.get("PATH_INFO", "/"), environ["REQUEST_METHOD"]
    account = environ["scolarite.account"]
    token = environ["scolarite.csrf"]
    params = parse_qs(environ.get("QUERY_STRING", ""))

    def fail(status, message):
        return send(status, page("Documents", f"<h1>{escape(message)}</h1>"))

    def redirect(target):
        db.commit()
        return send("303 See Other", extra=(("Location", target),))

    print_route = re.fullmatch(r"/documents/([0-9]{1,19})/imprimer", route)
    if print_route:
        if method != "GET":
            return fail("405 Method Not Allowed", "Le document est en lecture seule")
        request = db.execute("SELECT * FROM demandes_documents WHERE id = ?", (print_route[1],)).fetchone()
        if not request or (account["role"] == "etudiant" and request["etudiant_id"] != account["etudiant_id"]):
            return fail("404 Not Found", "Document introuvable")
        if request["etat"] != "approuvee":
            return fail("409 Conflict", "Le document doit être approuvé avant impression")
        return_url = "/espace-etudiant/documents" if account["role"] == "etudiant" else "/demandes?etat=approuvee"
        return send("200 OK", printable_document(request, page, return_url))

    staff_route = re.fullmatch(r"/demandes/([0-9]{1,19})/traiter", route)
    if route == "/demandes" or staff_route:
        if account["role"] not in {"admin", "agent"}:
            return fail("403 Forbidden", "Accès réservé au service de scolarité")
        if staff_route:
            request = db.execute("""SELECT demandes_documents.*, matricule, nom, prenom
                FROM demandes_documents JOIN etudiants ON etudiants.id = demandes_documents.etudiant_id
                WHERE demandes_documents.id = ?""", (staff_route[1],)).fetchone()
            if not request:
                return fail("404 Not Found", "Demande introuvable")
            if request["etat"] != "en_attente":
                return fail("409 Conflict", "Cette demande a déjà été traitée")
            error, status = "", "200 OK"
            if method == "POST":
                db.execute("BEGIN IMMEDIATE")
                form = read_form(environ)
                decision, reply = form.get("decision", ""), form.get("reponse", "").strip()
                if decision not in {"approuvee", "refusee"} or len(reply) > 500 or (decision == "refusee" and not reply):
                    error, status = "Choisissez une décision et indiquez un motif en cas de refus (500 caractères maximum).", "422 Unprocessable Content"
                else:
                    content = None
                    try:
                        if decision == "approuvee":
                            content = document_snapshot(db, request)
                    except ValueError as exc:
                        error, status = str(exc), "409 Conflict"
                    if not error:
                        update = db.execute("""UPDATE demandes_documents SET etat=?, reponse=?, contenu=?,
                            traite_par=?, traite_le=strftime('%Y-%m-%d %H:%M:%S', 'now')
                            WHERE id=? AND etat='en_attente'""",
                            (decision, reply, content, account["utilisateur_id"], request["id"]))
                        if not update.rowcount:
                            return fail("409 Conflict", "Un autre agent a déjà traité cette demande")
                        return redirect("/demandes?etat=en_attente")
            message = f'<p class="error" role="alert">{escape(error)}</p>' if error else ""
            return send(status, page("Traiter une demande", f"""<a class="back" href="/demandes">Toutes les demandes</a>
<h1>{DOCUMENT_TYPES[request['type']]}</h1><p>{escape(request['matricule'])} — {escape(request['prenom'])} {escape(request['nom'])}, {escape(request['annee'])}</p>
<section class="panel">{message}<form class="editor" method="post"><input type="hidden" name="token" value="{token}">
<label for="decision">Décision</label><select id="decision" name="decision"><option value="approuvee">Approuver et générer</option><option value="refusee">Refuser avec un motif</option></select>
<label for="reponse">Réponse à l’étudiant</label><textarea id="reponse" name="reponse" maxlength="500" rows="4"></textarea>
<p>Une approbation fige les informations du document. Un relevé de notes exige un bulletin complet.</p><button>Confirmer la décision</button></form></section>"""))
        if method != "GET":
            return fail("405 Method Not Allowed", "Méthode refusée")
        state = params.get("etat", ["en_attente"])[0]
        requests = db.execute("""SELECT demandes_documents.*, matricule, nom, prenom
            FROM demandes_documents JOIN etudiants ON etudiants.id = demandes_documents.etudiant_id
            ORDER BY demandes_documents.id DESC""").fetchall()
        rows = []
        for request in requests:
            if state in DOCUMENT_STATES and request["etat"] != state:
                continue
            action = ""
            if request["etat"] == "en_attente":
                action = f'<a href="/demandes/{request["id"]}/traiter">Traiter la demande</a>'
            elif request["etat"] == "approuvee":
                action = f'<a href="/documents/{request["id"]}/imprimer">Document</a>'
            rows.append(f'<tr><td>DOC-{request["id"]:06d}</td><td>{escape(request["matricule"])}</td><td>{escape(request["prenom"])} {escape(request["nom"])}</td><td>{escape(request["annee"])}</td><td>{DOCUMENT_TYPES[request["type"]]}</td><td>{DOCUMENT_STATES[request["etat"]]}</td><td>{action}</td></tr>')
        options = '<option value="tous">Tous les états</option>' + "".join(f'<option value="{value}" {"selected" if state == value else ""}>{label}</option>' for value, label in DOCUMENT_STATES.items())
        return send("200 OK", page("Demandes de documents", f"""<h1>Demandes de documents</h1>
<p>Traitez les demandes des étudiants et générez les documents validés.</p><section class="panel"><form class="actions" method="get">
<label for="etat">État</label><select id="etat" name="etat">{options}</select><button>Filtrer</button></form>
<div class="table-scroll section-gap"><table><thead><tr><th>Référence</th><th>Matricule</th><th>Étudiant</th><th>Année</th><th>Document</th><th>État</th><th>Action</th></tr></thead><tbody>{''.join(rows) or '<tr><td colspan="7">Aucune demande dans cette sélection.</td></tr>'}</tbody></table></div></section>"""))

    if account["role"] != "etudiant":
        return fail("403 Forbidden", "Cet espace est réservé aux comptes étudiants")
    student_id = account["etudiant_id"]
    student = db.execute("SELECT * FROM etudiants WHERE id = ?", (student_id,)).fetchone()
    if student is None:
        return fail("404 Not Found", "Fiche étudiante introuvable")
    enrollments = db.execute("SELECT * FROM inscriptions WHERE etudiant_id = ? ORDER BY annee DESC", (student_id,)).fetchall()
    year = params.get("annee", [enrollments[0]["annee"] if enrollments else ""])[0].strip()[:9]
    result = assessment(db, student_id, year) if year else None
    if year and not result:
        return fail("404 Not Found", "Aucune inscription personnelle pour cette année")
    if method == "POST" and route != "/espace-etudiant/documents":
        return fail("405 Method Not Allowed", "Les notes et absences sont en lecture seule")
    error, status = "", "200 OK"
    if route == "/espace-etudiant/documents" and method == "POST":
        form = read_form(environ)
        kind = form.get("type", "")
        if not result or kind not in DOCUMENT_TYPES:
            error, status = "Choisissez une inscription et un type de document valides.", "422 Unprocessable Content"
        elif kind == "releve" and not result["complet"]:
            error, status = "Le relevé sera disponible à la demande lorsque toutes les notes auront été saisies.", "422 Unprocessable Content"
        else:
            try:
                db.execute("INSERT INTO demandes_documents (etudiant_id, annee, type) VALUES (?, ?, ?)", (student_id, year, kind))
                return redirect(route + "?" + urlencode({"annee": year, "notice": "sent"}))
            except sqlite3.IntegrityError:
                error, status = "Une demande de ce document existe déjà pour cette année. Consultez son état ci-dessous.", "409 Conflict"

    options = "".join(f'<option value="{escape(row["annee"])}" {"selected" if row["annee"] == year else ""}>{escape(row["annee"])}</option>' for row in enrollments)
    year_filter = f'<form method="get" class="actions section-gap"><label for="annee">Mon année universitaire</label><select id="annee" name="annee">{options}</select><button>Afficher</button></form>' if enrollments else ""
    heading = f"""<p class="eyebrow">Mon espace étudiant</p><h1>{escape(student['prenom'])} {escape(student['nom'])}</h1>
<p>Matricule {escape(student['matricule'])}</p>{year_filter}"""
    if not result:
        return send("200 OK", page("Mon espace", heading + '<section class="panel section-gap"><p>Votre fiche ne possède pas encore d’inscription. Contactez la scolarité.</p></section>'))
    if route == "/espace-etudiant/notes":
        return send("200 OK", page("Mes notes", heading + '<div class="section-gap">' + personal_marks(result) + "</div>"))
    if route == "/espace-etudiant/absences":
        return send("200 OK", page("Mes absences", heading + '<div class="section-gap">' + personal_attendance(db, student_id, year) + "</div>"))
    if route == "/espace-etudiant/documents":
        requests = db.execute("SELECT * FROM demandes_documents WHERE etudiant_id = ? ORDER BY id DESC", (student_id,)).fetchall()
        rows = []
        for request in requests:
            action = f'<a href="/documents/{request["id"]}/imprimer">Ouvrir le document</a>' if request["etat"] == "approuvee" else "—"
            rows.append(f'<tr><td>DOC-{request["id"]:06d}</td><td>{escape(request["annee"])}</td><td>{DOCUMENT_TYPES[request["type"]]}</td><td>{DOCUMENT_STATES[request["etat"]]}</td><td>{escape(request["reponse"])}</td><td>{action}</td></tr>')
        message = '<p class="notice" role="status">Votre demande a été transmise à la scolarité.</p>' if params.get("notice") == ["sent"] else ""
        if error:
            message = f'<p class="error" role="alert">{escape(error)}</p>'
        return send(status, page("Mes documents", heading + f"""{message}<section class="panel section-gap"><h2>Demander un document pour {escape(year)}</h2>
<form class="actions" method="post"><input type="hidden" name="token" value="{token}">
<label for="type">Type de document</label><select id="type" name="type"><option value="attestation">Attestation d’inscription</option><option value="releve">Relevé de notes complet</option></select><button>Envoyer ma demande</button></form>
<p class="help">La scolarité vérifie la demande. Le document approuvé pourra être imprimé ou enregistré en PDF.</p></section>
<section class="panel section-gap"><h2>Historique de mes demandes</h2><div class="table-scroll"><table><thead><tr><th>Référence</th><th>Année</th><th>Document</th><th>État</th><th>Réponse</th><th>Action</th></tr></thead><tbody>{''.join(rows) or '<tr><td colspan="6">Aucune demande envoyée.</td></tr>'}</tbody></table></div></section>"""))
    if route != "/espace-etudiant":
        return fail("404 Not Found", "Page introuvable")
    absences = attendance_rows(db, student_id, year)
    pending = db.execute("SELECT COUNT(*) FROM demandes_documents WHERE etudiant_id = ? AND etat = 'en_attente'", (student_id,)).fetchone()[0]
    available = db.execute("SELECT COUNT(*) FROM demandes_documents WHERE etudiant_id = ? AND etat = 'approuvee'", (student_id,)).fetchone()[0]
    query = "?" + urlencode({"annee": year})
    return send("200 OK", page("Mon espace étudiant", heading + f"""
<p>{escape(result['inscription']['filiere'])} / {escape(result['inscription']['niveau'])} — {escape(year)}</p>
<div class="metrics"><article><strong>{average_text(result)}</strong><span>{"Moyenne générale" if result['complet'] else "Moyenne provisoire"} /20</span></article>
<article><strong>{hours(sum(row['minutes'] for row in absences if not row['justifiee']))} h</strong><span>Absences non justifiées</span></article>
<article><strong>{pending}</strong><span>Demandes en attente</span></article><article><strong>{available}</strong><span>Documents disponibles</span></article></div>
<div class="portal-links section-gap"><a class="panel" href="/espace-etudiant/notes{query}"><h2>Mes notes</h2><p>Consulter mes modules et ma moyenne.</p></a>
<a class="panel" href="/espace-etudiant/absences{query}"><h2>Mes absences</h2><p>Vérifier mes séances et leurs justifications.</p></a>
<a class="panel" href="/espace-etudiant/documents{query}"><h2>Mes documents</h2><p>Demander une attestation ou un relevé et suivre leur traitement.</p></a></div>"""))
