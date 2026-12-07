"""Comptes, sessions et contrôle des accès."""

import hashlib
import hmac
import re
import secrets
import sqlite3
import time
from contextlib import closing
from contextvars import ContextVar
from html import escape
from http.cookies import CookieError, SimpleCookie
from io import BytesIO
from urllib.parse import parse_qs, urlsplit

current_account = ContextVar("current_account", default=None)
SESSION_SECONDS = 8 * 3600
PASSWORD_ITERATIONS = 600_000
DEMO_ACCOUNTS = (
    ("admin", "Administrateur démo", "AdminDemo!2026", "admin"),
    ("agent", "Agent de scolarité", "AgentDemo!2026", "agent"),
)


def hash_password(password):
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), PASSWORD_ITERATIONS)
    return str(PASSWORD_ITERATIONS) + "$" + salt + "$" + digest.hex()


def password_matches(password, encoded):
    iterations, salt, expected = encoded.split("$")
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iterations))
    return hmac.compare_digest(digest.hex(), expected)


def migrate_account_roles(db):
    schema = db.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'utilisateurs'").fetchone()
    if not schema or "'etudiant'" in schema["sql"]:
        return
    # SQLite impose de reconstruire la table pour élargir sa contrainte CHECK.
    # Les identifiants restent identiques pour conserver les références et sessions.
    if db.in_transaction:
        raise RuntimeError("La migration des comptes doit précéder les écritures.")
    db.execute("PRAGMA foreign_keys = OFF")
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE utilisateurs_migration (
            id INTEGER PRIMARY KEY, identifiant TEXT NOT NULL COLLATE NOCASE UNIQUE,
            nom TEXT NOT NULL, mot_de_passe TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('admin', 'agent', 'etudiant')),
            actif INTEGER NOT NULL DEFAULT 1 CHECK (actif IN (0, 1)))""")
        db.execute("INSERT INTO utilisateurs_migration SELECT id, identifiant, nom, mot_de_passe, role, actif FROM utilisateurs")
        db.execute("DROP TABLE utilisateurs")
        db.execute("ALTER TABLE utilisateurs_migration RENAME TO utilisateurs")
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("La migration a détecté une référence de compte invalide.")
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.execute("PRAGMA foreign_keys = ON")


def initialize_security(db, seed):
    db.execute("""CREATE TABLE IF NOT EXISTS utilisateurs (
        id INTEGER PRIMARY KEY, identifiant TEXT NOT NULL COLLATE NOCASE UNIQUE,
        nom TEXT NOT NULL, mot_de_passe TEXT NOT NULL,
        role TEXT NOT NULL CHECK (role IN ('admin', 'agent', 'etudiant')),
        actif INTEGER NOT NULL DEFAULT 1 CHECK (actif IN (0, 1)))""")
    db.execute("""CREATE TABLE IF NOT EXISTS profils_etudiants (
        utilisateur_id INTEGER PRIMARY KEY REFERENCES utilisateurs(id) ON DELETE CASCADE,
        etudiant_id INTEGER NOT NULL UNIQUE REFERENCES etudiants(id) ON DELETE RESTRICT)""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS profil_role_etudiant
        BEFORE INSERT ON profils_etudiants WHEN NOT EXISTS (
            SELECT 1 FROM utilisateurs WHERE id = NEW.utilisateur_id AND role = 'etudiant')
        BEGIN SELECT RAISE(ABORT, 'Role etudiant requis'); END""")
    db.execute("""CREATE TABLE IF NOT EXISTS sessions (
        empreinte TEXT PRIMARY KEY, utilisateur_id INTEGER REFERENCES utilisateurs(id) ON DELETE CASCADE,
        csrf TEXT NOT NULL, expiration INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS tentatives_connexion (
        identifiant TEXT PRIMARY KEY, echecs INTEGER NOT NULL, depuis INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS journal (
        id INTEGER PRIMARY KEY, date TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now')),
        acteur TEXT NOT NULL, action TEXT NOT NULL, cible TEXT NOT NULL)""")
    if seed:
        for login, name, password, role in DEMO_ACCOUNTS:
            if not db.execute("SELECT 1 FROM utilisateurs WHERE identifiant = ?", (login,)).fetchone():
                db.execute("INSERT INTO utilisateurs (identifiant, nom, mot_de_passe, role) VALUES (?, ?, ?, ?)",
                           (login, name, hash_password(password), role))


def audit(db, actor, action, target):
    db.execute("INSERT INTO journal (acteur, action, cible) VALUES (?, ?, ?)", (actor, action, target))


def read_form(environ):
    if environ.get("HTTP_ORIGIN"):
        origin = urlsplit(environ["HTTP_ORIGIN"])
        if origin.netloc != environ.get("HTTP_HOST") or origin.scheme != environ.get("wsgi.url_scheme", "http"):
            raise ValueError("Origine de la requête refusée.")
    length = int(environ.get("CONTENT_LENGTH") or 0)
    limit = 524288 if environ.get("PATH_INFO") == "/importer" else 16384
    if not 0 <= length <= limit:
        raise ValueError("Formulaire trop volumineux.")
    payload = environ["wsgi.input"].read(length)
    environ["wsgi.input"] = BytesIO(payload)
    return {key: values[0] for key, values in parse_qs(payload.decode("utf-8"), max_num_fields=20).items()}


def account_form(token, students, error="", values=None):
    values = values or {}
    message = f'<p class="error" role="alert">{escape(error)}</p>' if error else ""
    roles = "".join(f'<option value="{value}" {"selected" if values.get("role", "agent") == value else ""}>{label}</option>'
                    for value, label in (("agent", "Agent"), ("admin", "Administrateur"), ("etudiant", "Étudiant")))
    options = "".join(f'<option value="{row["id"]}" {"selected" if str(row["id"]) == values.get("etudiant_id") else ""}>{escape(row["matricule"])} — {escape(row["prenom"])} {escape(row["nom"])}</option>' for row in students)
    return f"""<h2>Créer un compte</h2>{message}<form class="editor" method="post">
<input type="hidden" name="token" value="{token}">
<label for="identifiant">Identifiant</label><input id="identifiant" name="identifiant" maxlength="40" value="{escape(values.get('identifiant', ''))}" required>
<label for="nom">Nom affiché</label><input id="nom" name="nom" maxlength="80" value="{escape(values.get('nom', ''))}" required>
<label for="password">Mot de passe initial</label><input id="password" name="password" type="password" minlength="12" maxlength="128" autocomplete="new-password" required>
<label for="role">Rôle</label><select id="role" name="role">{roles}</select>
<label for="etudiant_id">Fiche étudiante, pour le rôle Étudiant</label><select id="etudiant_id" name="etudiant_id"><option value="">Choisir pour un compte étudiant</option>{options}</select>
<p>Le mot de passe doit contenir entre 12 et 128 caractères.</p><button>Créer le compte</button></form>"""


def secure_application(inner, path, connect, page):
    dummy_password = hash_password(secrets.token_urlsafe(24))

    def application(environ, start_response):
        method = environ["REQUEST_METHOD"]
        route = environ.get("PATH_INFO", "/")
        if method == "GET" and route in {"/health", "/style.css", "/plateforme.js"}:
            return inner(environ, start_response)
        if method not in {"GET", "POST"}:
            start_response("405 Method Not Allowed", [("Content-Type", "text/plain"), ("Content-Length", "0"), ("Allow", "GET, POST")])
            return [b""]
        with closing(connect(path)) as db, db:
            cookie = SimpleCookie()
            try:
                cookie.load(environ.get("HTTP_COOKIE", ""))
            except CookieError:
                cookie = SimpleCookie()
            raw_session = cookie["scolarite_session"].value if "scolarite_session" in cookie else ""
            fingerprint = hashlib.sha256(raw_session.encode()).hexdigest()
            now = int(time.time())
            db.execute("DELETE FROM sessions WHERE expiration <= ?", (now,))
            session = db.execute("""SELECT sessions.*, utilisateurs.nom, utilisateurs.identifiant, utilisateurs.role, utilisateurs.actif, profils_etudiants.etudiant_id
                FROM sessions LEFT JOIN utilisateurs ON utilisateurs.id = sessions.utilisateur_id
                LEFT JOIN profils_etudiants ON profils_etudiants.utilisateur_id = utilisateurs.id WHERE empreinte = ?""",
                (fingerprint,)).fetchone()
            if session and session["utilisateur_id"] and not session["actif"]:
                db.execute("DELETE FROM sessions WHERE empreinte = ?", (fingerprint,))
                session = None
            account = dict(session) if session and session["utilisateur_id"] else None
            context = current_account.set(account)
            extra_headers = []

            def set_session(user_id):
                nonlocal raw_session, fingerprint, session
                db.execute("DELETE FROM sessions WHERE empreinte = ?", (fingerprint,))
                raw_session = secrets.token_urlsafe(32)
                fingerprint = hashlib.sha256(raw_session.encode()).hexdigest()
                csrf = secrets.token_urlsafe(32)
                db.execute("INSERT INTO sessions VALUES (?, ?, ?, ?)", (fingerprint, user_id, csrf, now + SESSION_SECONDS))
                session = {"csrf": csrf}
                secure = "; Secure" if environ.get("wsgi.url_scheme") == "https" else ""
                extra_headers.append(("Set-Cookie", f"scolarite_session={raw_session}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_SECONDS}{secure}"))
                db.commit()

            def send(status, content="", location=None):
                body = content.encode("utf-8")
                headers = [
                    ("Content-Type", "text/html; charset=utf-8"), ("Content-Length", str(len(body))),
                    ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                    ("Content-Security-Policy", "default-src 'self'; style-src 'self'; form-action 'self'; frame-ancestors 'none'"),
                    *extra_headers,
                ]
                if location:
                    headers.append(("Location", location))
                db.commit()
                start_response(status, headers)
                return [body]

            try:
                if not session:
                    set_session(None)
                csrf = session["csrf"]
                form = {}
                if method == "POST":
                    try:
                        form = read_form(environ)
                    except (ValueError, UnicodeError):
                        return send("400 Bad Request", page("Erreur", '<h1>Formulaire illisible ou origine refusée</h1>'))
                    if not hmac.compare_digest(form.get("token", "").encode(), csrf.encode()):
                        return send("403 Forbidden", page("Erreur", '<h1>Rechargez la page avant de réessayer</h1>'))
                if route == "/connexion":
                    if account:
                        return send("303 See Other", location="/espace-etudiant" if account["role"] == "etudiant" else "/tableau-de-bord")
                    message, status = "", "200 OK"
                    if method == "POST":
                        login = form.get("identifiant", "").strip().lower()[:40]
                        password = form.get("password", "")
                        attempt_key = hashlib.sha256(login.encode()).hexdigest()
                        attempt = db.execute("SELECT * FROM tentatives_connexion WHERE identifiant = ?", (attempt_key,)).fetchone()
                        if attempt and now - attempt["depuis"] >= 300:
                            db.execute("DELETE FROM tentatives_connexion WHERE identifiant = ?", (attempt_key,))
                            attempt = None
                        if attempt and attempt["echecs"] >= 5:
                            message, status = "Trop de tentatives. Réessayez dans cinq minutes.", "429 Too Many Requests"
                        else:
                            user = db.execute("SELECT * FROM utilisateurs WHERE identifiant = ?", (login,)).fetchone()
                            valid = password_matches(password[:128], user["mot_de_passe"] if user else dummy_password)
                            if user and user["actif"] and valid and len(password) <= 128:
                                db.execute("DELETE FROM tentatives_connexion WHERE identifiant = ?", (attempt_key,))
                                audit(db, user["identifiant"], "Connexion", "/connexion")
                                set_session(user["id"])
                                return send("303 See Other", location="/espace-etudiant" if user["role"] == "etudiant" else "/tableau-de-bord")
                            db.execute("""INSERT INTO tentatives_connexion VALUES (?, 1, ?)
                                ON CONFLICT(identifiant) DO UPDATE SET echecs = echecs + 1""", (attempt_key, now))
                            message, status = "Identifiant ou mot de passe incorrect.", "401 Unauthorized"
                    error = f'<p class="error" role="alert">{message}</p>' if message else ""
                    return send(status, page("Connexion", f"""
<div class="login-heading"><p class="eyebrow">Espace scolarité</p><h1>Connexion</h1>
<p>Accédez au suivi des étudiants et des résultats universitaires.</p></div>
<form class="panel editor login-form" method="post">{error}<input type="hidden" name="token" value="{csrf}">
<label for="identifiant">Identifiant</label><input id="identifiant" name="identifiant" maxlength="40" autocomplete="username" required autofocus>
<label for="password">Mot de passe</label><input id="password" name="password" type="password" maxlength="128" autocomplete="current-password" required>
<button type="submit">Se connecter</button></form>"""))
                if not account:
                    return send("303 See Other", location="/connexion")
                environ["scolarite.csrf"] = csrf
                environ["scolarite.account"] = account
                if account["role"] == "etudiant":
                    if not account["etudiant_id"]:
                        return send("403 Forbidden", page("Compte à vérifier", "<h1>Contactez la scolarité pour rattacher votre compte à votre fiche.</h1>"))
                    if route in {"/", "/tableau-de-bord"}:
                        return send("303 See Other", location="/espace-etudiant")
                    student_route = route in {"/espace-etudiant", "/espace-etudiant/notes", "/espace-etudiant/absences", "/espace-etudiant/documents", "/compte", "/deconnexion"} or re.fullmatch(r"/documents/[0-9]{1,19}/imprimer", route)
                    if not student_route:
                        return send("403 Forbidden", page("Accès refusé", "<h1>Cette page est réservée au service de scolarité.</h1>"))
                if route == "/deconnexion":
                    if method == "GET":
                        return send("303 See Other", location="/tableau-de-bord")
                    db.execute("DELETE FROM sessions WHERE empreinte = ?", (fingerprint,))
                    extra_headers.append(("Set-Cookie", "scolarite_session=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"))
                    return send("303 See Other", location="/connexion")
                if route == "/compte":
                    error, status = "", "200 OK"
                    if method == "POST":
                        password = form.get("nouveau", "")
                        user = db.execute("SELECT * FROM utilisateurs WHERE id = ?", (account["utilisateur_id"],)).fetchone()
                        if not password_matches(form.get("actuel", "")[:128], user["mot_de_passe"]):
                            error, status = "Le mot de passe actuel est incorrect.", "422 Unprocessable Content"
                        elif not 12 <= len(password) <= 128:
                            error, status = "Le nouveau mot de passe doit contenir entre 12 et 128 caractères.", "422 Unprocessable Content"
                        else:
                            db.execute("UPDATE utilisateurs SET mot_de_passe = ? WHERE id = ?", (hash_password(password), user["id"]))
                            db.execute("DELETE FROM sessions WHERE utilisateur_id = ?", (user["id"],))
                            audit(db, user["identifiant"], "Changement de mot de passe", "/compte")
                            set_session(user["id"])
                            return send("303 See Other", location="/tableau-de-bord")
                    message = f'<p class="error" role="alert">{error}</p>' if error else ""
                    return send(status, page("Mon compte", f"""<h1>Mon compte</h1><p>{escape(account['nom'])} — {escape(account['role'])}</p>{message}
<form class="panel editor" method="post"><h2>Changer le mot de passe</h2><input type="hidden" name="token" value="{csrf}">
<label for="actuel">Mot de passe actuel</label><input id="actuel" name="actuel" type="password" maxlength="128" autocomplete="current-password" required>
<label for="nouveau">Nouveau mot de passe</label><input id="nouveau" name="nouveau" type="password" minlength="12" maxlength="128" autocomplete="new-password" required>
<button>Enregistrer le mot de passe</button></form>"""))
                admin_route = route in {"/utilisateurs", "/journal", "/importer"} or re.fullmatch(r"/utilisateurs/[0-9]{1,19}/activer", route) or route.endswith("/supprimer")
                if admin_route and account["role"] != "admin":
                    return send("403 Forbidden", page("Accès refusé", '<h1>Accès réservé à l’administrateur</h1>'))
                if route == "/journal":
                    entries = db.execute("SELECT * FROM journal ORDER BY id DESC LIMIT 100").fetchall()
                    rows = "".join(f'<tr><td>{escape(row["date"])}</td><td>{escape(row["acteur"])}</td><td>{escape(row["action"])}</td><td>{escape(row["cible"])}</td></tr>' for row in entries)
                    return send("200 OK", page("Journal", f"""<h1>Journal des opérations</h1><p>Les 100 dernières opérations. Horodatage UTC.</p>
<section class="panel table-scroll"><table><thead><tr><th>Date UTC</th><th>Compte</th><th>Action</th><th>Cible</th></tr></thead><tbody>{rows}</tbody></table></section>"""))
                toggle = re.fullmatch(r"/utilisateurs/([0-9]{1,19})/activer", route)
                if toggle:
                    if method != "POST":
                        return send("303 See Other", location="/utilisateurs")
                    user_id = toggle[1]
                    if int(user_id) == account["utilisateur_id"]:
                        return send("409 Conflict", page("Compte", '<h1>Votre propre compte doit rester actif</h1>'))
                    user = db.execute("SELECT * FROM utilisateurs WHERE id = ?", (user_id,)).fetchone()
                    if not user:
                        return send("404 Not Found", page("Compte", '<h1>Compte introuvable</h1>'))
                    db.execute("UPDATE utilisateurs SET actif = 1 - actif WHERE id = ?", (user_id,))
                    db.execute("DELETE FROM sessions WHERE utilisateur_id = ?", (user_id,))
                    audit(db, account["identifiant"], "Activation ou suspension du compte", str(user_id))
                    return send("303 See Other", location="/utilisateurs")
                if route == "/utilisateurs":
                    error, status = "", "200 OK"
                    if method == "POST":
                        login, name = form.get("identifiant", "").strip().lower(), form.get("nom", "").strip()
                        password, role = form.get("password", ""), form.get("role")
                        student_id = form.get("etudiant_id", "")
                        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{2,39}", login) or not 1 <= len(name) <= 80 or not 12 <= len(password) <= 128 or role not in {"admin", "agent", "etudiant"}:
                            error, status = "Vérifiez les champs. L’identifiant contient 3 à 40 lettres, chiffres, points, tirets ou underscores.", "422 Unprocessable Content"
                        elif role == "etudiant" and (not student_id.isascii() or not student_id.isdigit() or len(student_id) > 19 or not db.execute("SELECT 1 FROM etudiants WHERE id = ?", (student_id,)).fetchone()):
                            error, status = "Choisissez une fiche existante pour ce compte étudiant.", "422 Unprocessable Content"
                        else:
                            db.execute("SAVEPOINT nouveau_compte")
                            try:
                                user = db.execute("INSERT INTO utilisateurs (identifiant, nom, mot_de_passe, role) VALUES (?, ?, ?, ?)", (login, name, hash_password(password), role))
                                if role == "etudiant":
                                    db.execute("INSERT INTO profils_etudiants VALUES (?, ?)", (user.lastrowid, student_id))
                                audit(db, account["identifiant"], "Création de compte", login)
                                db.execute("RELEASE nouveau_compte")
                                return send("303 See Other", location="/utilisateurs")
                            except sqlite3.IntegrityError:
                                db.execute("ROLLBACK TO nouveau_compte")
                                db.execute("RELEASE nouveau_compte")
                                error, status = "Cet identifiant ou cette fiche étudiante possède déjà un compte.", "409 Conflict"
                    users = db.execute("""SELECT utilisateurs.*, etudiants.matricule FROM utilisateurs
                        LEFT JOIN profils_etudiants ON profils_etudiants.utilisateur_id = utilisateurs.id
                        LEFT JOIN etudiants ON etudiants.id = profils_etudiants.etudiant_id ORDER BY identifiant""").fetchall()
                    students = db.execute("""SELECT * FROM etudiants WHERE NOT EXISTS (
                        SELECT 1 FROM profils_etudiants WHERE profils_etudiants.etudiant_id = etudiants.id)
                        ORDER BY matricule""").fetchall()
                    rows = []
                    for user in users:
                        action = '<span>Votre compte</span>'
                        if user["id"] != account["utilisateur_id"]:
                            label = "Suspendre" if user["actif"] else "Réactiver"
                            action = f'<form method="post" action="/utilisateurs/{user["id"]}/activer"><input type="hidden" name="token" value="{csrf}"><button class="secondary">{label}</button></form>'
                        rows.append(f'<tr><td>{escape(user["identifiant"])}</td><td>{escape(user["nom"])}</td><td>{escape(user["role"])}</td><td>{escape(user["matricule"] or "—")}</td><td>{"Actif" if user["actif"] else "Suspendu"}</td><td>{action}</td></tr>')
                    return send(status, page("Comptes", f"""<h1>Comptes utilisateurs</h1><p>Les agents gèrent la scolarité et les notes. L’administrateur gère aussi les comptes et les modules. Chaque compte étudiant est rattaché à une fiche personnelle.</p>
<section class="panel table-scroll"><table><thead><tr><th>Identifiant</th><th>Nom</th><th>Rôle</th><th>Fiche étudiante</th><th>État</th><th>Action</th></tr></thead><tbody>{''.join(rows)}</tbody></table></section>
<section class="panel section-gap">{account_form(csrf, students, error, form)}</section>"""))
                db.commit()

                def secured_response(status, headers, exc_info=None):
                    if method == "POST" and status.startswith("303"):
                        with closing(connect(path)) as log_db, log_db:
                            target = route
                            if environ.get("QUERY_STRING"):
                                target += "?" + environ["QUERY_STRING"][:200]
                            if form.get("module_id", "").isdigit():
                                target += " module=" + form["module_id"][:19]
                            audit(log_db, account["identifiant"], "Enregistrement", target)
                    headers.extend([
                        ("Content-Security-Policy", "default-src 'self'; style-src 'self'; form-action 'self'; frame-ancestors 'none'"),
                        *extra_headers,
                    ])
                    return start_response(status, headers, exc_info)

                return inner(environ, secured_response)
            finally:
                current_account.reset(context)

    return application
