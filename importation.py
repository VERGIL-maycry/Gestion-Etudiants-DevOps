"""Import CSV transactionnel avec prévisualisation et validation des lignes."""

import csv
import hashlib
import hmac
import unicodedata
from html import escape
from io import StringIO

from securite import read_form

IMPORT_FIELDS = ("matricule", "nom", "prenom", "filiere", "niveau")
MAX_ROWS = 200
MAX_TEXT_BYTES = 65_536
EXAMPLE = "matricule;nom;prenom;filiere;niveau\nIMP-001;Alaoui;Sara;Informatique;S5\nIMP-002;Bennis;Yassine;Gestion;S3"


def preview_csv(text, db, validate):
    if len(text.encode("utf-8")) > MAX_TEXT_BYTES:
        return [], ["Le fichier doit contenir au maximum 64 Ko de texte UTF-8."]
    text = text.lstrip("\ufeff")
    first_line = text.splitlines()[0] if text.splitlines() else ""
    delimiter = ";" if ";" in first_line else ","
    reader = csv.reader(StringIO(text, newline=""), delimiter=delimiter, strict=True)
    rows, errors = [], []
    try:
        headers = next(reader, [])
        headers = [
            "".join(character for character in unicodedata.normalize("NFKD", value.strip().lower()) if not unicodedata.combining(character))
            for value in headers
        ]
        if len(headers) != 5 or set(headers) != set(IMPORT_FIELDS):
            return [], ["L’en-tête doit contenir une fois chacun des champs matricule, nom, prenom, filiere et niveau."]
        seen = {row[0].upper() for row in db.execute("SELECT matricule FROM etudiants")}
        for raw in reader:
            if not raw or not any(value.strip() for value in raw):
                continue
            if len(rows) + len(errors) >= MAX_ROWS:
                return [], [f"L’import est limité à {MAX_ROWS} étudiants."]
            line = reader.line_num
            if len(raw) != 5:
                errors.append(f"Ligne {line} : cinq colonnes attendues.")
                continue
            form = {key: [value] for key, value in zip(headers, raw)}
            values, error = validate(form)
            if not error and any(any(ord(character) < 32 for character in value) for value in values.values()):
                error = "Les champs doivent rester sur une ligne et ne pas contenir de caractères de contrôle."
            if error:
                errors.append(f"Ligne {line} : {error}")
            elif values["matricule"] in seen:
                errors.append(f"Ligne {line} : le matricule {values['matricule']} existe déjà dans le registre ou le fichier.")
            else:
                seen.add(values["matricule"])
                rows.append(values)
    except csv.Error:
        return [], ["Le CSV est illisible. Vérifiez les séparateurs et les guillemets."]
    if not rows and not errors:
        errors.append("Le fichier contient un en-tête mais aucune fiche étudiante.")
    return rows, errors


def handle_import(environ, db, page, send, validate):
    if environ["scolarite.account"]["role"] != "admin":
        return send("403 Forbidden", page("Accès refusé", "<h1>Import réservé à l’administrateur</h1>"))
    if environ["REQUEST_METHOD"] not in {"GET", "POST"}:
        return send("405 Method Not Allowed", page("Import", "<h1>Méthode refusée</h1>"))
    token = environ["scolarite.csrf"]
    text, rows, errors = "", [], []
    status = "200 OK"
    proof = ""
    if environ["REQUEST_METHOD"] == "POST":
        form = read_form(environ)
        text = form.get("csv", "")
        confirmed = form.get("action") == "confirmer"
        proof = hmac.new(environ["scolarite.import_key"], (token + "\0" + text).encode("utf-8"), hashlib.sha256).hexdigest()
        if confirmed and not hmac.compare_digest(form.get("preuve", "").encode(), proof.encode()):
            return send("409 Conflict", page("Import à vérifier", '<h1>Prévisualisation à refaire</h1><p>Le contenu ou la session a changé.</p><a href="/importer">Recommencer l’import</a>'))
        if confirmed:
            # Sérialiser la vérification des doublons et l’insertion du lot.
            db.execute("BEGIN IMMEDIATE")
        rows, errors = preview_csv(text, db, validate)
        if errors:
            status = "409 Conflict" if confirmed else "422 Unprocessable Content"
        elif confirmed:
            db.executemany(
                "INSERT INTO etudiants (matricule, nom, prenom, filiere, niveau) VALUES (?, ?, ?, ?, ?)",
                [tuple(row[key] for key in IMPORT_FIELDS) for row in rows],
            )
            db.commit()
            return send("303 See Other", extra=(("Location", "/?notice=imported"),))
    report = ""
    if errors:
        report = '<section class="error" role="alert"><h2>Import à corriger</h2><p>Aucune fiche importée.</p><ul>' + "".join(f"<li>{escape(error)}</li>" for error in errors) + "</ul></section>"
    elif rows:
        body = "".join("<tr>" + "".join(f"<td>{escape(row[key])}</td>" for key in IMPORT_FIELDS) + "</tr>" for row in rows)
        report = f"""<section class="panel section-gap"><h2>Prévisualisation de {len(rows)} fiche(s)</h2>
<p>Le lot est valide. Confirmez pour enregistrer toutes les fiches.</p>
<div class="table-scroll"><table><thead><tr><th>Matricule</th><th>Nom</th><th>Prénom</th><th>Filière</th><th>Niveau</th></tr></thead><tbody>{body}</tbody></table></div>
<form method="post" class="section-gap"><input type="hidden" name="token" value="{token}"><input type="hidden" name="action" value="confirmer">
<input type="hidden" name="preuve" value="{proof}">
<input type="hidden" name="csv" value="{escape(text)}"><button>Confirmer l’import de {len(rows)} fiche(s)</button></form></section>"""
    return send(status, page("Import CSV", f"""
<p class="eyebrow">Administration</p><h1>Importer des étudiants</h1>
<p>Prévisualisez un fichier CSV avant d’importer jusqu’à 200 fiches en une opération.</p>{report}
<section class="panel section-gap"><form method="post" class="import-form">
<input type="hidden" name="token" value="{token}"><input type="hidden" name="action" value="previsualiser">
<label for="csv-file">Choisir un fichier CSV UTF-8 de 64 Ko maximum</label>
<input id="csv-file" type="file" accept=".csv,text/csv" aria-describedby="csv-help">
<p id="csv-help" class="help">Le fichier sélectionné remplit le champ ci-dessous. Vous pouvez aussi y coller votre CSV.</p>
<p id="csv-status" role="status"></p>
<label for="csv">Contenu CSV</label><textarea id="csv" name="csv" rows="10" required maxlength="65536" placeholder="{escape(EXAMPLE)}">{escape(text)}</textarea>
<p>En-tête obligatoire. Séparateur point-virgule ou virgule. Les matricules doivent être uniques dans le fichier et dans le registre.</p>
<button>Prévisualiser et vérifier</button></form></section>
<section class="panel section-gap"><h2>Format d’exemple</h2><pre>{escape(EXAMPLE)}</pre>
<p>Les en-têtes accentués de l’export du registre sont aussi acceptés.</p></section>
<script src="/plateforme.js" defer></script>"""))
