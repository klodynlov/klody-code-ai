# Modèles locaux du chat

Activer les alias dans Klody Core et vérifier leur présence dans `GET /v1/models`. Dans Klody AI, utiliser `BACKEND=mlx`, une URL MLX sur la boucle locale et `KLODY_LOCAL_EXPERTS=1`, puis redémarrer le service. Conserver le modèle partagé habituel dans MLX_MODEL. Pour revenir au routage précédent, retirer le réglage KLODY_LOCAL_EXPERTS et redémarrer.

Le menu de modèles de l’interface affiche les choix disponibles. En mode Auto, le chat déclenche « Collaboration · Qwen + Nano » pour chaque demande classée difficile (`hard`), y compris en programmation. Le chat affiche le mode dans la décision de routage. La demande suivante est classée à nouveau. Les questionnaires interactifs conservent le généraliste.

Les demandes simples ou intermédiaires vont à Muse Glimmer 1.5 pour le code et à Qwen 4 pour le reste. Si la passerelle ne propose pas les deux modèles de la collaboration, le chat garde le routage individuel habituel (Muse pour le code, Nano pour les autres tâches difficiles si disponible). En cas de pression mémoire, le repli 503 configuré peut ramener un choix automatique au généraliste.

Le choix manuel d'un modèle reste prioritaire. Dans le chat, « Collaboration · Qwen + Nano » demande une réponse à Qwen 4 puis envoie la question et la réponse à Nano pour relecture, sans outils ni historique supplémentaire. La vérification est ajoutée à la réponse enregistrée. Si Nano est indisponible, la réponse initiale reste accessible. Ce second avis peut contenir des erreurs et ne valide pas les effets des actions réalisées. Le chargement successif de deux modèles augmente le délai de réponse.

## Latence de la collaboration

Si Klody Core refuse la relecture pour manque de mémoire, le chat surveille brièvement la charge locale via `GET /healthz` pendant la pause prévue. Si une requête qui empêchait le chargement de Nano se termine, le chat peut réessayer plus tôt. Le nombre de tentatives reste inchangé. En l’absence de conflit détecté ou si la sonde ne répond pas, le délai habituel s’applique. Seul Klody Core décide de l’admission et du déchargement des modèles.

Pour le snapshot Nano équipé de poids MTP, le script de préparation de Klody Core propose `--mtp`. Cette option accélère aussi les appels directs à Nano. Elle garde le raisonnement élevé de la relecture, son contexte et son plafond de génération. Mesurer séparément le temps de démarrage et le débit, puis comparer les corrections sur les mêmes brouillons. Le temps total dépend aussi de la longueur des réponses et de la charge du Mac.
