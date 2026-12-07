# Le Dashupeur — outils atomiques (philosophie Unix)

Version expérimentale du serveur MCP du [Dashupeur](https://github.com/cedricboucard/le_dashupeur) où chaque outil a **une seule responsabilité** et est conçu pour être **composé**.

## Pourquoi

Dans la version originale, `lister_news` concentre plusieurs filtres (statut, période, recherche, score, limite).  
Ici, on sépare :

| Outil | Fait uniquement |
|-------|-----------------|
| `lister_ids` | Produit une liste d’identifiants |
| `filtrer_par_statut` | Filtre une liste par statut |
| `filtrer_recents` | Filtre une liste par date |
| `filtrer_score` | Filtre une liste par score |
| `rechercher` | Filtre une liste par texte |
| `lire_news` / `lire_plusieurs` | Lit les détails |
| `classer_news` | Change le statut |
| `etat_hebdo` | Snapshot de l’état |
| … | … |

Le LLM joue le rôle du shell et compose les appels.

## Exemple de composition

```
ids = lister_ids()
ids = filtrer_par_statut(ids, "inbox")
ids = filtrer_recents(ids, 7)
ids = filtrer_score(ids, 10)
details = lire_plusieurs(ids[:30])
# … le modèle choisit …
classer_news(selection_major, "major")
classer_news(selection_vrac, "vrac")
```

## Installation

```bash
git clone https://github.com/cedricboucard/le-dashupeur-atomic.git
cd le-dashupeur-atomic
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
# Optionnel : pour le scan complet, copie config.py, radar.py, wishlist.py
# depuis le projet original, ou pointe vers la base existante :
export DASHUPEUR_DB=/chemin/vers/le_dashupeur/dashupeur.db
```

## Lancement

```bash
venv/bin/python mcp_server.py
```

Puis ajoute-le dans Claude Desktop / Claude Code / Gemini CLI de la même façon que le serveur original.

## Fichiers

- `mcp_server.py` — outils atomiques + prompts de composition
- `db.py` — couche SQLite (identique à l’original)
- `engine.py` / `xposts.py` — fonctions utilisées par certains outils
- `config.py` — configuration minimale (à compléter ou remplacer)

## Licence

MIT — même esprit que le projet original.
