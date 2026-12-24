<!-- Déplacé mot pour mot de CLAUDE.md le 2026-12-24. « plus haut », « plus bas » et « ci-dessus »
     renvoient à l'ordre de l'ancien fichier : voir l'index de CLAUDE.md. -->

## État au 2026-09-27 — l'extraction de faits était morte depuis 2,5 mois

`agent/memory_extractor.py::_client_llm` visait `OLLAMA_BASE_URL` avec
`MODEL_FALLBACK` (`mistral:latest`, un nom Ollama) **quel que soit `BACKEND`**.
En mlx, Ollama n'est même pas installé (`lsof -iTCP:11434` vide). Relevé dans
`logs/agent.log` : dernière extraction réussie le **2026-07-18 02:20**, puis
**164** « Erreur LLM » (127 fin de session, 37 mi-session ; timeouts en juin,
`Connection error.` depuis juillet), toutes en WARNING, sans URL ni modèle.
L'extraction de fin de message WebSocket (`mem-extractor`) et la mi-session
n'apprenaient plus rien, et rien ne le disait.

- **Cible** : `config.LLM_*` + alias `LLM_MODEL` (`brain`) en mlx ;
  `MODEL_FALLBACK` reste réservé au mode ollama — même piège que
  `_fallback_model_utilisable` (2026-09-20). `MEMORY_EXTRACTOR_MODEL` surcharge
  (une entrée dédiée du registre un jour, jamais une surcharge de `brain`).
- **Coût mesuré sur `brain`** (conversation maximale, 2 775 tokens de prompt) :
  **3,0 s** (2,1 s en rejeu exact, ce qui n'arrive pas en usage). Le cache de
  préfixe du chat (69 schémas) **survit** à une extraction (0,18 s avant et
  après, `--prompt-cache-bytes 8G`) ; un tour lancé pendant une extraction paie
  **+0,56 s**, pas 3 s (`--decode-concurrency 8`).
- ⚠️ **Coût INDIRECT** : un fait nouveau change `lt_section` du prompt système,
  donc le tour suivant rate le cache depuis le token 0 (préfixe EXACT, #270).
  **Mesuré et traité par #291** (section suivante) : système identique entre
  deux messages 95 % → 83 % avec extraction, ramené à 95 % en figeant la
  section pour la session.
- **Journal d'usage** : `X-Klody-App: klody-ai` + **`X-Klody-Source: system`** —
  sans lui, chaque extraction (une par message) serait classée `user` et
  nourrirait le miner d'habitudes. Session posée par requête (`extra_headers`),
  le client étant partagé. Vérifié en base : `klody-ai | system | <session>`.
- **La panne se voit** : la cause nomme la cible (`expliquer_erreur_llm`), le 3ᵉ
  échec consécutif passe en **ERROR** « HORS SERVICE », `etat_extraction()` rend
  trois verdicts (`non_tentee` / `operationnelle` / `en_echec`), lus par
  `/api/status` (`extraction_memoire`, informatif, jamais un 503), `/status` et
  la fin de session CLI. 12 mutations rejouées, 12 rouges.
- ⚠️ **Réparer la cible a rendu RÉELLE une fuite de la suite.** Le thread
  `mem-extractor` des tests WebSocket tapait :11434 (refusé, invisible) ; il
  tapait désormais `brain` — **2 appels par passe** de
  `tests/integration/test_websocket_chat.py`, lus dans `journal.db`. Garde de
  **session** dans `tests/conftest.py` (`_extraction_memoire_hors_reseau`).
  Contre-épreuve : SANS garde ⇒ +3 appels réels. La portée session est une
  PRÉCAUTION (le thread démon pourrait partir après le teardown) : la course
  n'a pas été observée — garde en portée test, 0 appel sur 5 passes, 0 sur 8
  côté #287. ⚠️ Première version de ce paragraphe : « une garde par test serait
  déjà restaurée », affirmé sans l'avoir mesuré — c'est #287 qui l'a relevé.
- ⚠️ **Mesurer contre le gateway sans `X-Klody-Source: system` pollue le miner** :
  ma propre mesure (app `mesure-extracteur`) a posé 17 événements `user` dans
  `journal.db` — une app inconnue n'est PAS dans `_SYSTEM_APPS`. Tout script de
  mesure doit poser l'en-tête.
