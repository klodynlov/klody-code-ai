# Modèles locaux du chat

Activer les alias dans Klody Core et vérifier leur présence dans `GET /v1/models`. Dans Klody AI, utiliser `BACKEND=mlx`, une URL MLX sur la boucle locale et `KLODY_LOCAL_EXPERTS=1`, puis redémarrer le service. Conserver le modèle partagé habituel dans MLX_MODEL. Pour revenir au routage précédent, retirer le réglage KLODY_LOCAL_EXPERTS et redémarrer.

Le menu de modèles de l’interface affiche les choix disponibles. En mode Auto, lorsque le routeur est actif, les tâches de programmation utilisent Muse Glimmer 1.5, les autres tâches classées difficiles utilisent Mistral 5 Nano et les demandes courantes vont à Qwen 4. Les questionnaires interactifs conservent le généraliste. Si l’alias visé manque, le routage habituel reprend. En cas de pression mémoire, le repli 503 configuré peut ramener un choix automatique au généraliste.

Le choix manuel d'un modèle reste prioritaire. Dans le chat, « Collaboration · Qwen + Nano » demande une réponse à Qwen 4 puis envoie la question et la réponse à Nano pour relecture, sans outils ni historique supplémentaire. La vérification est ajoutée à la réponse enregistrée. Si Nano est indisponible, la réponse initiale reste accessible. Ce second avis peut contenir des erreurs et ne valide pas les effets des actions réalisées. Le chargement successif de deux modèles augmente le délai de réponse.
