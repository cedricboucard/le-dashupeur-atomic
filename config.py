# Configuration minimale pour le serveur atomique.
# Pour un usage complet (scan RSS), copie le config.py du projet original
# ou pointe DASHUPEUR_DB vers la base existante.

from pathlib import Path

# Ces valeurs sont utilisées par engine.py si tu l'importes.
# Pour un démarrage rapide, laisse-les vides ou copie le vrai config.py.

RSS_FEEDS: dict[str, str] = {}
KEYWORDS_WEIGHTS: dict[str, int] = {}
SEPARATE_TOPICS: dict[str, list[str]] = {}
SHOW_NAME = "On épluche l'actu"
USER_AGENT = "LeDashupeurAtomic/1.0"

# Chemin de la base (par défaut à côté de ce fichier)
# Tu peux aussi exporter DASHUPEUR_DB=/chemin/vers/le_dashupeur/dashupeur.db
