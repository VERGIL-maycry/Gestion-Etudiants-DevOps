"""Absences par module et pilotage des promotions."""

import re
import sqlite3
from datetime import date
from decimal import Decimal, InvalidOperation
from html import escape
from urllib.parse import parse_qs, urlencode

from pedagogie import assessment, average_text, enrollment_setup, enrollment_year_picker, module_setup
from securite import read_form

ALERT_MINUTES = 360


def initialize_attendance(db, seed):
    db.execute("""CREATE TABLE IF NOT EXISTS absences (
        id INTEGER PRIMARY KEY,
        etudiant_id INTEGER NOT NULL, annee TEXT NOT NULL, module_id INTEGER NOT NULL,
        jour TEXT NOT NULL, debut INTEGER NOT NULL CHECK (debut BETWEEN 0 AND 1439),
        minutes INTEGER NOT NULL CHECK (minutes BETWEEN 30 AND 480 AND minutes % 30 = 0),
        justifiee INTEGER NOT NULL CHECK (justifiee IN (0, 1)),
        motif TEXT NOT NULL DEFAULT '',
        CHECK (debut + minutes <= 1440),
        UNIQUE (etudiant_id, jour, debut),
        FOREIGN KEY (etudiant_id, annee) REFERENCES inscriptions(etudiant_id, annee) ON DELETE RESTRICT,
        FOREIGN KEY (module_id, annee) REFERENCES modules(id, annee) ON DELETE RESTRICT)""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS module_absence_protege
        BEFORE UPDATE ON modules WHEN EXISTS (SELECT 1 FROM absences WHERE module_id = OLD.id)
        BEGIN SELECT RAISE(ABORT, 'Module avec absences protege'); END""")
    for event in ("INSERT", "UPDATE"):
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS absence_cursus_{event.lower()}
            BEFORE {event} ON absences WHEN NOT EXISTS (
                SELECT 1 FROM modules JOIN inscriptions ON modules.annee = inscriptions.annee
                    AND modules.filiere = inscriptions.filiere AND modules.niveau = inscriptions.niveau
                WHERE modules.id = NEW.module_id AND inscriptions.etudiant_id = NEW.etudiant_id
                    AND inscriptions.annee = NEW.annee)
            BEGIN SELECT RAISE(ABORT, 'Cursus incompatible'); END""")
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS absence_chevauchement_{event.lower()}
            BEFORE {event} ON absences WHEN EXISTS (
                SELECT 1 FROM absences WHERE etudiant_id = NEW.etudiant_id
                    AND jour = NEW.jour AND id != COALESCE(NEW.id, -1)
                    AND debut < NEW.debut + NEW.minutes AND debut + minutes > NEW.debut)
            BEGIN SELECT RAISE(ABORT, 'Chevauchement absence'); END""")
    if seed:
        for module_code, day, start, minutes, justified, reason in (
            ("DEVOPS", "2026-11-16", 540, 180, 0, ""),
            ("WEB", "2026-11-23", 540, 180, 0, ""),
            ("BDD", "2026-11-30", 840, 120, 1, "Justificatif reçu"),
        ):
            db.execute("""INSERT INTO absences (etudiant_id, annee, module_id, jour, debut, minutes, justifiee, motif)
                SELECT etudiants.id, modules.annee, modules.id, ?, ?, ?, ?, ? FROM etudiants
                JOIN inscriptions ON inscriptions.etudiant_id = etudiants.id
                JOIN modules ON modules.annee = inscriptions.annee AND modules.filiere = inscriptions.filiere
                    AND modules.niveau = inscriptions.niveau
                WHERE etudiants.matricule = 'ETU-001' AND modules.code = ? AND modules.annee = '2026-2027'
                    AND NOT EXISTS (SELECT 1 FROM absences WHERE absences.etudiant_id = etudiants.id
                        AND absences.jour = ? AND absences.debut = ?)""",
                (day, start, minutes, justified, reason, module_code, day, start))


def hours(minutes):
    return format(Decimal(minutes) / 60, ".1f").replace(".", ",")


def clock(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def attendance_rows(db, student_id=None, year=""):
    rows = db.execute("""SELECT absences.*, modules.code, modules.libelle,
        etudiants.matricule, etudiants.nom, etudiants.prenom
        FROM absences JOIN modules ON modules.id = absences.module_id
        JOIN etudiants ON etudiants.id = absences.etudiant_id ORDER BY jour DESC, debut DESC, matricule""").fetchall()
    return [row for row in rows if (student_id is None or str(row["etudiant_id"]) == str(student_id)) and (not year or row["annee"] == year)]


def attendance_table(rows):
    body = []
    for row in rows:
        name = escape(f'{row["matricule"]} — {row["prenom"]} {row["nom"]}')
        state = "Justifiée" if row["justifiee"] else "Non justifiée"
        body.append(f"""<tr><td>{name}</td><td>{escape(row['annee'])}</td><td>{escape(row['code'])}</td>
<td>{escape(row['jour'])}<br>{clock(row['debut'])}–{clock(row['debut'] + row['minutes'])}</td>
<td>{hours(row['minutes'])} h</td><td>{state}</td><td>{escape(row['motif'])}</td>
<td><a href="/absences/{row['id']}/modifier">Corriger ou justifier</a></td></tr>""")
    return f"""<div class="table-scroll"><table><thead><tr><th>Étudiant</th><th>Année</th><th>Module</th><th>Séance</th><th>Durée</th><th>État</th><th>Motif</th><th>Action</th></tr></thead>
<tbody>{''.join(body) or '<tr><td colspan="8">Aucune absence.</td></tr>'}</tbody></table></div>"""


def attendance_form(token, modules, values, error="", editing=False):
    options = "".join(f'<option value="{module["id"]}" {"selected" if str(module["id"]) == str(values.get("module_id", "")) else ""}>{escape(module["code"])} — {escape(module["libelle"])}</option>' for module in modules)
    message = f'<p class="error" role="alert">{escape(error)}</p>' if error else ""
    return f"""{message}<form class="editor" method="post">
<input type="hidden" name="token" value="{token}">
<label for="module_id">Module de l’inscription</label><select id="module_id" name="module_id" required><option value="">Choisir un module</option>{options}</select>
<label for="jour">Date de la séance</label><input id="jour" name="jour" type="date" value="{escape(values.get('jour', date.today().isoformat()))}" max="{date.today().isoformat()}" required>
<label for="debut">Heure de début</label><input id="debut" name="debut" type="time" value="{escape(values.get('debut', '09:00'))}" required>
<label for="heures">Durée en heures</label><input id="heures" name="heures" type="number" min="0.5" max="8" step="0.5" value="{escape(str(values.get('heures', '2')))}" required>
<label for="justifiee">Justification</label><select id="justifiee" name="justifiee"><option value="0">Non justifiée</option><option value="1" {"selected" if str(values.get('justifiee', '0')) == '1' else ""}>Justifiée</option></select>
<label for="motif">Motif ou référence du justificatif</label><input id="motif" name="motif" maxlength="250" value="{escape(values.get('motif', ''))}">
<p class="help">Les séances d’un étudiant ne peuvent pas se chevaucher. Une absence justifiée conserve sa durée dans l’historique.</p>
<button>{"Enregistrer la correction" if editing else "Enregistrer l’absence"}</button></form>"""


def parse_attendance(form, modules, year):
    values = {key: form.get(key, "").strip() for key in ("module_id", "jour", "debut", "heures", "justifiee", "motif")}
    try:
        day = date.fromisoformat(values["jour"])
        start = re.fullmatch(r"([01][0-9]|2[0-3]):([0-5][0-9])", values["debut"])
        duration = Decimal(values["heures"].replace(",", "."))
        if not duration.is_finite() or not Decimal("0.5") <= duration <= 8 or duration * 2 != int(duration * 2):
            raise ValueError
        if not start or day > date.today() or str(day.year) not in year.split("-"):
            raise ValueError
        if values["module_id"] not in {str(module["id"]) for module in modules}:
            raise ValueError
        if values["justifiee"] not in {"0", "1"} or len(values["motif"]) > 250:
            raise ValueError
        if values["justifiee"] == "1" and not values["motif"]:
            return values, None, "Ajoutez un motif ou une référence pour justifier l’absence."
        beginning = int(start[1]) * 60 + int(start[2])
        minutes = int(duration * 60)
        if beginning + minutes > 1440:
            raise ValueError
    except (ValueError, InvalidOperation):
        return values, None, "Vérifiez le module, une date passée dans les années de l’inscription et une durée de 0,5 à 8 heures."
    return values, (int(values["module_id"]), day.isoformat(), beginning, minutes, int(values["justifiee"]), values["motif"]), ""


def filter_options(name, label, values, selected, allow_all=True, labels=None):
    labels = labels or {}
    options = '<option value="">Tous</option>' if allow_all else ""
    options += "".join(f'<option value="{escape(value)}" {"selected" if value == selected else ""}>{escape(labels.get(value, value))}</option>' for value in sorted(set(values), reverse=name == "annee"))
    return f'<div><label for="{name}">{label}</label><select id="{name}" name="{name}">{options}</select></div>'


def handle_followup(environ, db, page, send):
    route, method = environ.get("PATH_INFO", "/"), environ["REQUEST_METHOD"]
    token = environ["scolarite.csrf"]
    params = parse_qs(environ.get("QUERY_STRING", ""))
    year = params.get("annee", [""])[0].strip()[:9]

    def fail(status, message):
        return send(status, page("Suivi", f'<h1>{escape(message)}</h1><p><a href="/absences">Retour aux absences</a></p>'))

    if route == "/pilotage":
        if method != "GET":
            return fail("405 Method Not Allowed", "Méthode refusée")
        return send("200 OK", pilotage(db, params, page))
    if route == "/absences":
        if method != "GET":
            return fail("405 Method Not Allowed", "Méthode refusée")
        query = params.get("q", [""])[0].strip().upper()[:24]
        state = params.get("justifiee", [""])[0]
        all_rows = attendance_rows(db)
        rows = [row for row in all_rows if (not year or row["annee"] == year) and query in row["matricule"] and (state not in {"0", "1"} or str(row["justifiee"]) == state)]
        total = sum(row["minutes"] for row in rows)
        unjustified = sum(row["minutes"] for row in rows if not row["justifiee"])
        return send("200 OK", page("Absences", f"""<h1>Suivi des absences</h1>
<p>Depuis une inscription ou une fiche étudiante, ouvrez Absences pour enregistrer une séance.</p>
<section class="panel"><form class="search-fields" method="get">
{filter_options('annee', 'Année', [row['annee'] for row in all_rows], year)}
<div><label for="q">Matricule</label><input id="q" name="q" value="{escape(query)}"></div>
{filter_options('justifiee', 'Justification', ['0', '1'], state, labels={'0': 'Non justifiées', '1': 'Justifiées'})}<div class="filter-submit"><button>Filtrer</button></div></form>
<p>{len(rows)} absence(s), {hours(total)} h au total, dont {hours(unjustified)} h non justifiées.</p>{attendance_table(rows)}</section>"""))

    edit_route = re.fullmatch(r"/absences/([0-9]{1,19})/modifier", route)
    student_route = re.fullmatch(r"/etudiants/([0-9]{1,19})/absences", route)
    existing = None
    if edit_route:
        existing = db.execute("SELECT * FROM absences WHERE id = ?", (edit_route[1],)).fetchone()
        if existing is None:
            return fail("404 Not Found", "Absence introuvable")
        student_id, year = str(existing["etudiant_id"]), existing["annee"]
    elif student_route:
        student_id = student_route[1]
    else:
        return None
    student = db.execute("SELECT * FROM etudiants WHERE id = ?", (student_id,)).fetchone()
    if not student:
        return fail("404 Not Found", "Étudiant introuvable")
    if not year:
        latest = db.execute("SELECT annee FROM inscriptions WHERE etudiant_id = ? ORDER BY annee DESC LIMIT 1", (student_id,)).fetchone()
        year = latest["annee"] if latest else ""
    result = assessment(db, student_id, year)
    if result is None:
        status = "200 OK" if method == "GET" else "422 Unprocessable Content"
        return send(status, enrollment_setup(db, student, year, "absences", page))
    modules = result["modules"]
    values, error, status = {}, "", "200 OK"
    if existing:
        values = dict(existing)
        values["debut"] = clock(existing["debut"])
        values["heures"] = str(Decimal(existing["minutes"]) / 60)
    if method == "POST":
        db.execute("BEGIN IMMEDIATE")
        values, data, error = parse_attendance(read_form(environ), modules, year)
        if error:
            status = "422 Unprocessable Content"
        else:
            try:
                if existing:
                    db.execute("UPDATE absences SET module_id=?, jour=?, debut=?, minutes=?, justifiee=?, motif=? WHERE id=?", (*data, existing["id"]))
                else:
                    db.execute("INSERT INTO absences (module_id, jour, debut, minutes, justifiee, motif, etudiant_id, annee) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (*data, student_id, year))
                db.commit()
                target = f"/etudiants/{student_id}/absences?" + urlencode({"annee": year, "notice": "saved"})
                return send("303 See Other", extra=(("Location", target),))
            except sqlite3.IntegrityError:
                error, status = "Une absence existe déjà sur cette séance, ou une autre séance chevauche cet horaire.", "409 Conflict"
    rows = attendance_rows(db, student_id, year)
    unjustified = sum(row["minutes"] for row in rows if not row["justifiee"])
    alert = '<p class="warning">Seuil de suivi atteint : au moins 6 h non justifiées. Une vérification du dossier est nécessaire.</p>' if unjustified >= ALERT_MINUTES else ""
    notice = '<p class="notice" role="status">Absence enregistrée.</p>' if params.get("notice") == ["saved"] else ""
    form = attendance_form(token, modules, values, error, bool(existing)) if modules else module_setup(result["inscription"], environ["scolarite.account"])
    picker = "" if existing else enrollment_year_picker(db, student_id, year)
    return send(status, page("Absences étudiant", f"""<a class="back" href="/absences">Toutes les absences</a>
<h1>{escape(student['prenom'])} {escape(student['nom'])}</h1>
<p>{escape(student['matricule'])} — {escape(year)} — {escape(result['inscription']['filiere'])} / {escape(result['inscription']['niveau'])}</p>{picker}{notice}{alert}
<section class="panel"><h2>Historique des absences</h2><p>{hours(sum(row['minutes'] for row in rows))} h au total, dont {hours(unjustified)} h non justifiées.</p>{attendance_table(rows)}</section>
<section class="panel section-gap"><h2>{"Corriger ou justifier une absence" if existing else "Nouvelle absence"}</h2>{form}
<p class="help">Seuil de suivi du projet : 6 h non justifiées, à adapter au règlement de l’établissement. Ce suivi ne modifie pas les notes.</p></section>"""))


def pilotage(db, params, page):
    enrollments = db.execute("""SELECT inscriptions.*, etudiants.matricule, etudiants.nom, etudiants.prenom
        FROM inscriptions JOIN etudiants ON etudiants.id = inscriptions.etudiant_id ORDER BY annee DESC, filiere, niveau, matricule""").fetchall()
    filters = {key: params.get(key, [""])[0].strip()[:limit] for key, limit in (("annee", 9), ("filiere", 80), ("niveau", 30))}
    if not filters["annee"] and enrollments:
        filters["annee"] = enrollments[0]["annee"]
    selected = [row for row in enrollments if all(not value or row[key] == value for key, value in filters.items())]
    absence_totals = {}
    for absence in attendance_rows(db):
        if not absence["justifiee"]:
            key = (absence["etudiant_id"], absence["annee"])
            absence_totals[key] = absence_totals.get(key, 0) + absence["minutes"]
    records = []
    for enrollment in selected:
        result = assessment(db, enrollment["etudiant_id"], enrollment["annee"])
        minutes = absence_totals.get((enrollment["etudiant_id"], enrollment["annee"]), 0)
        records.append({"inscription": enrollment, "resultat": result, "minutes": minutes})
    complete = [record for record in records if record["resultat"]["complet"]]
    passed = sum(record["resultat"]["decision"] == "Validé" for record in complete)
    alerts, ranked = [], []
    for record in records:
        row, result, minutes = record["inscription"], record["resultat"], record["minutes"]
        issues = []
        if not result["modules"]:
            issues.append("Modules à définir")
        elif not result["complet"]:
            issues.append(f'{len(result["modules"]) - result["saisies"]} note(s) manquante(s)')
        elif result["decision"] == "Non validé":
            issues.append("Moyenne complète inférieure à 10/20")
        if minutes >= ALERT_MINUTES:
            issues.append(f"{hours(minutes)} h non justifiées")
        if issues:
            target = f'/etudiants/{row["etudiant_id"]}/notes?' + urlencode({"annee": row["annee"]})
            alerts.append(f'<tr><td>{escape(row["matricule"])}</td><td>{escape(row["prenom"])} {escape(row["nom"])}</td><td>{escape(row["filiere"])} / {escape(row["niveau"])}</td><td>{escape(", ".join(issues))}</td><td><a href="{escape(target)}">Résultats</a> <a href="/etudiants/{row["etudiant_id"]}/absences?annee={escape(row["annee"])}">Absences</a></td></tr>')
    groups = {}
    for record in complete:
        row = record["inscription"]
        groups.setdefault((row["annee"], row["filiere"], row["niveau"]), []).append(record)
    for group in sorted(groups):
        ranking = sorted(groups[group], key=lambda item: (-item["resultat"]["moyenne"], item["inscription"]["matricule"]))
        last_average, rank = None, 0
        for index, record in enumerate(ranking, 1):
            row, result = record["inscription"], record["resultat"]
            if result["moyenne"] != last_average:
                rank = index
            last_average = result["moyenne"]
            target = f'/etudiants/{row["etudiant_id"]}/bulletin?' + urlencode({"annee": row["annee"]})
            ranked.append(f'<tr><td>{rank}</td><td>{escape(row["matricule"])}</td><td>{escape(row["prenom"])} {escape(row["nom"])}</td><td>{escape(group[1])} / {escape(group[2])}</td><td>{average_text(result)}</td><td>{result["decision"]}</td><td><a href="{escape(target)}">Bulletin</a></td></tr>')
    form = "".join(filter_options(key, label, [row[key] for row in enrollments], filters[key], allow_all=key != "annee") for key, label in (("annee", "Année universitaire"), ("filiere", "Filière"), ("niveau", "Niveau")))
    rate = f"{Decimal(passed) * 100 / len(complete):.1f} %" if complete else "—"
    return page("Pilotage", f"""<p class="eyebrow">Suivi pédagogique</p><h1>Pilotage des promotions</h1>
<p>Les classements comparent uniquement les bulletins complets d’une même année, filière et niveau.</p>
<section class="panel"><form class="search-fields" method="get">{form}<div class="filter-submit"><button>Actualiser</button></div></form></section>
<div class="metrics"><article><strong>{len(records)}</strong><span>Inscriptions sélectionnées</span></article>
<article><strong>{len(complete)}</strong><span>Bulletins complets</span></article>
<article><strong>{rate}</strong><span>Validation parmi les bulletins complets</span></article>
<article><strong>{len(alerts)}</strong><span>Dossiers à vérifier</span></article></div>
<section class="panel section-gap"><h2>Dossiers à vérifier</h2><div class="table-scroll"><table><thead><tr><th>Matricule</th><th>Étudiant</th><th>Promotion</th><th>Points à vérifier</th><th>Actions</th></tr></thead>
<tbody>{''.join(alerts) or '<tr><td colspan="5">Aucune alerte sur cette sélection.</td></tr>'}</tbody></table></div>
<p class="help">Le seuil de suivi des absences est fixé à 6 h non justifiées pour le projet. Les alertes servent à vérifier les dossiers et ne déclenchent aucune sanction.</p></section>
<section class="panel section-gap"><h2>Classement par promotion</h2><div class="table-scroll"><table><thead><tr><th>Rang</th><th>Matricule</th><th>Étudiant</th><th>Promotion</th><th>Moyenne /20</th><th>Résultat</th><th>Action</th></tr></thead>
<tbody>{''.join(ranked) or '<tr><td colspan="7">Aucun bulletin complet dans cette sélection.</td></tr>'}</tbody></table></div>
<p class="help">Les moyennes non arrondies déterminent les rangs. Les ex æquo partagent le même rang. Les dossiers incomplets restent hors classement.</p></section>""")
