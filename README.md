# Multi-Site Housing Bot (0 AI Tokens)

Bot Python gratuit (0 token IA, zero navigateur) pour trouver et surveiller les meilleurs logements autour de **Grenoble / Saint-Martin-d'Hères (GAEL) / Chambéry**.

## Sites couverts automatiquement
1. **La Carte des Colocs** (`lacartedescolocs.fr`) — Colocations & locations à Grenoble, SMH, Fontaine, Échirolles, Chambéry
2. **Colocation-adulte.fr** (`colocation-adulte.fr`) — Offres `PROPOSE` (hors demandes `CHERCHE`), filtrées par genre accepté
3. **ToitChezMoi** (`toitchezmoi.com`) — Logements contre services (0–150 €) vérifiés par coordonnées GPS du bassin Grenoble/Chambéry
*(CROUS est désactivé par défaut car déjà surveillé par `crous_monitor`; activable via `"crous": true` dans `config.json`.)*

> **Note sur Leboncoin & Lokaviz :** Leboncoin (protection DataDome 403) et Lokaviz (challenge Anubis) bloquent les scripts automatisés. Pour Leboncoin, active gratuitement l'alerte officielle *"Sauvegarder la recherche"* dans l'app/site Leboncoin (0 token, notifications e-mail/push instantanées).

## Filtres & Score (0–100)
- **Exclus d'office :** La Villeneuve, Village Olympique, Arlequin, Mistral, Teisseire, Abbaye, Lys Rouge ; annonces réservées aux femmes ; permis/voiture exigé ; Visale obligatoire ; budget > 300 € (chambres/colocs) ou > 450 € (studios/CROUS).
- **Score :** Priorise 0 € / ≤ 250 € / ≤ 300 €, proximité SMH / Gières / Tram B-C, bail individuel / loi ELAN / CROUS, meublé / tout compris.

## Commandes utiles
- `show_best_now.bat` (ou `python housing_monitor.py --top 15`) : affiche tout de suite le classement des meilleurs logements trouvés.
- `python housing_monitor.py --top 10 --send-top` : envoie le Top 8 sur Telegram.
- `python housing_monitor.py --seed` : enregistre les annonces actuelles sans spammer Telegram, puis alerte uniquement sur les **nouvelles** offres.
- `start_housing_monitor.bat` : lance la surveillance continue (toutes les ~5 min) avec alertes Telegram + Windows Toast + son.
