# Modèles locaux du chat

Activer les alias dans Klody Core et vérifier leur présence dans `GET /v1/models`. Dans Klody AI, utiliser `BACKEND=mlx`, une URL MLX sur la boucle locale et `KLODY_LOCAL_EXPERTS=1`, puis redémarrer le service. Conserver le modèle partagé habituel dans MLX_MODEL. Pour revenir au routage précédent, retirer le réglage KLODY_LOCAL_EXPERTS et redémarrer.

Le menu de modèles de l’interface affiche les choix disponibles. En mode Auto, le chat déclenche « Collaboration · Qwen + Nano » pour chaque demande classée difficile (`hard`), y compris en programmation. Le chat affiche le mode dans la décision de routage. La demande suivante est classée à nouveau. Les questionnaires interactifs conservent le généraliste.

Les demandes simples ou intermédiaires vont à Muse Glimmer 1.5 pour le code et à Qwen 4 pour le reste. Si la passerelle ne propose pas les deux modèles de la collaboration, le chat garde le routage individuel habituel (Muse pour le code, Nano pour les autres tâches difficiles si disponible). En cas de pression mémoire, le repli 503 configuré peut ramener un choix automatique au généraliste.

Le choix manuel d'un modèle reste prioritaire. Dans le chat, « Collaboration · Qwen + Nano » demande une réponse à Qwen 4 puis envoie la question et la réponse à Nano pour relecture, sans outils ni historique supplémentaire. La vérification est ajoutée à la réponse enregistrée. Si Nano est indisponible, la réponse initiale reste accessible. Ce second avis peut contenir des erreurs et ne valide pas les effets des actions réalisées. Le chargement successif de deux modèles augmente le délai de réponse.

## Latence de la collaboration

Si Klody Core refuse la relecture pour manque de mémoire, le chat surveille brièvement la charge locale via `GET /healthz` pendant la pause prévue. Si une requête qui empêchait le chargement de Nano se termine, le chat peut réessayer plus tôt. Le nombre de tentatives reste inchangé. En l’absence de conflit détecté ou si la sonde ne répond pas, le délai habituel s’applique. Seul Klody Core décide de l’admission et du déchargement des modèles.

Pour le snapshot Nano équipé de poids MTP, le script de préparation de Klody Core propose `--mtp`. Cette option accélère aussi les appels directs à Nano. Elle garde le raisonnement élevé de la relecture, son contexte et son plafond de génération. Mesurer séparément le temps de démarrage et le débit, puis comparer les corrections sur les mêmes brouillons. Le temps total dépend aussi de la longueur des réponses et de la charge du Mac.

## Collaboration et études de cas sans outil

La sélection manuelle de Collaboration prépare Qwen 4 en arrière-plan si le catalogue local contient les deux experts, que la mémoire réservée est nulle et que tous les moteurs sont arrêtés. Cette requête technique contient seulement « OK » et demande un jeton. Elle passe par les contrôles mémoire de Klody Core. La préparation est facultative et peut occuper la mémoire de Qwen avant le premier message. Le mode Auto ne lance pas cette préparation.

Le chat reconnaît localement certaines analyses autonomes, dès le premier tour, en Auto ou Collaboration. Exemple de demande éligible.

> Sans outil, compare les risques, le coût et le plan de validation de ce cas fictif. Deux sites livrent chacun 90 colis par heure. Le trafic atteint 140 colis par heure et un site peut tomber en panne. Propose une solution en 5 phrases.

Une consigne explicite sans outils, un cas autonome, une demande d’analyse et au moins trois critères sont nécessaires. La voie directe conserve la base locale et la conversation. Elle évite le chargement du modèle de classification et omet le contexte du dépôt, les compétences, la mémoire externe et les schémas d’outils. Les échanges déjà entamés, plans ouverts, questionnaires et choix individuels conservent le parcours habituel.

Pour une synthèse explicitement courte (4 à 8 phrases en chiffres, ou « en bref »), Qwen réserve deux phrases à Nano. Nano utilise le niveau de raisonnement `low` si le brouillon tient en 1 200 caractères. Les autres relectures restent en `high`. Le nombre de phrases est une consigne. Aucune réponse n’est coupée à 30 secondes. Le chargement des poids et la durée du raisonnement peuvent faire dépasser cet objectif.

Mesurer depuis l’envoi jusqu’à l’événement `done`, vérifier les deux réponses en mémoire et compter séparément le temps entre la sélection manuelle et la fin de la préparation. Comparer les résultats chiffrés, les hypothèses, les risques et les conditions de validation sur des questions inédites.
