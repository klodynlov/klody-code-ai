<!-- Déplacé mot pour mot de CLAUDE.md le 2026-12-24. « plus haut », « plus bas » et « ci-dessus »
     renvoient à l'ordre de l'ancien fichier : voir l'index de CLAUDE.md. -->

## État au 2026-09-30 — memory-mcp et Blender se disputaient :8095

`memory_server` (#224, 2026-08-16) avait pris **:8095** par défaut — le port de
Blender Lab (`blender_server`, agent `com.klody.blender-mcp` versionné par #266,
consommé via `KLODY_MCP_SERVERS`). `com.klody.memory-mcp` n'a donc **jamais été
chargé** (`install-launchagents.sh --check` : `NON CHARGÉ`), et le charger aurait
mis deux démons KeepAlive sur le même bind : boucle pour le perdant, ou vol du
port à Blender selon l'ordre de démarrage au boot. Mémoire déplacée sur
**:8100** (libre sur la machine, dans le dépôt, klody-core et les LaunchAgents).

- ⚠️ **Le test « un agent par lanceur » était vert sur cette panne** : il
  compare des NOMS de fichiers. `tests/test_ports_mcp_uniques.py` compare les
  PORTS — lus dans le code (AST, affectations shell, `.env.example`), jamais
  dans la prose — et exige que module, lanceur et `.env.example` disent le même
  port pour un même service. Il a rougi sur l'état d'avant (3 collisions), et
  rejoue l'incident sur une copie pour prouver qu'il sait encore rougir.
- Même inventaire, deux collisions **latentes** (serveurs lancés en stdio) :
  `dreamx_server` en HTTP (:8091 = vlc → **:8102**) et `samplebrain_server` en
  HTTP (:8094, pris ensuite par Ableton → **:8103**).
- ⚠️ **Hors dépôt, non couvert par ce test** : le gateway klody-core lance son
  worker `lyricist` sur **:8082** (surcharge du plist) — le `MCP_PORT` par
  défaut du serveur MCP LibraryBrain (`klody_mcp/server.py`). Et ses défauts de
  code (vision 8092 = iface HTTP de VLC, lyricist 8094 = Ableton) ne tiennent
  que parce que le plist les surcharge.
- **memory-mcp n'entre PAS dans `KLODY_MCP_SERVERS`** (décidé le 2026-09-30) :
  Klody a déjà cette mémoire en process (`rappeler_memoire`,
  `agent/orchestrator.py`) ; ses 4 outils MCP feraient doublon et allongeraient
  un préfixe déjà à 383 outils ≈ 70 k tokens. Le serveur sert les clients
  EXTERNES (Codex, Claude Desktop) : `http://127.0.0.1:8100/mcp`.
- **`com.klody.memory-mcp` chargé le 2026-09-30 à 20:26**, après merge de #301
  et mise à jour du checkout principal (`91900a6`). Vérifié : 406 sur `/mcp`,
  `/health` à jour, 4 outils, `etat_memoire` disponible (provider `st`, même
  base `~/.klody/data/semantic_memory.db` que Klody), Blender intact sur :8095.
  Chargé À LA MAIN (plist rendu, `launchctl bootstrap`) : l'installeur sans
  argument aurait aussi rechargé les quatre agents en écart ci-dessous.

> ### ⚠️ Même soir — quatre agents installés ≠ dépôt, et l'installeur qui éteint
>
> `install-launchagents.sh --check` signalait 4 ÉCART, antérieurs à ce chantier :
>
> | agent | installé | dépôt |
> |---|---|---|
> | `ableton-mcp`, `blender-mcp`, `unity-mcp` | `/bin/bash <lanceur>` | `<lanceur>` seul |
> | `veille-qwen` | commentaire XML avec `--` | commentaire corrigé (#267) |
>
> Le `/bin/bash` n'était pas cosmétique : `point_d_entree()` lit la PREMIÈRE
> chaîne de `ProgramArguments`. Avec `/bin/bash` en tête, il ne trouvait ni
> lanceur ni module — **ces trois services échappaient au contrôle de
> péremption**, qui les aurait dits à jour quoi qu'il arrive. Les lanceurs sont
> `100755` avec shebang `env bash` : le retirer est sans risque.
>
> ⚠️ **L'installeur a laissé `ableton-mcp` ÉTEINT ~1 min.** `bootout` puis
> `bootstrap` immédiat ⇒ « Bootstrap failed: 5: Input/output error » : launchd
> n'avait pas fini de retirer le job. `set -eu` a arrêté le script APRÈS le
> `bootout`, sans nommer l'agent, les trois suivants non traités. Relancé par un
> `bootstrap` seul ; les trois autres rechargés un par un en attendant que
> `launchctl print gui/$UID/<label>` échoue avant le `bootstrap` (réessais à
> 2 s) — aucun échec. Cette procédure est celle de l'installeur depuis #304 :
> il attend le retrait, réessaie, et nomme tout agent qu'il n'a pas pu relancer
> (piège « `launchctl bootout` rend la main AVANT… », plus bas).
>
> `klody-mcp`, dit `PÉRIMÉ` (docstring de `klody_server` touchée par #301),
> rechargé pareil. État final, recalculé par
> `scripts/install-launchagents.sh --check` : **18 agents à jour, aucun écart,
> 0 point d'entrée périmé** sur 14 résidents.
