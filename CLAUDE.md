# Klody Code AI — mémoire de projet

Agent de code 100 % local sur Apple Silicon (M5 Max 128 Go). Le pari du projet :
un modèle local devient fiable par l'**orchestration** (routeur adaptatif, boucle
ReAct qui va au bout, gardes anti-stall), pas par la taille du modèle. Toute
proposition qui sacrifie le « 100 % local » sacrifie la thèse du projet.

Docs de fond : [ROADMAP.md](ROADMAP.md) · [README-local-ai.md](README-local-ai.md) ·
[bench/README.md](bench/README.md) · [docs/OPS.md](docs/OPS.md)

## Conventions

- **Tout est en français** : code, commentaires, docstrings, tests, messages de
  commit, PR. Les commentaires expliquent *pourquoi*, en citant l'incident quand
  il y en a eu un (« vécu le 2026-07-03 : … »). C'est la mémoire du projet.
- **Commits** : `type(scope): sujet`, corps qui explique la cause racine. Squash
  merge, le numéro de PR est ajouté au titre.
- **CI à gates** : ruff, mypy (cœur typé), bandit HIGH, gitleaks, pip-audit
  `--strict`, **couverture ≥ 80 %**, snapshots de contrat MCP/OpenAPI.
  `tests/` n'est PAS linté par la CI.
- Branch protection sur `main`, commits signés.

## Le piège n°1 : deux modes d'inférence, deux conventions

| | Mode gateway (nominal) | Mode autonome |
|---|---|---|
| Point d'entrée | Klody Core `:8090` (hors dépôt) | `start-local-ai.sh` → `:8080`/`:8081` |
| `MLX_MODEL` | un **ALIAS** (`brain`, `coder`) | un **id HuggingFace** |

Les deux sont incompatibles et échouent de façon asymétrique :
`start-local-ai.sh` passe `MLX_MODEL` à `mlx_lm.server --model`, donc `brain` le
fait échouer ; le gateway, lui, rejette un id HF figé dès la première bascule de
modèle (404 « modèle inconnu » — incident du 2026-07-03, toutes les tâches `code`
tombées). Détail complet dans `README-local-ai.md`.

## Réglages non négociables

- `MLX_CHAT_TEMPLATE_ARGS='{"enable_thinking": false}'` — sans ça Qwen3.6
  raisonne sans jamais répondre.
- `MLX_DRAFT_MODEL` doit rester **vide** sur le cerveau. Le MoE produit un prompt
  cache `ArraysCache` non-trimmable ; `mlx_lm` lève sur *chaque* requête. Tenté le
  2026-06-28, échec total. Le décodage spéculatif n'avait de toute façon montré
  aucun gain sur MoE (ROADMAP étape 9).

## Le banc de mesure

Le principe directeur n°2 dit « aucune amélioration ne passe sans gain chiffré au
bench ». Il est de nouveau applicable depuis les étapes 12-13.

```bash
python -m bench.run --category easy --repeat 3 --label qwen   # dégrossir
python -m bench.run --repeat 3 --label qwen                   # les 20 tâches
python -m bench.gate                                          # non-régression vs baseline
python -m bench.compare -a bench/results/*qwen*.json -b bench/results/*oss*.json
```

`--repeat N` fait **N passes complètes**, pas N exécutions d'affilée par tâche —
répéter dos à dos sert depuis un cache de prompt chaud et fausse la latence.
Chaque run enregistre sa **provenance** (modèle réellement servi, résolu derrière
l'alias par une complétion d'un token).

Six paliers, 35 tâches : `easy`, `medium`, `hard` (les 20 de la baseline
historique), `expert` (le réflexe est faux), `discovery` (la contrainte n'est pas
dans l'énoncé), `real_repo` (dans un clone du dépôt, #239). Le gate n'intersecte
que les `task_id` communs et annonce « N tâche(s) hors baseline, non jugée(s) » —
des tâches absentes de la baseline ne sont pas jugées tant qu'une baseline ne les
inclut pas. Baseline à 35 tâches × 3 passes depuis le 2026-09-28 (section dédiée
plus bas), seuil 0.075.

⚠️ **Jusqu'au 2026-09-27, le gate ne jugeait que la DERNIÈRE passe d'un run
`--repeat N`** (`{task_id: résultat}` écrase), et comptait les N−1 autres comme
« hors baseline ». Vécu : `--category discovery --repeat 3` = 14/15,
`config_precedence` ❌ en passe 1 ⇒ « courant=100.0 % … 10 hors baseline ✓ ». Le
même écrasement lisait `reference_2026-07-30_garde_arret_apres.json` (24/25) à
100 %. Il juge désormais toutes les passes, des deux côtés (moyenne des taux par
tâche, en arithmétique exacte), et nomme en `::notice::` toute tâche en baisse
sous le seuil. Sensibilité à N passes : tableau dans `bench/gate.py`, verrouillé
par `tests/test_gate_sensibilite.py::TABLEAU_PASSES`. À une passe (le nightly),
verdict inchangé — vérifié exhaustivement sur 5 à 30 tâches.

### ⚠️ `bench.run` MESURE, `bench.gate` JUGE — deux codes de sortie, un seul verdict

`bench.run` rend **2 dès qu'une tâche échoue** (`bench/run.py:414`, verrouillé par
`tests/test_bench_expert_tasks.py`). C'est le bon contrat en local. Ce n'est **pas**
un verdict de CI : le juge est la porte, seule à connaître la baseline.

Ces deux critères se sont contredits le jour où la baseline est passée à 30 tâches
**en y gelant `discovery/hidden_invariant` comme échec attendu** : depuis,
`bench.run` ne peut plus rendre 0, donc le nightly ne pouvait plus être vert, même
sur un run parfait — et le rouge faisait SAUTER l'étape de non-régression, c'est-à-
dire exactement l'inverse du but. Constaté le 2026-07-30 sur le run 30532826914 :
**29/30**, porte rejouée à la main sur le JSON produit ⇒ `Δ +0,0 %`, aucune
régression, job rouge quand même.

L'étape accepte donc 0 et 2, et **rien d'autre** : 1 = exception du harnais.
⚠️ Un `|| true` confondrait les deux et rendrait le banc silencieusement inopérant
— c'est la panne la plus coûteuse de ce dépôt (~13 % pendant des mois, le banc se
mesurant lui-même sans que rien ne rougisse). Verrouillé par
`tests/test_workflow_preflight.py::TestCodeDeSortieDuBanc`.

### ⚠️ Les latences ne sont PAS comparables d'un run à l'autre

Mesuré le 2026-07-30 : **la même tâche `discovery/hidden_invariant` a rendu
34 s dans un run et 119 s dans un autre**, sans qu'aucune variable de la tâche
ni du modèle ne change. Un run complet montrait 2-3× la latence de référence
sur les cinq paliers à la fois, y compris sur des tâches où rien n'avait bougé.

Conséquence : **tout jugement de vitesse doit être INTRA-RUN.** Comparer la
latence d'une tâche mesurée aujourd'hui à celle d'un run d'hier ne dit rien.

Ça a produit une conclusion fausse qu'il a fallu retirer d'une PR : la latence
de `first_write_method` (70-82 s) contre celle de `hidden_invariant` (34-38 s)
avait été lue comme « l'agent travaille deux fois plus quand il explore ». Les
deux tâches mesurées **dans un même run** coûtent 119,5 s et 119,8 s — soit
rigoureusement la même chose. L'écart était de la dérive d'environnement, pas
du comportement.

Ce qui reste comparable entre runs : les **verdicts** (succès/échec), les
**itérations**, les **appels d'outils**, et les **traces d'exploration**. Ce
sont eux qui portent les conclusions de `bench/results/reference_*.json` ; la
latence n'en porte aucune.

⚠️ `bench.compare` affiche des deltas de latence entre deux runs. Ils sont
donc à traiter comme du bruit sauf écart énorme et répété — la colonne utile
est le taux de succès, pas la vitesse.

## Règles tirées du journal

Chacune a coûté un incident. Le récit et les mesures sont dans le fichier cité
(`docs/_journal/`, index plus bas) : l'ouvrir avant de toucher à la zone.

**Banc et mesures**
- Un seul `bench.run` à la fois : `pgrep -fl bench.run` avant de lancer. Deux bancs
  en parallèle prennent les 503 l'un de l'autre, les deux runs sont à jeter. (09-28)
- Un run lancé depuis un worktree n'est PAS un run de nightly : `load_dotenv()`
  remonte au `.env` principal (~300 outils MCP dans le prompt). Promouvoir une
  baseline depuis un checkout HORS du dépôt, `config.MCP_SERVERS == {}`. (09-28)
- Promouvoir une baseline impose de recalculer le seuil, sinon la porte se desserre.
  Ne pas relancer jusqu'au vert : c'est choisir la mesure qui arrange. (09-28)
- Quand un taux et un mécanisme se contredisent, chercher le mécanisme dans les
  traces : n=5 moyenne deux causes, il ne les sépare pas. (07-30)
- Un chiffre affiché ici est périmé dès qu'on le recopie : le recompter. (07-30)
- Tout script de mesure contre le gateway pose `X-Klody-Source: system`, sinon il
  pollue le miner d'habitudes. (09-27)
- Le banc ne voit pas les gains inter-messages : `scripts/mesure_cache_deux_messages.py`. (09-28)

**Pistes réfutées, ne pas rejouer**
- « Mieux le lui dire » (consigne de prompt, fichier nommé, retrieval) : épuisé sur
  trois canaux. La règle va dans la docstring de l'outil, le respect dans une garde. (07-30)
- Seuil de `df` pour l'identité d'un skill, et « pas à pas » comme terme. (09-27 discovery)
- Reranker cross-encoder sur la mémoire : la précision du retrieval n'est pas le goulot. (08-16)

**Prompt et cache de préfixe**
- Le système doit rester un préfixe EXACT toute la session. Tout ce qui change d'un
  tour à l'autre (retrieval, how-to, plan, journal) va dans `_contexte_tour`, jamais
  dans le système. Les skills permanents, eux, y restent. (09-28)
- L'ancre du contexte est posée par `run()`, pas sur le dernier message `user` : les
  relances de l'orchestrateur sont aussi en rôle `user`. (09-28)

**Modèles et gateway**
- Jamais de surcharge de `brain` (`pinned`, partagé avec Library Brain) : un nouveau
  modèle = une entrée DÉDIÉE du registre, `pinned=False`. (08-10)
- Ne jamais muter `self.model` pour un repli : passer l'alias en paramètre du rejeu.
  `MODEL_FALLBACK` est un nom Ollama, réservé au mode ollama. (09-20, 11-15)
- Sonder la disponibilité, jamais par une complétion : elle peut charger 44 Go. (08-01)
- Un nom de dépôt HuggingFace ment : le juge est `config.json`. (08-10)
- Le chemin de l'API est `api/streaming.py`, pas `LLMClient.stream_chat` : un correctif
  posé dans `agent/llm.py` seul ne touche que la CLI. (09-20)

**Services, ports, déploiement**
- Après `pip install`, redémarrer les services. Dater les `*.dist-info`, JAMAIS le
  dossier `site-packages`. (08-05)
- Deux services ne partagent jamais un port : `tests/test_ports_mcp_uniques.py`. (09-30)
- Pas de `--` dans un commentaire de plist : `plistlib` le refuse. (09-27 nightly)
- Mesurer l'heure réelle d'un cron avant de caler un réveil dessus. (09-27 nightly)
- Un appel réseau dans le moteur proactif porte toujours un délai : un seul appel
  Gmail sans délai l'a figé ~20 h. (11-26 briefs)
- Pas de lecture ni d'écriture réelle Agenda/Rappels/Messages pendant le
  développement : TCC attribuerait la demande à Claude.app. Seule la coque signée
  `KlodyMessages.app` a ces accès ; toute modification exige de la reconstruire
  (`scripts/install-klody-messages.sh install`, checkout principal). (11-21, 11-26)

**Sécurité**
- Canal distant = liste BLANCHE de lecture, jamais « tout sauf `requires_approval` » ;
  `web` exclu (mail piégé lu, puis fetch = exfiltration). (11-19, 11-21)
- Tout outil natif ajouté est classé explicitement libre ou à approuver. (11-19)
- Une action proposée par iMessage n'est exécutée que sur « oui », d'après un
  récapitulatif construit par le CODE, jamais par le modèle. (11-26 confirmation)
- Seule `/api/montre` est exposée au tailnet : jamais tout `:8000`, jamais `funnel`. (11-26 montre)
- Un texte relu de la mémoire ou du journal passe par `_shield` / `recall_for_llm`. (08-16, 11-27)

**Chanson, voix, échantillons**
- Ne pas assembler des segments à la main : le daemon local-suno fait le long-format.
  Numéroter les sections répétées (`[chorus 1]`, `[chorus 2]`). (08-07)
- `KLODY_SAMPLES_DIR` décide de ce qui est exposé, `SAMPLEBRAIN_ROOTS` de ce qui est
  indexé. Ne pas comparer deux `score` de `via` différents. (08-02)

**Données et erreurs**
- Tests et banc n'écrivent jamais dans `~/.klody/data`. `scripts/etat_pollue.py`
  met en quarantaine, il ne supprime pas. (09-27 état)
- Toute panne est NOMMÉE : « pas pu juger » n'est ni un vide ni un ✅. (partout)
- Avant d'attribuer un rouge à `main` : `git log HEAD..origin/main`. (07-30)

## Pièges qui coûtent du temps

- ⚠️ **Un `load_dotenv()` placé APRÈS un import arrive trop tard pour tout
  module qui lit ses réglages à l'import.** Trouvé le 2026-09-27 :
  `vocalbrain_server` et `klody_music_server` importaient `song_structure`
  (`KLODY_SONG_*`, `ACESTEP_*`, `ACE_STEP_VERSION`) avant leur `load_dotenv()`,
  et six serveurs faisaient de même avec `_pathguard` (`KLODY_MCP_AUDIO_ROOTS`).
  Toute valeur du `.env` était ignorée en silence — une racine audio RESTREINTE
  dans le `.env` laissait le garde sur ses défauts, plus larges. Seul l'export
  (plist, `start-*-mcp.sh`) comptait. Latent (aucune de ces variables n'était
  dans le `.env`), invisible en test : `conftest` importe `config`, qui charge le
  `.env` avant tout. Le `.env` est désormais chargé par `klody_mcp/__init__.py`,
  qui précède tout module du paquet ; `tests/test_klody_mcp_dotenv.py` importe une
  COPIE du paquet dans un processus neuf, `.env` posé à côté, et rougit si
  l'ordre se réinverse (vérifié : 8 rouges sans le chargement, 1 avec
  `override=True`).
- ⚠️ **`launchctl bootout` rend la main AVANT que launchd ait retiré le job.**
  Un `bootstrap` posé dans la fenêtre rend « Bootstrap failed: 5: Input/output
  error ». Vécu le 2026-09-30 : `install-launchagents.sh`, en `set -eu`, s'est
  arrêté net APRÈS le bootout d'`ableton-mcp` — :8094 muet, 3 agents non
  traités, aucun nom dans la sortie. Il attend désormais l'échec de
  `launchctl print` (≤ 30 s), réessaie le bootstrap, et un refus final NOMME
  l'agent, le dit arrêté avec sa commande de relance, continue, sort en 1
  (`tests/test_install_launchagents_rechargement.py`, bouchon à état sur
  fichiers, joué sous `/bin/sh` et `dash`). À la main : même attente entre les
  deux commandes.
- ⚠️ **Un `pip install` ne prend effet qu'au redémarrage des services — et
  l'oubli ne se voit que des heures plus tard.** Incident du 2026-08-05
  ci-dessus. Réflexe : après toute mise à jour de `requirements.lock`,
  `python scripts/diagnostic_peremption.py`.

- ⚠️ **Un lanceur de service sans son agent launchd = un service qui ne démarre
  JAMAIS, sans la moindre erreur.** `launchagents/README.md` nomme ce mode de
  panne comme celui que le dossier ferme — et `reaper` y est quand même passé
  au travers pendant des mois : `.env` le déclarait consommé sur `:8089`,
  `scripts/start-reaper-mcp.sh` existait, aucun agent ne le lançait, et
  `config.py` ignore silencieusement un serveur MCP injoignable au boot. Klody
  perdait donc **50 outils REAPER** à chaque démarrage sans que rien ne le
  signale. Corrigé le 2026-08-02 (`launchagents/com.klody.reaper-mcp.plist`),
  et la règle est désormais **testée** :
  `tests/test_launchagents_couvrent_les_mcp.py` exige un agent versionné pour
  chaque `scripts/start-*-mcp.sh`. `gadget` (`:8093`) était la même panne, à un
  jour d'écart : corrigé le 2026-08-03
  (`launchagents/com.klody.gadget-mcp.plist`), **`SANS_AGENT` est désormais
  vide** et un test verrouille le fait que cette liste ne se remplit pas en
  douce. ⚠️ Le test compare des noms de fichiers, pas des services vivants : il
  aurait dit vert sur un plist présent et jamais installé. Le contrôle qui voit
  la machine est `scripts/install-launchagents.sh --check`.
- ⚠️ **CLAP est ANGLOPHONE — et ce dépôt est en français.** Une requête
  française répond, mais moins bien, et pas seulement au score. Mesuré :

  | requête | score | meilleur résultat |
  |---|---|---|
  | « grosse caisse qui claque » | 0,458 | un FX |
  | « punchy kick drum » | **0,509** | `kickdrum2.wav` |
  | « nappe sombre cinématique » | 0,393 | `05_Chant_80bpm.wav` |
  | « dark cinematic pad » | **0,447** | `Deep Synth.wav` |

  L'anglais gagne sur les trois paires testées. Le connecteur ne traduit rien :
  traduire silencieusement la requête d'un utilisateur serait une
  transformation invisible de son intention. C'est à l'appelant de le savoir,
  d'où le rappel dans la docstring de l'outil MCP.

- ⚠️ **Un TTS cassé PARLE — l'oreille du script ne suffit pas, il faut
  transcrire.** Le 2026-08-02, j'ai jugé une prise Fish « de la vraie parole »
  sur son enveloppe (RMS variable, 44 % de silences, durée plausible) et je l'ai
  jouée comme preuve que le clonage marchait. Whisper a rendu « La voix crueuse
  est le clou de la peau de l'orpective. » Aucune statistique de signal ne
  sépare la parole du charabia **phonétiquement voisin** : seul un ASR est un
  verdict. `mlx_whisper` est en cache, la vérification coûte quelques secondes.
- **Une conversion qui laisse l'original à côté du converti se fait jouer à
  l'envers.** RVC écrivait `seg_take01_abc_rvc_klody_e250.wav` à côté de
  `seg_take01_abc.wav` ; `speak` retrouve sa prise par
  `glob(f"*/{seg}_take*.wav")` puis `sorted()[0]` — et `.` (46) trie avant `_`
  (95), donc il aurait joué la voix NON convertie en croyant tenir la voix
  clonée. La conversion écrase désormais sur place : une seule prise sur le
  disque, donc un seul timbre possible.
- **zsh n'active pas les commentaires en interactif.** Coller un bloc avec des
  lignes `#` les exécute. `setopt interactive_comments` dans `~/.zshrc`.
  ⚠️ Vécu de nouveau le 2026-08-01, dans un bloc que j'avais moi-même écrit en
  connaissant le piège : `vocalbrain --help  # y a-t-il une sous-commande ?` →
  `zsh: no matches found: ?`, la commande n'a jamais tourné. **Ne jamais mettre
  de commentaire dans un bloc destiné au copier-coller.**
- **La voix Klody sort avec PLUSIEURS TIMBRES si le clonage est absent.**
  Le modèle est un Qwen3-TTS 0.6B **Base**, sans conditionnement de locuteur.
  `tools/voice._segment_sentences` découpe une phrase par ligne — découpage
  OBLIGATOIRE, sans lui le Base n'émet jamais l'EOS (103 caractères → WAV de
  163,8 s) — et Qwen3-TTS scinde en interne sur ces `\n`. Chaque morceau prend
  alors son propre timbre : un accueil de cinq phrases sort avec cinq voix.
  - Le juge est la ligne **`clonage :`** du `vocalbrain generate --dry-run`,
    pas la configuration locale. `python scripts/diagnostic_voix.py` la lit.
    ⚠️ Elle rend la SOURCE du timbre (`klody_e250 (preset « klody »)`) ou le mot
    `non` — **jamais « oui »**. Un analyseur qui chercherait « oui » serait vert
    contre un faux complaisant et rouge à jamais sur la machine.
  - **Réglé le 2026-08-02** : `VOICE_PRESET=klody` fige le timbre (section « Klody
    a UN timbre » plus haut). Le mécanisme n'est plus `--voice` mais `--preset`.
  - ⚠️ **`--voice <valeur-inconnue>` était accepté SANS ERREUR puis ignoré** — il
    ne figeait donc rien, et une `VOICE_PRESET` mal orthographiée ne produisait ni
    message ni changement. `--preset` refuse net. Le mode muet est mort, mais le
    refus sort **sans ligne `clonage :`** : sans lecture explicite, cette absence
    se lirait « CLI d'une autre version », donc comme un non-problème — la panne
    muette rentrerait par la fenêtre. Verrouillé par
    `tests/test_diagnostic_voix.py::test_preset_inconnu_est_DENONCE`.
- **`.gitignore` disait « préfixer `reference_` », mais ne dé-ignorait que
  `.json`.** Un `reference_*.md` était donc silencieusement écarté par
  `git add` — `reference_2026-07-30_appels_outils_jumeaux.md` n'est dans le
  dépôt que parce qu'il a été **forcé**. Corrigé le 2026-08-01 : la règle vaut
  pour les deux formats. Une convention écrite qu'un outil n'applique pas est
  une convention qui ne tient que par accident.
- **Un test qui scanne le SOURCE confond la prose et la sortie.** Un filet
  anti-récidive cherchant « Ollama » dans `main.py` a servi (il a trouvé une
  occurrence oubliée dans `HELP_TEXT`), puis s'est mis à rougir sur les
  *commentaires qui expliquaient le correctif* — donc à pousser vers la
  suppression des explications pour le faire taire. Remplacé par la propriété
  comportementale : « l'écran ne nomme pas un service inutilisé », vérifiée sur
  le rendu et sur les URL appelées.
- **Un chronomètre de latence doit dire QUEL appel est froid, pas quelle
  passe.** L'instrument étiquetait « (à froid) » toute la 1ʳᵉ passe ; seul le
  premier APPEL l'est. Ça faisait lire un coût de bras (4,06 s pour
  `avec_outils`) là où il y avait un réveil de gateway attribué au bras qui
  passait en tête.
- **Vérifier le venv actif** avant `python -m bench.run` : le module se résout sur
  le cwd, et une autre venv du Mac (`local-suno`) traîne dans le PATH.
- **Un `importlib.reload` recrée les classes du module** : tout `pytest.raises`
  qui a importé l'exception par son nom cesse de la reconnaître. Poser les
  attributs sur le module vaut mieux que le recharger.
- **Une dépendance optionnelle dans un `try` groupé emporte ses voisines** :
  `numpy` est importé dans le même `try` que `librosa`, donc absent lui aussi si
  `librosa` manque.
- **Une couverture basse décrit d'abord l'environnement de test**, pas la qualité
  du code. Trois modules à 18-28 % l'étaient parce qu'un paquet manquait en CI.
  Recette dans `tests/fake_klody_memory.py` et `tests/fake_audio_libs.py` :
  doubler *uniquement* le paquet absent, garder réels SQLite/numpy/les fichiers.
- **Les flags de garde sont remis à zéro en fin de run** (`_catalog_missed`,
  `_content_searched`, anti-stall) : les tester après `orch.run()` ne prouve rien,
  il faut chercher la trace laissée en mémoire.
- **Une porte de perf se DIMENSIONNE par la mesure, jamais par l'estimation.**
  Une tâche `expert` bornait un dédoublonnage quadratique à N=4000 en supposant
  ~5 s : mesuré, **0,087 s** — `in` sur une liste compare les dicts côté C. La
  porte ne se serait jamais fermée, et la tâche aurait rendu un ✅ crédible et
  faux. Corollaire : une tâche de banc a besoin de DEUX tests — la fixture doit
  échouer, et une solution de référence doit passer. C'est la seconde moitié qui
  a trouvé ce défaut et deux autres (`spec_beyond_tests` rejetait sa propre
  solution correcte ; `copy.copy` passait une tâche qui exige `deepcopy`).
- **Ollama n'est PAS requis.** `SEMANTIC_MEMORY_PROVIDER` vaut `st` par défaut —
  sentence-transformers en processus, même modèle bge-m3, `cos(ollama, st) =
  1.0000` mesuré. Vérifié le 2026-07-30 : Ollama n'est même pas installé sur la
  machine, et `embeddings.is_available()` rend `True` (1024 dimensions, norme
  1.0). L'en-tête de `bench-nightly.yml` le liste encore comme prérequis de
  setup ; c'est faux depuis le passage à `st`.
- **Un AVERTISSEMENT qui décrit un problème inexistant coûte autant qu'une
  erreur fausse.** Le nightly criait « Ollama injoignable — embeddings dégradés »
  alors que rien n'était dégradé. Le 2026-07-30, ce faux avertissement en tête du
  log a orienté tout le diagnostic d'un 1/5 vers Ollama ; la cause était
  `MLX_CODE_BASE_URL`. ⚠️ Et j'ai ÉDITÉ cette ligne une heure avant de la
  corriger, pour la rendre plus précise, sans vérifier que sa prémisse était
  vraie. Deux fois le même angle mort dans la même journée : **croire un message
  au lieu de vérifier ce qu'il affirme.**
- **Un message d'erreur qui nomme la mauvaise dépendance coûte une enquête
  entière.** `agent/llm.py` affichait « ✗ Impossible de joindre Ollama » sur
  TOUTE `APIConnectionError` — hérité du mode ollama, alors qu'en `BACKEND=mlx`
  l'appel va au gateway sur `:8090` et qu'Ollama ne sert que les embeddings
  bge-m3 (best-effort, `tools/embeddings.py`). Le 2026-07-30 le nightly rend
  1/5 avec ce message en tête ; Ollama était effectivement éteint, ce qui rendait
  la fausse piste **crédible**. La vraie cause était la saturation mémoire du
  gateway. Le message nomme désormais le backend réellement visé.
- **Le banc en CI concurrence le gateway pour la mémoire unifiée.** Constaté le
  2026-07-30 : `budget=80 resident=74 libre=6`, une requête encore en vol, et
  des `APIConnectionError` en cascade — une tâche cassée APRÈS 21 s (connexion
  perdue en cours d'appel), trois autres en moins de 3,5 s (refus immédiat).
  Le runner travaille dans son propre checkout avec son propre venv, donc un
  second jeu de processus torch face à brain (44 Go) + coder (30 Go).
  ⚠️ **Ne pas transformer ça en garde-fou bloquant** : vingt minutes plus tard
  le même gateway affichait `libre=36` — il évince ses workers À LA DEMANDE, donc
  une jauge lue à l'instant t ne prédit rien. C'est le raisonnement déjà écrit
  dans `preflight.py` côté local-suno. Le workflow en garde une **trace** dans
  ses logs, jamais un refus ; le vrai remède serait de sérialiser, pas de mesurer.
  - ⚠️ **`libre` du gateway est un budget VIRTUEL, pas de la RAM libre.**
    `libre=6` veut dire `80 − 74 résidents`, donc **les deux modèles chargés** —
    l'état NOMINAL du banc, pas un état critique. Comparer ce chiffre à un
    `available` système (74,5 Go le 2026-07-30) compare deux axes différents ;
    je l'ai fait, et ça inverse la lecture du run.
- ⚠️ **Le préflight du nightly FABRIQUAIT la condition qui le faisait échouer.**
  Le 2026-07-30, run 30531761423 rouge sur « L'alias 'coder' ne résout pas —
  vérifier le resolver du gateway ». Le resolver allait parfaitement bien. La
  réponse réelle était un **503 « RAM insuffisante pour coder (~30 Go) : libre
  36/80 Go virtuel, RAM réelle 41 Go (plancher 12) »** — raté d'**1 Go**.
  - **Deux pannes derrière un seul `curl -sf`.** Un 404 « modèle inconnu » dit
    que l'alias ne résout pas — c'est la seule raison d'être du contrôle
    (incident 2026-07-03). Un 503 RAM prouve **l'inverse** : le gateway a nommé
    l'alias et connaît son empreinte. `-f` rend le même code d'erreur pour les
    deux, et `-s … > /dev/null` jette le message qui les sépare.
  - **Pourquoi le préflight se sabote** : il ping `brain` (44 Go) puis `coder`
    neuf secondes plus tard. Or `vm_stat` SOUS-ESTIME la RAM disponible juste
    après un gros chargement — les pages fraîchement touchées comptent `active`
    et n'ont pas encore vieilli vers `inactive`, la file que somme le garde-fou
    anti-OOM (`klody-core/gateway/sysmem.py`, `free + inactive + speculative`).
    Mesuré : **41 GiB à t+9 s** (refus), **62 GiB à t+2 min**, `coder` chargé en
    8,3 s. Rien ne s'était libéré entre-temps.
  - **La co-résidence est une VRAIE contrainte, pas un artefact** : `brain` est
    `pinned=True` (`gateway/config.py:132`, modèle partagé Library Brain +
    KlodyAI), et `pinned` bloque l'éviction AUTOMATIQUE — le chemin exact d'une
    requête `coder`. Le banc a donc besoin des deux résidents (44 + 30 sur 80).
    D'où un **réessai** (6 × 60 s), pas un contournement.
  - Le contrôle est verrouillé par `tests/test_workflow_preflight.py` : il
    EXÉCUTE le bloc `run:` extrait du YAML avec un `curl` bouchonné, sous
    `/bin/bash` 3.2 (la version du runner). 404 échoue toujours **sans réessai**.
  - ⚠️ Piège rencontré en écrivant ce bouchon : `reponse=$(curl …)` tourne dans
    un **sous-shell**, donc un compteur d'appels en variable est remis à zéro et
    le bouchon rend toujours la première réponse — tous les scénarios d'échec
    passaient au vert. Compteur sur fichier.
- **Une consigne ajoutée au prompt peut changer le DISCOURS sans changer la
  CONDUITE.** Mesuré : `base.md` enrichi de « ouvre la documentation avant
  d'écrire » → l'agent répond « je vais d'abord explorer le projet » aux trois
  passes, puis lit les deux mêmes fichiers et écrit. 0/3, tracé identique,
  reverté.
- ⚠️ **La piste « `feature.md` contredit `base.md` » est RÉFUTÉE — ne pas y
  repartir.** `compose_system_prompt` place bien le prompt de type APRÈS
  `base.md`, et `feature.md` ouvre bien sur « Agis d'abord. Lance directement un
  tool_call. » Mais `hidden_invariant` (❌ 0/9) et son témoin
  `first_write_method` (✅ 4/4) routent **tous deux** en `easy · feature ·
  max_iter=6` : même prompt assemblé, même budget d'itérations. La contradiction
  s'applique aux deux et ne peut donc pas les départager. Vérifié le 2026-07-30
  en une commande — la donnée dormait dans les logs de #177 depuis le début.
  Corollaire utile : le résultat du témoin en sort RENFORCÉ, puisqu'une variable
  candidate de plus est éliminée entre les jumeaux.
  ⚠️ Revu le 2026-09-27 : « même prompt » tient, mais c'était le prompt du mode
  QCM, sur brain — les deux jumeaux basculaient en skill interactif par le
  « pas » de leur énoncé (section « le palier `discovery` tournait en mode QCM »).

## Le mode de défaillance dominant du dépôt

Quatre compteurs faux et trois garde-fous incapables d'échouer, découverts en une
session. Aucun par négligence : tous étaient justes le jour de leur écriture, et
personne ne les recomptait.

> Un garde-fou qui ne peut pas rougir est indiscernable d'un garde-fou vert.

Deux réflexes qui en découlent : tout chiffre affiché doit avoir une commande qui
le recalcule, et tout gate doit distinguer « je n'ai pas pu juger » de « j'ai
jugé, c'est bon ».

## Journal (`docs/_journal/`)

Texte d'origine complet, à ouvrir à la demande. **Ne plus ajouter de récit daté ici** :
un nouveau constat = un fichier dans `docs/_journal/`, une ligne d'index ci-dessous,
et une règle plus haut seulement s'il interdit ou impose quelque chose.

- `2026-07-30-banc-paliers-garde-decisions-jamais-ouvertes.md` — banc, paliers, garde « décisions jamais ouvertes »
- `2026-08-01-accueil-de-session-et-le-cout-reel.md` — accueil de session, et le coût réel du prefill
- `2026-08-02-le-connecteur-sample-cherche-par-le-son.md` — le connecteur sample cherche par le SON
- `2026-08-02-klody-a-un-timbre-et-il-est.md` — Klody a UN timbre, et il est figé
- `2026-08-05-un-service-long-peut-servir-des-dependances.md` — un service long peut servir des dépendances mortes
- `2026-08-07-la-chanson-etait-tronquee-par-ce-que.md` — la chanson était tronquée par ce que Klody ENVOYAIT
- `2026-08-10-la-veille-qwen3-8-et-une-sonde.md` — la veille Qwen3.8, et une sonde de plus qui ment
- `2026-08-16-la-memoire-de-klody-parle-enfin-mcp.md` — la mémoire de Klody parle enfin MCP
- `2026-09-03-le-nightly-tournait-4-nuits-sur-5.md` — le nightly tournait 4 nuits sur 5 dans le vide
- `2026-09-20-un-503-brut-dans-le-chat-et.md` — un 503 brut dans le chat, et ce qu'il cachait
- `2026-09-27-le-nightly-muet-9-jours-et-la.md` — le nightly muet 9 jours, et la veille qui ne POUVAIT pas le dire
- `2026-09-27-klody-data-etait-aux-trois-quarts-des.md` — `~/.klody/data` était aux trois quarts des tests et du banc
- `2026-09-27-l-extraction-de-faits-etait-morte-depuis.md` — l'extraction de faits était morte depuis 2,5 mois
- `2026-09-27-le-palier-discovery-tournait-en-mode-qcm.md` — le palier `discovery` tournait en mode QCM, sur brain
- `2026-09-27-la-memoire-longue-terme-du-systeme-est.md` — la mémoire longue terme du système est figée pour la session
- `2026-09-28-baseline-a-35-taches-et-le-seuil.md` — baseline à 35 tâches, et le seuil qui l'accompagne
- `2026-09-28-le-contexte-d-une-requete-suit-le.md` — le contexte d'une requête suit le tour, plus le système
- `2026-09-30-memory-mcp-et-blender-se-disputaient-8095.md` — memory-mcp et Blender se disputaient :8095
- `2026-11-15-le-503-memoire-de-brain-est-servi.md` — le 503 mémoire de `brain` est servi par `coder`
- `2026-11-19-deux-trous-d-approbation-trouves-par-le.md` — deux trous d'approbation, trouvés par le spike iMessage
- `2026-11-21-le-canal-imessage-devient-un-module-canaux.md` — le canal iMessage devient un module (`canaux/imessage.py`)
- `2026-11-22-klody-ecrit-le-premier-canaux-proactif-py.md` — Klody écrit le premier (`canaux/proactif.py`)
- `2026-11-22-briefing-du-matin-canaux-briefing-py.md` — briefing du matin (`canaux/briefing.py`)
- `2026-11-22-rappels-juste-avant-canaux-rendez-vous-py.md` — rappels juste avant (`canaux/rendez_vous.py`)
- `2026-11-26-trois-briefs-par-jour-et-gmail-ne.md` — trois briefs par jour, et Gmail ne fige plus le moteur
- `2026-11-26-klody-lit-l-agenda-et-la-meteo.md` — Klody lit l'agenda et la météo partout (`tools/agenda.py`)
- `2026-11-26-route-montre-api-montre-py.md` — route /montre (`api/montre.py`)
- `2026-11-26-actions-confirmees-par-oui-canaux-confirmation-py.md` — actions confirmées par « oui » (`canaux/confirmation.py`)
- `2026-11-27-plan-de-tache-et-validateur-de-schema.md` — plan de tâche et validateur de schéma
- `2026-11-27-journal-de-projet-tools-journal-projet-py.md` — journal de projet (`tools/journal_projet.py`)
- `2026-11-27-miroir-memoire-journal.md` — miroir mémoire → journal
