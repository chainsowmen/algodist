# Prototype de stockage distribué avec codage Reed-Solomon

Projet d'algorithmique distribuée : un coordinateur (nœud central) répartit
chaque fichier sur N = k + m nœuds de stockage. Le fichier reste lisible
tant qu'au plus **m** nœuds sont en panne.

Tout est simulé dans un seul programme Python (pas de réseau). Seule la
bibliothèque standard est utilisée pour les maths ; matplotlib sert
uniquement au graphique.

## L'algorithme en bref

1. **Découpage** : le fichier est coupé en k morceaux de même taille
   (avec des zéros à la fin si besoin : le *padding*). La taille réelle est
   mémorisée pour retirer ce padding à la lecture.
2. **Encodage** : on multiplie le vecteur des k morceaux par une
   *matrice de distribution* F de taille (k+m) × k. Les k premières lignes
   de F sont l'identité, donc les k premiers morceaux codés sont les données
   elles-mêmes (code *systématique*) ; les m suivants sont des parités.
3. **Stockage** : le morceau i est envoyé sur le nœud i.
4. **Décodage** : avec n'importe quels k morceaux survivants, on prend les
   k lignes correspondantes de F, on inverse cette sous-matrice (Gauss-Jordan)
   et on retrouve les données : `D = A'^-1 × C'`.
5. **Réparation** : un nœud remplacé récupère son morceau en décodant les
   données, puis en réappliquant sa ligne de F.
6. **Mise à jour** : si le morceau de données j change, chaque parité est
   corrigée sans tout réencoder : `P_i' = P_i + F[k+i][j] × (D_j' − D_j)`.

### Pourquoi GF(2^8) ?

Les calculs se font dans le corps de Galois à 256 éléments : un élément =
un octet. L'addition est un XOR, la multiplication utilise des tables de
logarithmes (`gflog` / `gfilog`) construites avec le polynôme primitif
`0x11D`. Toutes les opérations restent dans [0, 255] et chaque élément non
nul a un inverse, ce qui permet de résoudre des systèmes linéaires.

### Pourquoi la matrice de Plank & Ding (2003) ?

Le tutoriel d'origine (Plank, CS-96-332) proposait une matrice dont
certaines sous-matrices k × k ne sont pas inversibles : certaines
combinaisons de pannes étaient irrécupérables. La correction (Plank & Ding,
CS-03-504) part d'une matrice de Vandermonde `V[i][j] = i^j` — dont toute
sous-matrice k × k est inversible — puis applique des **opérations sur les
colonnes** pour que le haut devienne l'identité. Les opérations sur les
colonnes conservent l'inversibilité de toutes les sous-matrices, donc le
code tolère vraiment *n'importe quelles* m pannes. Le test
`test_toute_sous_matrice_inversible` le vérifie exhaustivement.

## Organisation des fichiers

| Fichier           | Rôle |
|-------------------|------|
| `corps_galois.py` | Arithmétique GF(2^8) : addition, multiplication, division, inverse |
| `matrice.py`      | Produit matrice × vecteur, inversion par Gauss-Jordan |
| `reed_solomon.py` | Classe `ReedSolomon(k, m)` : matrice de distribution, `encoder`, `decoder` |
| `noeud.py`        | Classe `Noeud` : stocke des morceaux, peut tomber en panne |
| `central.py`      | Classe `Central` : écriture, lecture, réparation, mise à jour delta |
| `simulation.py`   | Scénarios commentés + Monte Carlo + graphique |
| `tests.py`        | Tests unitaires (`unittest`) |
| `noeud/`          | Version Docker : nœud de stockage HTTP (`noeud.py`, `Dockerfile`) |
| `central/`        | Version Docker : coordinateur HTTP (`central.py`), interface web (`interface.html`), journal des requêtes, pilotage Docker |
| `docker-compose.yml` | Version Docker : 1 central + 10 nœuds, un volume par nœud |
| `scenarios.py`    | Version Docker : 5 scénarios de pannes + graphiques |

## Lancer le code

Python 3.8 ou plus récent ; matplotlib pour le graphique
(`pip install matplotlib`).

```bash
python tests.py          # 27 tests unitaires
python simulation.py     # scénarios + graphique taux_reussite.png
```

Une panne simule la perte du disque : les morceaux du nœud sont effacés,
la réparation doit donc vraiment les recalculer.

## Exemple de sortie (`python simulation.py`)

```
======================================================================
Scénario 1 : écriture puis pannes tolérées (k=4, m=2)
======================================================================
  SHA-256 d'origine : e81d1e3c29bf4d1f...
[Central] Écriture de 'rapport.txt' (341 octets) : 4 morceaux de données + 2 de parité, 86 octets chacun
[Central] Nœud 0 en panne !
[Central] Lecture de 'rapport.txt' : morceaux absents [0]
[Central] Morceaux de données [0] reconstruits par décodage
  SHA-256 relu : e81d1e3c29bf4d1f... -> IDENTIQUE
[Central] Nœud 2 en panne !
[Central] Lecture de 'rapport.txt' : morceaux absents [0, 2]
[Central] Morceaux de données [0, 2] reconstruits par décodage
  SHA-256 relu : e81d1e3c29bf4d1f... -> IDENTIQUE
[Central] Nœud 0 remplacé, reconstruction de ses morceaux...
[Central]   'rapport.txt' : morceau 0 reconstruit à partir des morceaux [1, 3, 4, 5]
[Central] Nœud 2 remplacé, reconstruction de ses morceaux...
[Central]   'rapport.txt' : morceau 2 reconstruit à partir des morceaux [0, 1, 3, 4]
  Morceaux reconstruits identiques aux originaux : OK
[Central] Lecture de 'rapport.txt' directe (aucun décodage nécessaire)
  SHA-256 relu : e81d1e3c29bf4d1f... -> IDENTIQUE

======================================================================
Scénario 2 : 3 pannes (au-delà de la tolérance m=2)
======================================================================
[Central] Écriture de 'rapport.txt' (341 octets) : 4 morceaux de données + 2 de parité, 86 octets chacun
[Central] Nœud 0 en panne !
[Central] Nœud 4 en panne !
[Central] Nœud 5 en panne !
[Central] Lecture de 'rapport.txt' : morceaux absents [0, 4, 5]
[Central] ÉCHEC de lecture de 'rapport.txt' : Seulement 3 morceau(x) disponible(s), il en faut au moins 4
  Échec propre, exception attrapée : ErreurLecture(Seulement 3 morceau(x) disponible(s), il en faut au moins 4)

======================================================================
Scénario 3 : mise à jour d'un morceau avec la formule delta
======================================================================
[Central] Écriture de 'rapport.txt' (341 octets) : 4 morceaux de données + 2 de parité, 86 octets chacun
[Central] Mise à jour de 'rapport.txt', morceau 1 (formule delta)
[Central]   Parité du nœud 4 mise à jour
[Central]   Parité du nœud 5 mise à jour
  Parités delta == parités d'un réencodage complet : OK
[Central] Nœud 1 en panne !
[Central] Nœud 2 en panne !
[Central] Lecture de 'rapport.txt' : morceaux absents [1, 2]
[Central] Morceaux de données [1, 2] reconstruits par décodage
  SHA-256 relu : a11758d4f2b4e2f3... -> IDENTIQUE

======================================================================
Scénario 4 : Monte Carlo (1000 essais, pannes aléatoires)
======================================================================
  Pannes | Essais | Réussites |    Taux
  ---------------------------------------
       0 |    136 |       136 |  100.0%
       1 |    156 |       156 |  100.0%
       2 |    134 |       134 |  100.0%
       3 |    153 |         0 |    0.0%
       4 |    139 |         0 |    0.0%
       5 |    128 |         0 |    0.0%
       6 |    154 |         0 |    0.0%
  Graphique enregistré dans taux_reussite.png

Simulation terminée.
```

Le résultat du Monte Carlo illustre la propriété **MDS** (*Maximum Distance
Separable*) : 100 % de réussite jusqu'à m pannes, 0 % au-delà, quels que
soient les nœuds touchés. Avec la matrice incorrecte de 1996, pour
certains paramètres (k, m), des combinaisons de pannes pourtant ≤ m
deviennent irrécupérables.

![Taux de réussite](taux_reussite.png)

## Limites du prototype

- Version locale : pas de réseau ni de concurrence (voir la version Docker ci-dessous).
- La mise à jour exige que le nœud de données concerné soit vivant.
- Les performances ne sont pas visées : les calculs se font octet par
  octet en Python pur, pour rester lisibles.

---

# Simulation distribuée avec Docker

La même logique Reed-Solomon (`corps_galois.py`, `matrice.py`,
`reed_solomon.py`, réutilisés tels quels) tourne cette fois sur
**11 conteneurs** qui communiquent en HTTP : un central et 10 nœuds de
stockage, avec **k = 6** morceaux de données et **m = 4** parités. Le
système tolère donc **4 pannes** quelconques.

## Architecture

```
                 machine hôte
   scenarios.py ──── HTTP localhost:8000 ────┐
        │                                    │
        │ docker stop / start / exec         ▼
        │                        ┌────────────────────────┐
        │                        │ central  (Flask :8000) │  volume meta_central
        │                        │ découpe, encode,       │  -> /meta/metadonnees.json
        │                        │ décode, répare         │     (taille d'origine)
        │                        └───────────┬────────────┘
        │              réseau Docker "reseau_stockage" (HTTP, timeout 1 s)
        │    ┌──────────┬──────────┬─────────┴──┬────────────┬────────────┐
        ▼    ▼          ▼          ▼            ▼            ▼            ▼
     ┌──────────┐ ┌──────────┐       ┌──────────┐ ┌──────────┐       ┌───────────┐
     │ noeud1   │ │ noeud2   │  ...  │ noeud6   │ │ noeud7   │  ...  │ noeud10   │
     │ morceau0 │ │ morceau1 │       │ morceau5 │ │ morceau6 │       │ morceau9  │
     │ (donnée) │ │ (donnée) │       │ (donnée) │ │ (parité) │       │ (parité)  │
     └────┬─────┘ └────┬─────┘       └────┬─────┘ └────┬─────┘       └────┬──────┘
     donnees_noeud1  donnees_noeud2  donnees_noeud6  donnees_noeud7  donnees_noeud10
       (/data)         (/data)          (/data)         (/data)         (/data)
```

- **Nœud** (`noeud/noeud.py`) : simple casier à morceaux, sans aucune
  connaissance de Reed-Solomon.
  `PUT /morceau/<nom>`, `GET /morceau/<nom>` (404 si absent),
  `GET /sante`, `GET /liste`.
- **Central** (`central/central.py`, port 8000) :
  - `POST /fichier/<nom>` : découpe en 6 (avec padding), encode en 10
    morceaux, envoie le morceau *i* à `noeud{i+1}`, mémorise la taille
    d'origine ;
  - `GET /fichier/<nom>` : interroge les 10 nœuds en parallèle (timeout
    1 s), ignore les nœuds morts, décode à partir de 6 morceaux, retire le
    padding. S'il manque des morceaux : HTTP 503 avec un message clair ;
  - `GET /etat` : nœuds vivants / morts ;
  - `POST /reparer` : pour chaque fichier, recrée les morceaux absents des
    nœuds *vivants* (`ReedSolomon.reconstruire_morceau`).

Le central journalise tout : `docker logs -f central` affiche par exemple
`[Central] noeud4 ne répond pas` ou
`[Central] 'fichier_test.bin' : morceau 2 reconstruit sur noeud3`.

## Lancer

Prérequis : Docker avec Docker Compose, et sur la machine hôte
`pip install requests matplotlib`.

```bash
docker compose up --build -d     # construit et démarre les 11 conteneurs
docker compose ps                # vérifier que tout est "running"
python scenarios.py              # exécute les 5 scénarios
docker compose down -v           # tout arrêter et supprimer les volumes
```

Essayer l'API à la main :

```bash
curl -X POST --data-binary @README.md localhost:8000/fichier/readme.md
curl localhost:8000/etat
docker stop noeud2 noeud7
curl localhost:8000/fichier/readme.md -o relu.md
docker start noeud2 noeud7
curl -X POST localhost:8000/reparer
```

> **Windows avec Docker dans WSL** : lancer les commandes depuis WSL
> (`cd /mnt/c/.../stockage_reed_solomon`), ou garder `python` sous Windows
> en indiquant la commande docker :
> `$env:COMMANDE_DOCKER = "wsl -d kali-linux docker"; python scenarios.py`.

## Interface web : piloter la simulation à la main

Une fois les conteneurs lancés, ouvrir **http://localhost:8000** dans le
navigateur du PC. La page (`central/interface.html`, servie par le central)
permet de :

1. **voir les 10 nœuds** (en ligne / en panne, rôle, nombre de morceaux) et
   les **mettre en panne** ou les **redémarrer** un par un (vrai
   `docker stop` / `docker start`), ou **vider leur disque** ;
2. **choisir un fichier** sur le PC et l'envoyer au central (5 Mo max) ;
3. voir la **liste des fichiers stockés** ;
4. **récupérer** un fichier et l'**afficher** (image, texte, PDF, audio,
   vidéo, sinon vidage hexadécimal), avec le nombre de morceaux reçus, les
   nœuds morts, les morceaux reconstruits par décodage et la vérification
   SHA-256 par rapport au fichier envoyé ;
5. suivre **en direct chaque requête HTTP envoyée aux nœuds** (`PUT` /
   `GET`, nœud, résultat `200` / `404 absent` / `ne répond pas`, octets,
   durée), regroupées par action ;
6. lancer la **réparation** des morceaux manquants.

Exemple à essayer : envoyer une image, mettre 4 nœuds en panne, la
récupérer (elle s'affiche grâce aux parités), en mettre un 5ᵉ en panne
(échec propre), redémarrer les nœuds, vider un disque, puis « Réparer ».

Pour piloter Docker, le central a accès au socket Docker de la machine
(`/var/run/docker.sock`, monté dans `docker-compose.yml`). C'est pratique
pour une simulation sur sa propre machine, mais cela donne au conteneur un
contrôle total sur Docker : à ne pas reproduire sur un vrai serveur. Les
actions sont de toute façon limitées aux conteneurs `noeud1`…`noeud10`.

Routes ajoutées pour l'interface : `GET /noeuds`, `POST /noeuds/<nom>/panne`,
`POST /noeuds/<nom>/demarrer`, `POST /noeuds/<nom>/vider`, `GET /fichiers`,
`GET /journal?apres=<n>`.

> **Docker dans WSL** : WSL s'éteint quand aucun terminal WSL n'est
> ouvert, et Docker s'arrête avec lui (la page ne répond plus). Garder un
> terminal WSL ouvert pendant la simulation ; grâce à
> `restart: unless-stopped`, les conteneurs repartent tout seuls dès que
> WSL redémarre.

## Les scénarios (`scenarios.py`)

| Test | Ce qui est fait | Attendu |
|------|-----------------|---------|
| 1 | écrire 60 001 octets aléatoires puis relire | SHA-256 identique |
| 2 | `docker stop` 1 nœud, puis 4 nœuds | lecture OK, SHA-256 identique |
| 3 | `docker stop` 5 nœuds | HTTP 503 « il en faut au moins 6 » |
| 4 | vider `/data` de noeud3 (`docker exec`), puis `/reparer` | morceau revenu, octet pour octet identique |
| 5 | 50 essais, 0 à 6 pannes au hasard | 100 % si ≤ 4 pannes, 0 % au-delà ; temps mesurés |

Dans le test 5, quand la panne est récupérable (≤ 4 nœuds), les nœuds
redémarrent avec un disque vide et on mesure le temps de `/reparer`.
Au-delà de 4, on considère une panne temporaire (les disques reviennent
intacts), sinon le fichier serait perdu pour les essais suivants. Tous les
nœuds sont redémarrés à la fin, même si un test échoue.

Graphiques produits : `resultats_taux_reussite.png` et `resultats_temps.png`.

![Taux de réussite (Docker)](resultats_taux_reussite.png)
![Temps de lecture et de réparation](resultats_temps.png)
