"""Modules, notes, moyennes pondérées et bulletins par inscription."""

import re
import sqlite3
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from datetime import date
from html import escape
from urllib.parse import parse_qs, urlencode

from securite import read_form

DEMO_MODULES = [
    ("DEVOPS", "DevOps et intégration continue", "2026-2027", "Informatique", "S5", 3),
    ("WEB", "Développement web", "2026-2027", "Informatique", "S5", 2),
    ("BDD", "Bases de données", "2026-2027", "Informatique", "S5", 2),
]


def initialize_academics(db, seed):
    db.execute("""CREATE TABLE IF NOT EXISTS modules (
        id INTEGER PRIMARY KEY, code TEXT NOT NULL, libelle TEXT NOT NULL,
        annee TEXT NOT NULL, filiere TEXT NOT NULL, niveau TEXT NOT NULL,
        coefficient INTEGER NOT NULL CHECK (coefficient BETWEEN 1 AND 10),
        UNIQUE (code, annee, filiere, niveau), UNIQUE (id, annee))""")
    db.execute("""CREATE TABLE IF NOT EXISTS notes (
        etudiant_id INTEGER NOT NULL, annee TEXT NOT NULL, module_id INTEGER NOT NULL,
        centiemes INTEGER NOT NULL CHECK (centiemes BETWEEN 0 AND 2000),
        PRIMARY KEY (etudiant_id, annee, module_id),
        FOREIGN KEY (etudiant_id, annee) REFERENCES inscriptions(etudiant_id, annee) ON DELETE RESTRICT,
        FOREIGN KEY (module_id, annee) REFERENCES modules(id, annee) ON DELETE RESTRICT)""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS module_note_protege
        BEFORE UPDATE ON modules WHEN EXISTS (SELECT 1 FROM notes WHERE module_id = OLD.id)
        BEGIN SELECT RAISE(ABORT, 'Module avec notes protege'); END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS note_cursus_coherent
        BEFORE INSERT ON notes WHEN NOT EXISTS (
            SELECT 1 FROM modules JOIN inscriptions ON modules.annee = inscriptions.annee
                AND modules.filiere = inscriptions.filiere AND modules.niveau = inscriptions.niveau
            WHERE modules.id = NEW.module_id AND inscriptions.etudiant_id = NEW.etudiant_id
                AND inscriptions.annee = NEW.annee)
        BEGIN SELECT RAISE(ABORT, 'Cursus incompatible'); END""")
    if seed:
        db.executemany("""INSERT INTO modules (code, libelle, annee, filiere, niveau, coefficient)
            VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(code, annee, filiere, niveau) DO NOTHING""", DEMO_MODULES)
        for code, mark in (("DEVOPS", 1600), ("WEB", 1400), ("BDD", 1200)):
            db.execute("""INSERT INTO notes (etudiant_id, annee, module_id, centiemes)
                SELECT etudiants.id, modules.annee, modules.id, ? FROM etudiants
                JOIN inscriptions ON inscriptions.etudiant_id = etudiants.id
                JOIN modules ON modules.annee = inscriptions.annee
                    AND modules.filiere = inscriptions.filiere AND modules.niveau = inscriptions.niveau
                WHERE etudiants.matricule = 'ETU-001' AND modules.code = ? AND modules.annee = '2026-2027'
                ON CONFLICT(etudiant_id, annee, module_id) DO NOTHING""", (mark, code))


def year_is_valid(value):
    match = re.fullmatch(r"([1-9][0-9]{3})-([1-9][0-9]{3})", value)
    return bool(match and int(match[2]) == int(match[1]) + 1)


def format_mark(centiemes):
    return f"{Decimal(centiemes) / 100:.2f}"


def assessment(db, student_id, year):
    enrollment = db.execute("SELECT * FROM inscriptions WHERE etudiant_id = ? AND annee = ?", (student_id, year)).fetchone()
    if enrollment is None:
        return None
    modules = db.execute("""SELECT modules.*, notes.centiemes FROM modules
        LEFT JOIN notes ON notes.module_id = modules.id AND notes.etudiant_id = ? AND notes.annee = modules.annee
        WHERE modules.annee = ? AND modules.filiere = ? AND modules.niveau = ? ORDER BY modules.code""",
        (student_id, year, enrollment["filiere"], enrollment["niveau"])).fetchall()
    recorded = [module for module in modules if module["centiemes"] is not None]
    average = None
    if recorded:
        total = sum(module["centiemes"] * module["coefficient"] for module in recorded)
        average = Decimal(total) / sum(module["coefficient"] for module in recorded) / 100
    complete = bool(modules) and len(recorded) == len(modules)
    decision = "En attente"
    if complete:
        decision = "Validé" if average >= 10 else "Non validé"
    return {"inscription": enrollment, "modules": modules, "saisies": len(recorded),
            "moyenne": average, "complet": complete, "decision": decision}


def average_text(result):
    average = result["moyenne"]
    return "—" if average is None else str(average.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def suggested_year():
    today = date.today()
    start = today.year if today.month >= 9 else today.year - 1
    return f"{start}-{start + 1}"


def enrollment_setup(db, student, year, destination, page):
    enrollments = db.execute("SELECT annee FROM inscriptions WHERE etudiant_id = ? ORDER BY annee DESC", (student["id"],)).fetchall()
    target = f'/etudiants/{student["id"]}/inscriptions?' + urlencode({
        "continuer": destination, "annee": year if year_is_valid(year) else suggested_year(),
    })
    explanation = "La fiche étudiante existe. Ajoutez une inscription universitaire pour préciser l’année, la filière et le niveau du suivi."
    if enrollments:
        explanation = f"Cette fiche ne possède pas d’inscription pour {escape(year)}. Choisissez une année déjà enregistrée ou ajoutez cette inscription."
    choices = "".join(
        f'<a class="button secondary" href="/etudiants/{student["id"]}/{destination}?{escape(urlencode({"annee": row["annee"]}))}">{escape(row["annee"])}</a>'
        for row in enrollments
    )
    return page("Inscription à compléter", f"""<a class="back" href="/">Retour au registre</a>
<h1>{escape(student['prenom'])} {escape(student['nom'])}</h1><p>Matricule {escape(student['matricule'])}</p>
<section class="panel"><h2>Inscription à compléter</h2><p>{explanation}</p>
<div class="actions">{choices}<a class="button" href="{escape(target)}">Créer une inscription</a></div>
<p class="help">Une fiche et une inscription sont deux informations distinctes. Après inscription, le suivi sera disponible pour l’année choisie.</p></section>""")


def enrollment_year_picker(db, student_id, year):
    years = db.execute("SELECT annee FROM inscriptions WHERE etudiant_id = ? ORDER BY annee DESC", (student_id,)).fetchall()
    options = "".join(f'<option value="{escape(row["annee"])}" {"selected" if row["annee"] == year else ""}>{escape(row["annee"])}</option>' for row in years)
    return f"""<form class="actions section-gap no-print" method="get">
<label for="annee-suivi">Année universitaire</label><select id="annee-suivi" name="annee">{options}</select><button>Afficher cette année</button></form>"""


def module_setup(enrollment, account):
    if account["role"] == "admin":
        target = "/modules?" + urlencode({key: enrollment[key] for key in ("annee", "filiere", "niveau")})
        action = f'<a class="button" href="{escape(target)}">Configurer les modules de cette inscription</a>'
    else:
        action = '<p>Demandez à un administrateur de définir les modules de cette année, filière et niveau.</p>'
    return f'<section class="panel section-gap"><h2>Modules à configurer</h2><p>L’inscription est enregistrée. Les modules de son cursus doivent encore être définis avant la saisie des notes ou des absences.</p>{action}</section>'


def module_form(token, values, title="Créer un module", error=""):
    message = f'<p class="error" role="alert">{escape(error)}</p>' if error else ""
    inputs = []
    for key, label, limit, example in (
        ("code", "Code", 20, "DEVOPS"), ("libelle", "Intitulé", 100, "DevOps"),
        ("annee", "Année universitaire", 9, "2026-2027"),
        ("filiere", "Filière", 80, "Informatique"), ("niveau", "Niveau", 30, "S5"),
    ):
        inputs.append(f'<label for="{key}">{label}</label><input id="{key}" name="{key}" value="{escape(str(values.get(key, "")))}" maxlength="{limit}" placeholder="{example}" required>')
    return f"""<h2>{title}</h2>{message}<form class="editor" method="post">
<input type="hidden" name="token" value="{token}">{''.join(inputs)}
<label for="coefficient">Coefficient</label><input id="coefficient" name="coefficient" type="number" min="1" max="10" step="1" value="{escape(str(values.get('coefficient', 1)))}" required>
<button>Enregistrer le module</button></form>"""


def validate_module(form):
    values = {key: form.get(key, "").strip() for key in ("code", "libelle", "annee", "filiere", "niveau", "coefficient")}
    values["code"] = values["code"].upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{0,19}", values["code"]):
        return values, "Le code doit contenir 1 à 20 lettres, chiffres, tirets ou underscores."
    if not year_is_valid(values["annee"]):
        return values, "Indiquez deux années consécutives, par exemple 2026-2027."
    if any(not 1 <= len(values[key]) <= limit for key, limit in (("libelle", 100), ("filiere", 80), ("niveau", 30))):
        return values, "Vérifiez l’intitulé, la filière et le niveau."
    if not re.fullmatch(r"(?:[1-9]|10)", values["coefficient"]):
        return values, "Le coefficient doit être un entier entre 1 et 10."
    return values, ""


def handle_academics(environ, db, page, send):
    route = environ.get("PATH_INFO", "/")
    method = environ["REQUEST_METHOD"]
    account = environ["scolarite.account"]
    token = environ["scolarite.csrf"]
    params = parse_qs(environ.get("QUERY_STRING", ""))
    year = params.get("annee", [""])[0].strip()[:9]

    def redirect(target):
        db.commit()
        return send("303 See Other", extra=(("Location", target),))

    def fail(status, message):
        return send(status, page("Scolarité", f'<h1>{escape(message)}</h1><p><a href="/tableau-de-bord">Retour à l’accueil</a></p>'))

    if route == "/tableau-de-bord":
        if method != "GET":
            return fail("405 Method Not Allowed", "Méthode refusée")
        total = db.execute("SELECT COUNT(*) FROM etudiants").fetchone()[0]
        enrollments = db.execute("SELECT COUNT(*) FROM inscriptions").fetchone()[0]
        modules = db.execute("SELECT COUNT(*) FROM modules").fetchone()[0]
        marks = db.execute("SELECT COUNT(*) FROM notes").fetchone()[0]
        return send("200 OK", page("Tableau de bord", f"""
<p class="eyebrow">Espace scolarité</p><h1>Bonjour, {escape(account['nom'])}</h1>
<p>Retrouvez les inscriptions et préparez les résultats universitaires.</p>
<div class="metrics"><article><strong>{total}</strong><span>Étudiants</span></article>
<article><strong>{enrollments}</strong><span>Inscriptions</span></article>
<article><strong>{modules}</strong><span>Modules</span></article>
<article><strong>{marks}</strong><span>Notes enregistrées</span></article></div>
<div class="statistics section-gap"><section class="panel"><h2>Gestion de la scolarité</h2><p>Fiches étudiantes, filtres et parcours par année.</p><a class="button" href="/">Ouvrir le registre</a></section>
<section class="panel"><h2>Résultats universitaires</h2><p>Notes sur 20, coefficients et bulletins par inscription.</p><a class="button" href="/resultats">Consulter les résultats</a>
<p><a href="/pilotage">Pilotage des promotions</a> · <a href="/absences">Suivi des absences</a></p></section></div>"""))

    module_route = re.fullmatch(r"/modules/([0-9]{1,19})/(modifier|supprimer)", route)
    if route == "/modules" or module_route:
        if account["role"] != "admin":
            return fail("403 Forbidden", "Accès réservé à l’administrateur")
        module = None
        if module_route:
            module = db.execute("SELECT * FROM modules WHERE id = ?", (module_route[1],)).fetchone()
            if not module:
                return fail("404 Not Found", "Module introuvable")
            if db.execute("SELECT 1 FROM notes WHERE module_id = ? UNION ALL SELECT 1 FROM absences WHERE module_id = ?", (module["id"], module["id"])).fetchone():
                return fail("409 Conflict", "Ce module possède des notes ou des absences. Sa définition est protégée.")
            if module_route[2] == "supprimer":
                if method == "POST":
                    db.execute("DELETE FROM modules WHERE id = ?", (module["id"],))
                    return redirect("/modules")
                return send("200 OK", page("Supprimer le module", f"""<h1>Supprimer le module {escape(module['code'])}</h1>
<p>Confirmer la suppression de ce module sans note ?</p><form method="post" class="actions">
<input type="hidden" name="token" value="{token}"><button class="danger">Confirmer la suppression</button><a href="/modules">Annuler</a></form>"""))
        values = dict(module) if module else {key: params.get(key, [""])[0].strip()[:limit] for key, limit in (("annee", 9), ("filiere", 80), ("niveau", 30))}
        error, status = "", "200 OK"
        if method == "POST":
            values, error = validate_module(read_form(environ))
            if error:
                status = "422 Unprocessable Content"
            else:
                data = tuple(values.values())
                try:
                    if module:
                        db.execute("UPDATE modules SET code=?, libelle=?, annee=?, filiere=?, niveau=?, coefficient=? WHERE id=?", (*data, module["id"]))
                    else:
                        db.execute("INSERT INTO modules (code, libelle, annee, filiere, niveau, coefficient) VALUES (?, ?, ?, ?, ?, ?)", data)
                    return redirect("/modules")
                except sqlite3.IntegrityError:
                    error, status = "Ce code existe déjà pour cette année, cette filière et ce niveau.", "409 Conflict"
        if module:
            return send(status, page("Modifier le module", f'<a class="back" href="/modules">Retour aux modules</a><h1>Module {escape(module["code"])}</h1><section class="panel">{module_form(token, values, "Modifier le module", error)}</section>'))
        rows = db.execute("SELECT * FROM modules ORDER BY annee DESC, filiere, niveau, code").fetchall()
        body = "".join(f'<tr><td>{escape(row["code"])}</td><td>{escape(row["libelle"])}</td><td>{escape(row["annee"])}</td><td>{escape(row["filiere"])}</td><td>{escape(row["niveau"])}</td><td>{row["coefficient"]}</td><td class="actions"><a href="/modules/{row["id"]}/modifier">Modifier</a><a href="/modules/{row["id"]}/supprimer">Supprimer</a></td></tr>' for row in rows)
        return send(status, page("Modules", f"""<h1>Catalogue des modules</h1><p>Un module appartient à une année, une filière et un niveau. Sa définition est protégée dès qu’il possède des notes ou des absences.</p>
<section class="panel table-scroll"><table><thead><tr><th>Code</th><th>Intitulé</th><th>Année</th><th>Filière</th><th>Niveau</th><th>Coeff.</th><th>Actions</th></tr></thead><tbody>{body or '<tr><td colspan="7">Aucun module.</td></tr>'}</tbody></table></section>
<section class="panel section-gap">{module_form(token, values, error=error)}</section>"""))

    if route == "/resultats":
        if method != "GET":
            return fail("405 Method Not Allowed", "Méthode refusée")
        enrollments = db.execute("""SELECT inscriptions.*, etudiants.matricule, etudiants.nom, etudiants.prenom
            FROM inscriptions JOIN etudiants ON etudiants.id = inscriptions.etudiant_id
            ORDER BY annee DESC, matricule""").fetchall()
        years = sorted({row["annee"] for row in enrollments}, reverse=True)
        options = '<option value="">Toutes les années</option>' + "".join(f'<option value="{escape(value)}" {"selected" if value == year else ""}>{escape(value)}</option>' for value in years)
        rows = []
        for enrollment in enrollments:
            if year and enrollment["annee"] != year:
                continue
            result = assessment(db, enrollment["etudiant_id"], enrollment["annee"])
            status = "Complet" if result["complet"] else "En cours"
            if not result["modules"]:
                status = "Modules à définir"
            link = f'/etudiants/{enrollment["etudiant_id"]}/notes?' + urlencode({"annee": enrollment["annee"]})
            rows.append(f'<tr><td>{escape(enrollment["matricule"])}</td><td>{escape(enrollment["prenom"])} {escape(enrollment["nom"])}</td><td>{escape(enrollment["annee"])}</td><td>{escape(enrollment["filiere"])} / {escape(enrollment["niveau"])}</td><td>{result["saisies"]}/{len(result["modules"])}</td><td>{average_text(result)}</td><td>{status}</td><td><a href="{escape(link)}">Notes et bulletin</a></td></tr>')
        return send("200 OK", page("Résultats", f"""<h1>Résultats universitaires</h1><p>Une moyenne reste provisoire tant que tous les modules de l’inscription ne sont pas notés.</p>
<section class="panel"><form class="actions" method="get"><label for="annee">Année universitaire</label><select id="annee" name="annee">{options}</select><button>Filtrer</button></form>
<div class="table-scroll section-gap"><table><thead><tr><th>Matricule</th><th>Étudiant</th><th>Année</th><th>Cursus</th><th>Notes</th><th>Moyenne /20</th><th>État</th><th>Action</th></tr></thead><tbody>{''.join(rows) or '<tr><td colspan="8">Aucune inscription.</td></tr>'}</tbody></table></div></section>"""))

    student_route = re.fullmatch(r"/etudiants/([0-9]{1,19})/(notes|bulletin)", route)
    if not student_route:
        return None
    student_id = student_route[1]
    student = db.execute("SELECT * FROM etudiants WHERE id = ?", (student_id,)).fetchone()
    if not student:
        return fail("404 Not Found", "Étudiant introuvable")
    if not year:
        latest = db.execute("SELECT annee FROM inscriptions WHERE etudiant_id = ? ORDER BY annee DESC LIMIT 1", (student_id,)).fetchone()
        year = latest["annee"] if latest else ""
    result = assessment(db, student_id, year)
    if result is None:
        status = "200 OK" if method == "GET" else "422 Unprocessable Content"
        return send(status, enrollment_setup(db, student, year, student_route[2], page))
    error, status = "", "200 OK"
    if method == "POST":
        if student_route[2] != "notes":
            return fail("405 Method Not Allowed", "Le bulletin est en lecture seule")
        form = read_form(environ)
        module_id = form.get("module_id", "")
        raw_mark = form.get("note", "").strip().replace(",", ".")
        try:
            mark = Decimal(raw_mark)
            if not mark.is_finite() or not 0 <= mark <= 20 or mark != mark.quantize(Decimal("0.01")):
                raise ValueError
            if not module_id.isascii() or not module_id.isdigit() or len(module_id) > 19:
                raise ValueError
            if int(module_id) not in {module["id"] for module in result["modules"]}:
                raise ValueError
        except (InvalidOperation, ValueError):
            error, status = "Choisissez un module de cette inscription et une note de 0 à 20 avec au plus deux décimales.", "422 Unprocessable Content"
        else:
            db.execute("""INSERT INTO notes (etudiant_id, annee, module_id, centiemes) VALUES (?, ?, ?, ?)
                ON CONFLICT(etudiant_id, annee, module_id) DO UPDATE SET centiemes = excluded.centiemes""",
                (student_id, year, int(module_id), int(mark * 100)))
            return redirect(route + "?" + urlencode({"annee": year, "notice": "saved"}))
    printable = student_route[2] == "bulletin"
    rows = []
    for module in result["modules"]:
        mark = "" if module["centiemes"] is None else format_mark(module["centiemes"])
        cell = escape(mark) if mark else "Non saisie"
        if not printable:
            cell = f'<form class="actions grade-form" method="post"><input type="hidden" name="token" value="{token}"><input type="hidden" name="module_id" value="{module["id"]}"><label class="sr-only" for="note-{module["id"]}">Note {escape(module["code"])}</label><input id="note-{module["id"]}" name="note" type="number" min="0" max="20" step="0.01" value="{mark}" required><button>Enregistrer</button></form>'
        rows.append(f'<tr><td>{escape(module["code"])}</td><td>{escape(module["libelle"])}</td><td>{module["coefficient"]}</td><td>{cell}</td></tr>')
    notice = '<p class="notice" role="status">Note enregistrée.</p>' if params.get("notice") == ["saved"] else ""
    if error:
        notice = f'<p class="error" role="alert">{escape(error)}</p>'
    setup = module_setup(result["inscription"], account) if not result["modules"] else ""
    picker = enrollment_year_picker(db, student_id, year)
    context = result["inscription"]
    label = "Moyenne générale" if result["complet"] else "Moyenne provisoire"
    average = average_text(result)
    label_state = "Aucun module défini" if not result["modules"] else result["decision"]
    bulletin_link = f"/etudiants/{student_id}/bulletin?" + urlencode({"annee": year})
    action = '<p class="print-hint">Pour enregistrer en PDF, utilisez Ctrl+P et choisissez « Enregistrer au format PDF ».</p>' if printable else f'<a class="button secondary" href="{escape(bulletin_link)}">Ouvrir le bulletin imprimable</a>'
    return send(status, page("Bulletin" if printable else "Notes", f"""
<a class="back no-print" href="/resultats">Retour aux résultats</a><div class="intro"><div>
<p class="eyebrow">{"Bulletin de résultats" if printable else "Saisie des notes"}</p>
<h1>{escape(student["prenom"])} {escape(student["nom"])}</h1>
<p>{escape(student["matricule"])} — {escape(year)} — {escape(context["filiere"])} / {escape(context["niveau"])}</p></div>{action}</div>{picker}{notice}{setup}
<section class="panel"><div class="table-scroll"><table><thead><tr><th>Code</th><th>Module</th><th>Coefficient</th><th>Note /20</th></tr></thead><tbody>{''.join(rows) or '<tr><td colspan="4">Aucun module pour cette inscription.</td></tr>'}</tbody></table></div>
<div class="result-summary"><div><span>{label}</span><strong>{average} /20</strong></div><div><span>Notes enregistrées</span><strong>{result["saisies"]} / {len(result["modules"])}</strong></div><div><span>Résultat</span><strong>{label_state}</strong></div></div>
<p class="help">Moyenne = somme des notes × coefficients / somme des coefficients. Règle de démonstration : moyenne complète ≥ 10/20 pour valider, sans note éliminatoire. Les notes manquantes restent en attente.</p></section>"""))
