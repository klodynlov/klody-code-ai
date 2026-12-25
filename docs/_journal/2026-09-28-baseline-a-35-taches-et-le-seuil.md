<!-- Déplacé mot pour mot de CLAUDE.md le 2026-12-24. « plus haut », « plus bas » et « ci-dessus »
     renvoient à l'ordre de l'ancien fichier : voir l'index de CLAUDE.md. -->

## État au 2026-09-28 — baseline à 35 tâches, et le seuil qui l'accompagne

Les 5 tâches `real_repo` tournaient chaque nuit hors baseline (« 5 tâche(s) hors
baseline, non jugée(s) »). Promues, avec un run FRAIS `--repeat 3` : **104/105**,
seul `easy/add_simple_test` instable (✅ ❌ ✅ — l'agent AFFICHE le code du test au
lieu d'appeler `write_file`, puis conclut). Promu tel quel : relancer jusqu'au
35/35 aurait été choisir la mesure qui arrange.

- **Cause du flake trouvée, et c'était l'orchestrateur** : `test_gen` n'était
  couvert par AUCUN des trois filets (anti-stall, auto-continue, text-to-action),
  qui ne tournaient que sur 4 types recopiés à la main en trois endroits — les
  types de #96 (2026-07-05) n'y avaient jamais été reportés. Sur le banc, 13
  tâches sur 35 tombaient dans ce trou. Fermé par le garde « code affiché sans
  écriture » (`test_gen`, `docs`, `migrate`, `edit`) ; tout TaskType doit être
  classé (`tests/test_types_qui_ecrivent.py`). ⚠️ Étendre le text-to-action
  n'aurait PAS suffi : il écrit tout bloc Python dans `script.py` — le test serait
  parti au mauvais endroit, et dans un vrai projet un fichier parasite.
- ⚠️ **Deux bancs lancés en parallèle (deux sessions) se contaminent** : chacun
  prend les 503 de l'autre, et les deux runs sont à jeter. `pgrep -fl bench.run`
  avant de lancer.

- ⚠️ **Promouvoir sans recalculer le seuil DESSERRAIT la porte** : 3 tâches
  cassées sur 35 = −8,57 %, VERT sous 0.09 ; il en fallait 4, contre 3 sur 30.
  Seuil passé à **0.075** (3 aux deux tailles). 0.08 marchait aussi mais tombe
  pile sur des écarts exacts (2/25, 14/175) où seul le `<` strict tranche.
  Sensibilité vérifiée sur le fichier promu lui-même : 3 tâches cassées rougissent,
  `add_simple_test` comprise ou non — le tiers de tâche figé ne rachète rien.
  Tableaux : `bench/gate.py`, verrouillés par `tests/test_gate_sensibilite.py`.
- ⚠️ **Un run lancé depuis un worktree n'est PAS un run de nightly.** `config`
  fait `load_dotenv()` sans chemin : depuis `.claude/worktrees/…` il remonte au
  `.env` du dépôt principal (15 serveurs MCP, ~300 outils dans le prompt). Le
  checkout du runner n'en a aucun au-dessus de lui. Promotion faite depuis un
  checkout HORS de `~/Projets/klody-code-ai`, venv du runner, variables du
  workflow — `config.MCP_SERVERS == {}` et `CONTEXT_WINDOW` 65536 vérifiés avant.
- ⚠️ **Un premier run a été JETÉ : 3 échecs sur 4 tâches, tous des 503** « RAM
  insuffisante pour coder ». `brain` (52 Go) + `coder` (40 Go) ne tiennent plus
  ensemble quand la machine sert autre chose : le gateway évince l'un pour
  l'autre (~3 s, poids en cache — supportable), mais refuse net si l'autre a une
  requête en vol. Un autre client martelait `brain` (137 requêtes en 20 min) :
  chaque appel `coder` du banc prenait un 503, compté comme un échec du modèle.
  Le journal qui le dit : `~/klody-core/logs/gateway.error.log` (« pression
  mémoire … déchargement de coder », « ensure(coder) refusé »). Critère de rejet
  appliqué au run retenu : **zéro** « Backend indisponible » dans son log.
- `bench.run` a laissé un fils `--child-task` ORPHELIN après un `pkill` du
  parent : il a rechargé `brain` tout seul. Tuer aussi les `--child-task`.
