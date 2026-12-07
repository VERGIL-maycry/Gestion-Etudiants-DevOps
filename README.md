# Projet n° 5 — Système de gestion des étudiants avec architecture DevOps

Le registre s’adresse aux agents de scolarité des universités et écoles supérieures. Après connexion, il permet de créer, consulter et modifier les fiches étudiantes. L’administrateur peut aussi supprimer les fiches sans historique, gérer les comptes et définir les modules. La recherche par matricule ou par nom se combine avec les filtres de filière et de niveau. Le registre exporte les résultats en CSV et le menu Statistiques affiche les effectifs par filière et par niveau.

La partie pédagogique permet de saisir et corriger les notes sur 20 par inscription, de calculer une moyenne pondérée et de consulter un bulletin imprimable. Le tableau de bord affiche les effectifs et le journal conserve les opérations avec le compte responsable.

## Démarrer la démonstration

Ouvrir PowerShell dans le dossier contenant `app.py`. Avec Python 3.11 ou supérieur installé, lancer les commandes suivantes.

```powershell
python -B app.py --seed --db data/demo.db
```

Ouvrir [la connexion locale](http://127.0.0.1:8000/connexion). Les douze fiches de départ sont fictives. Pour arrêter le serveur, utiliser **Ctrl+C**. Le fichier `data/demo.db` conserve les modifications. Pour répéter avec un registre neuf, lancer avec un autre nom de fichier, par exemple `--db data/repetition.db`.

L’option `--seed` crée les trois comptes de démonstration ci-dessous, trois modules et trois notes pour Lina El Amrani, année 2026-2027. Elle conserve les données et mots de passe déjà présents.

| Compte de démonstration | Identifiant | Mot de passe |
|---|---|---|
| Administrateur | `admin` | `AdminDemo!2026` |
| Agent | `agent` | `AgentDemo!2026` |
| Étudiant, lié à ETU-001 | `etudiant` | `EtudiantDemo!2026` |

Pour une base sans comptes de démonstration, créer le premier administrateur par saisie interactive avant de démarrer le serveur.

```powershell
python -B app.py --db data/ecole.db --create-admin
python -B app.py --db data/ecole.db
```

La page **Comptes** permet ensuite de créer et suspendre les utilisateurs. **Mon compte** permet à chaque utilisateur de changer son mot de passe.

## Espace étudiant personnel

Le rôle **Étudiant** donne accès à un portail distinct, lié à une fiche étudiante par son identifiant interne. Le compte de démonstration `etudiant` est associé à ETU-001. L’administrateur peut créer d’autres comptes dans **Comptes** en choisissant le rôle Étudiant et une fiche disponible. Une fiche ne peut être liée qu’à un compte et reste protégée contre la suppression tant que ce lien existe.

Après connexion, l’étudiant accède à **Mon espace**, **Mes notes**, **Mes absences**, **Mes documents** et **Mon compte**. Il choisit une de ses années d’inscription pour consulter ses résultats. Les notes et les absences sont en lecture seule. Le serveur déduit l’identité étudiante de la session. Les paramètres d’URL et de formulaire ne permettent pas de choisir un autre étudiant, et les routes de gestion sont refusées à ce rôle.

La migration de l’ancien schéma des comptes conserve les identifiants, les mots de passe et les sessions existantes en ajoutant le troisième rôle. Les nouvelles tables sont créées automatiquement.

## Demandes et édition de documents

Depuis **Mes documents**, l’étudiant peut demander une attestation d’inscription ou un relevé pour une de ses inscriptions. Le relevé exige un bulletin complet. Il peut suivre les états En attente, Disponible et Refusée ainsi que la réponse de la scolarité.

Les agents et administrateurs traitent les demandes dans le menu **Documents**. Un refus exige un motif et permet à l’étudiant d’envoyer une nouvelle demande. Une demande déjà traitée ne peut pas être traitée une deuxième fois. Une demande active ou un document disponible bloque les doublons pour le même étudiant, la même année et le même type.

À l’approbation, l’application conserve un instantané de l’identité, de l’inscription et, pour un relevé, des modules et notes. Une correction ultérieure de la fiche ou des notes conserve le document déjà émis tel qu’il était lors de l’approbation. L’étudiant peut ouvrir uniquement ses documents approuvés. Les agents et administrateurs peuvent aussi les consulter pour le traitement.

Les documents sont des pages imprimables avec une référence `DOC-000001` et la date d’émission. **Ctrl+P** permet de les imprimer ou de les enregistrer en PDF. Ils portent une mention de démonstration et ne comportent aucune signature officielle.

## Accès et sessions

| Opération | Agent | Administrateur |
|---|---|---|
| Consulter, créer et modifier une fiche | Oui | Oui |
| Ajouter une inscription et saisir des notes | Oui | Oui |
| Consulter les résultats, les statistiques et les bulletins | Oui | Oui |
| Gérer les modules et leurs coefficients | — | Oui |
| Créer ou suspendre les comptes | — | Oui |
| Consulter le journal et supprimer une fiche sans historique | — | Oui |

Les mots de passe sont stockés sous forme de dérivés PBKDF2-HMAC-SHA256 avec un sel et 600 000 itérations. Les sessions utilisent un identifiant aléatoire, dont seule l’empreinte SHA-256 est enregistrée en base. Elles expirent après huit heures et sont révoquées à la déconnexion, à la suspension ou au changement de mot de passe. Le cookie utilise HttpOnly et SameSite=Lax, ainsi que Secure quand la connexion est HTTPS. Les formulaires utilisent un jeton CSRF propre à la session. Cinq échecs consécutifs pour un identifiant bloquent ses connexions pendant cinq minutes.

La conception utilise les primitives de la bibliothèque standard Python et les recommandations de gestion de session et de jetons CSRF. [Documentation hashlib](https://docs.python.org/3/library/hashlib.html), [gestion des sessions OWASP](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html), [protection CSRF OWASP](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html)

## Modules, notes et bulletins

Un module est défini par son code, son intitulé, son année, sa filière, son niveau et un coefficient entier de 1 à 10. L’administrateur peut modifier ou supprimer un module avant la première note. Dès qu’il possède une note, la base protège sa définition pour préserver l’historique.

Chaque note est rattachée à un module et à une inscription existante du même cursus et de la même année. La saisie accepte les valeurs entre 0 et 20, avec deux décimales au maximum. Une note égale à zéro est une note saisie. Une note manquante reste en attente.

La moyenne pondérée est calculée avec les coefficients des modules notés. Elle reste **provisoire** tant que tous les modules ne sont pas notés. Pour un bulletin complet, la règle de démonstration valide une moyenne non arrondie supérieure ou égale à 10/20, sans note éliminatoire. Cette règle est un choix du projet et devra être adaptée au règlement de l’établissement.

Le jeu fictif donne `(16 × 3 + 14 × 2 + 12 × 2) / 7 = 14,29 /20`. Modifier la note WEB de 14 à 17,50 donne une moyenne de 15,29. Le menu **Résultats** permet d’ouvrir le formulaire de notes puis le bulletin. Sur le bulletin, **Ctrl+P** permet l’impression ou l’enregistrement en PDF depuis le navigateur.

## Absences et suivi pédagogique

Le menu **Absences** regroupe les séances manquées, avec filtres par année, matricule et justification. Depuis une inscription, **Absences** ouvre le suivi individuel et la saisie d’une séance liée à un module du cursus. Les administrateurs et les agents peuvent enregistrer, corriger et justifier les séances.

Chaque séance conserve sa date, son heure de début, sa durée par pas de 30 minutes (de 0,5 à 8 heures) et son motif éventuel. Une date doit être passée ou courante et appartenir à l’une des deux années de l’inscription. L’application et la base refusent les chevauchements d’horaires pour un étudiant. Un module possédant des absences est protégé contre les changements de définition et la suppression.

Une justification exige un motif ou une référence. Elle conserve la séance et sa durée dans l’historique, tout en retirant ces heures du total non justifié. Le seuil de suivi choisi pour le projet est de **6 heures non justifiées**. Il déclenche une alerte de vérification du dossier et conserve les résultats académiques tels quels.

L’option `--seed` ajoute trois séances fictives pour ETU-001, soit huit heures d’absence dont six non justifiées.

## Pilotage des promotions

Le menu **Pilotage** permet de sélectionner une année, une filière et un niveau. Il présente le nombre d’inscriptions sélectionnées, les bulletins complets, la part de validations parmi ces bulletins et les dossiers à vérifier. Les alertes signalent les modules à définir, les notes manquantes, les moyennes complètes sous 10/20 et les absences non justifiées atteignant le seuil de suivi.

Les classements comparent les bulletins complets d’une même année, filière et niveau. Ils utilisent les moyennes non arrondies. Les ex æquo partagent le même rang et les bulletins incomplets restent hors classement.

## Import de lots CSV

L’administrateur dispose du menu **Import CSV**. Il peut choisir un fichier UTF-8 ou coller son contenu. Le fichier doit comporter au maximum **200 fiches et 64 Ko**. Les séparateurs point-virgule et virgule sont acceptés, ainsi que les en-têtes accentués de l’export du registre.

```csv
matricule;nom;prenom;filiere;niveau
IMP-101;Alaoui;Sara;Informatique;S5
IMP-102;Bennis;Yassine;Gestion;S3
```

La prévisualisation valide toutes les lignes avec les mêmes règles que le formulaire étudiant. Les doublons dans le fichier ou dans la base et les lignes invalides bloquent le lot entier. La confirmation est liée par une signature au contenu prévisualisé et à la session. Elle revérifie les doublons dans une transaction avant d’enregistrer le lot. Une modification du contenu ou un redémarrage du serveur impose une nouvelle prévisualisation. Répéter un import déjà enregistré produit un refus de doublon.

## Démo de deux minutes

1. Montrer les fiches `ETU-001` et `ETU-002`. Elles portent le même nom et le même prénom.
2. Créer `ETU-003`, Lina El Amrani, Informatique, S5. Rechercher `etu-003` et montrer que la fiche apparaît.
3. Tenter de créer une nouvelle fiche avec `etu-001`. Montrer le message « Ce matricule est déjà utilisé », puis retrouver la fiche d’origine.
4. Si le temps le permet, modifier le niveau de `ETU-003`, puis montrer la confirmation de suppression.

## Architecture

Le menu **Inscriptions** liste les inscriptions et permet de filtrer par année universitaire. Depuis le registre, **Parcours** ouvre l’historique de l’étudiant et le formulaire d’inscription. Chaque inscription conserve sa filière et son niveau pour une année donnée. SQLite limite chaque étudiant à une inscription par année et protège les fiches qui possèdent un historique contre la suppression.

La table des inscriptions est créée automatiquement à l’ouverture d’une base existante. Les fiches existantes gardent leurs champs et leur historique commence avec les inscriptions saisies. L’option `--seed` ajoute aussi trois exemples fictifs d’inscriptions.

```text
Navigateur (formulaires HTML / CSS)
              ↕ HTTP
Application Python (routes, validation, opérations sur les fiches)
              ↕ SQL paramétré
SQLite (fichier persistant)
```

La table `etudiants` contient un identifiant technique interne et cinq champs métier obligatoires. Le matricule est stocké en texte, normalisé en majuscules et protégé par une contrainte `UNIQUE`. L’identifiant interne reste stable si le matricule est modifié. Une tentative de doublon reçoit une réponse HTTP 409 et conserve la fiche existante.

Python et SQLite permettent une démonstration locale avec la bibliothèque standard. `app.py` gère le registre et les inscriptions, `securite.py` les comptes et les accès, `pedagogie.py` les modules et les résultats, `suivi.py` les absences et le pilotage, `importation.py` l’import CSV et `portail.py` l’espace étudiant et les documents. Les tables supplémentaires sont créées automatiquement dans une ancienne base, en conservant les fiches et les inscriptions. Pour un usage en établissement, il restera à configurer un serveur de production, HTTPS et les règles pédagogiques officielles.

## Tests et DevOps

```powershell
python -B -m unittest -v
```

Les tests utilisent des bases temporaires. Ils couvrent les parcours du registre, les inscriptions, les sessions, les permissions, les comptes suspendus, les mots de passe, les modules, les notes, les moyennes pondérées, le bulletin, le journal, la sauvegarde/restauration et l’ouverture des anciennes bases. Ils vérifient aussi la prévisualisation et l’atomicité des imports, les doublons concurrents, les horaires d’absence, les justifications, les classements, l’isolation des données étudiantes, les demandes de documents et la conservation des instantanés approuvés.

Pour utiliser Docker Desktop, arrêter d’abord le serveur Python s’il utilise le port 8000. Puis lancer les commandes suivantes.

```powershell
docker compose up --build --detach --wait
Invoke-RestMethod http://127.0.0.1:8000/health
docker compose logs --tail 20
docker compose down
```

Le volume Compose `donnees` garde la base après `docker compose down`. Le conteneur démarre avec un registre vide à sa première exécution. L’URL `/health` vérifie que l’application accède aux tables des étudiants et des inscriptions. Le conteneur et le workflow utilisent Python 3.12.

Pour ajouter les douze fiches fictives dans le conteneur, exécuter cette commande une fois le service démarré.

```powershell
docker compose exec -T scolarite python -c "from app import init_db; from pathlib import Path; init_db(Path('/app/data/etudiants.db'), seed=True)"
```

Le workflow `.github/workflows/ci.yml` exécute les tests, construit l’image et vérifie le service sous Docker à chaque push ou pull request. Pour le faire tourner à distance, ajouter le projet à un dépôt GitHub et ouvrir l’onglet **Actions**. Le projet contient la configuration CI. Un déploiement distant reste une étape distincte.

La version enrichie a été vérifiée localement avec Docker. Le résultat distant du workflow doit être vérifié dans l’onglet Actions du dépôt après envoi des modifications.

Le serveur local traite plusieurs connexions en parallèle et limite à dix secondes l’attente sur une connexion inactive. Le test `test_server.py` vérifie qu’une préconnexion de navigateur ne bloque pas l’ouverture du site.

## Sauvegarde et restauration

L’outil vérifie la cohérence SQLite et les références d’inscription. Il crée une copie cohérente même si le serveur fonctionne. Les comptes, les notes et le journal sont conservés, tandis que les sessions sont retirées de la copie pour demander une nouvelle connexion après restauration. Choisir un nouveau nom de destination à chaque utilisation. Une destination existante est refusée afin de préserver son contenu.

```powershell
python -B sauvegarde.py sauvegarder --source data/demo.db --destination data/sauvegarde.db
python -B sauvegarde.py restaurer --source data/sauvegarde.db --destination data/restauration.db
python -B app.py --db data/restauration.db
```

Arrêter le serveur qui utilise le port 8000 avant de démarrer le serveur de restauration. Pour sauvegarder les données du conteneur, utiliser les commandes suivantes. Les fichiers restent dans son volume persistant.

```powershell
docker compose exec -T scolarite python sauvegarde.py sauvegarder --source data/etudiants.db --destination data/copiedemo.db
docker compose exec -T scolarite python sauvegarde.py restaurer --source data/copiedemo.db --destination data/restoreddemo.db
```

## Présentation du 8 décembre 2026

Durée totale de cinq minutes pour deux intervenants, soit environ 2 min 30 par personne. Le PowerPoint créé avant ces extensions devra être actualisé pour intégrer les comptes, les résultats, les absences, l’import, le pilotage et l’espace étudiant.

## Publier la version enrichie

Les commandes suivantes sont à exécuter par le propriétaire du dépôt après vérification locale.

```powershell
git status --short
git add -- app.py securite.py pedagogie.py suivi.py importation.py sauvegarde.py
git add -- portail.py test_portail.py
git add -- test_server.py test_empty_states.py
git add -- style.css plateforme.js test_app.py test_avance.py test_operations.py
git add -- README.md Dockerfile compose.yaml .dockerignore .github/workflows/ci.yml
git add -- livrables/Exemple_Import_Etudiants.csv
git diff --cached --stat
git commit -m "Ajouter les comptes les resultats les absences et le pilotage"
git push
```

La sélection inclut le code et le CSV fictif. Les bases locales restent exclues par le fichier `.gitignore`. Vérifier ensuite le résultat du workflow dans l’onglet **Actions** du dépôt.

## Lots du projet

| Étape | Résultat à présenter |
|---|---|
| Semaine 1 · Cadrage | Public cible, agent de scolarité, périmètre de la fiche. |
| Semaine 2 · Conception | Parcours HTTP, application Python, table SQLite, matricule unique. |
| Semaine 3 · Réalisation | Démonstration du registre, tests locaux, conteneur et workflow CI configurés. |

Les semaines structurent les lots de travail présentés. L’état d’avancement décrit les livrables disponibles au moment de l’oral.
