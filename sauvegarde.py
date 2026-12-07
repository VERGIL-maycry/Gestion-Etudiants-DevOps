"""Sauvegarder ou restaurer SQLite vers un nouveau fichier vérifié."""

import argparse
import sqlite3
from contextlib import closing
from pathlib import Path


def copy_database(source, destination):
    source = Path(source).resolve(strict=True)
    destination = Path(destination).resolve()
    if source == destination:
        raise ValueError("La source et la destination doivent être différentes.")
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as db:
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("La base source est endommagée.")
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("La base contient une référence d’inscription invalide.")
        db.execute("SELECT id, matricule, nom, prenom, filiere, niveau FROM etudiants LIMIT 0")
        db.execute("SELECT etudiant_id, annee, filiere, niveau FROM inscriptions LIMIT 0")
        destination.parent.mkdir(parents=True, exist_ok=True)
        # Réserver le nom sans remplacer une base ou une sauvegarde existante.
        with destination.open("xb"):
            pass
        try:
            with closing(sqlite3.connect(destination)) as target:
                db.backup(target)
                if target.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sessions'").fetchone():
                    target.execute("DELETE FROM sessions")
                    target.commit()
                if target.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError("La vérification de la copie a échoué.")
        except Exception:
            destination.unlink(missing_ok=True)
            raise
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("sauvegarder", "restaurer"))
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--destination", required=True, type=Path)
    args = parser.parse_args()
    try:
        result = copy_database(args.source, args.destination)
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"Opération interrompue. {error}\n")
    print(f"Copie vérifiée. {result}")
