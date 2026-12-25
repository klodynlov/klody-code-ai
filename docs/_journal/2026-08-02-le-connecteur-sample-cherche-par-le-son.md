<!-- Déplacé mot pour mot de CLAUDE.md le 2026-12-24. « plus haut », « plus bas » et « ci-dessus »
     renvoient à l'ordre de l'ancien fichier : voir l'index de CLAUDE.md. -->

## État au 2026-08-02 — le connecteur sample cherche par le SON

`klody_mcp/reaper_samples.py` ne cherchait que dans les NOMS de fichiers. Il
interroge désormais l'index CLAP de **SampleBrain** (dépôt séparé
`~/Projets/SampleBrain`, index par défaut `~/.samplebrain`) quand celui-ci
répond, et se rabat sur les tokens sinon. Le champ `via` de chaque résultat
nomme le moteur qui a répondu ; `semantic_status()` dit pourquoi l'autre s'est
tu. Mesuré sur la bibliothèque réelle (654 fichiers, 569 contenus) : premier
appel ~6,7 s (chargement des poids), appels suivants **~0,02 s**.

- ⚠️ **Indexer et exposer sont deux décisions distinctes.** `SAMPLEBRAIN_ROOTS`
  (côté agent d'indexation) dit ce qui entre dans l'index ; `KLODY_SAMPLES_DIR`
  dit ce que le connecteur a le droit d'en ressortir, et les résultats
  sémantiques sont filtrés sur ces racines-là. Le défaut est posé dans
  `scripts/start-reaper-mcp.sh` (`$HOME`-relatif, une valeur déjà exportée
  gagne) et non dans le plist : le script est le point de passage commun à tous
  les modes de démarrage. Verrouillé par `tests/test_start_reaper_mcp_env.py`.
  Les racines couvrent `~/Desktop/SAMPLES` **et** `~/local-suno/samples` ; ce
  second dossier contient les 537 segments de la VOIX de l'utilisateur
  enregistrés pour l'entraînement RVC, pas des samples musicaux — les exposer
  est un choix assumé, l'agent peut donc en placer un dans un projet si une
  requête l'y amène.
- **Dépendance strictement optionnelle et NON déclarée.** Elle tire `lancedb`
  (+ `torch`/`transformers`, déjà là pour les embeddings). L'imposer au dépôt
  ferait payer ce poids à tout le monde pour un connecteur REAPER. Activation :
  `pip install -e ~/Projets/SampleBrain` puis `samplebrain-index index`.
  `KLODY_SAMPLEBRAIN=0` coupe le moteur sans rien désinstaller.
- ⚠️ **L'import est isolé, jamais groupé** — le piège « `numpy` dans le `try` de
  `librosa` » plus bas, appliqué par avance.
- ⚠️ **`score` n'a pas la même échelle selon `via`** : entier de tokens en
  `filesystem`, cosinus [0,1] en `samplebrain`. Il classe à l'intérieur d'un
  résultat, il ne se compare pas entre deux `via`. Un même appel ne mélange
  jamais les deux moteurs, précisément pour que personne ne les additionne.
- La conversion distance → similarité (`1 - d/2`) a été **vérifiée sur l'index
  réel** (concordance à 1e-6 avec le cosinus recalculé), pas déduite de la doc.
