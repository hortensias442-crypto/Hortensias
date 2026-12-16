# Danané Go (serveur Python / Flask)

Un seul serveur, quatre sites :
- `/` : site client
- `/taximetre` : site taximètre
- `/partenaire` : site partenaire
- `/admin` : site administrateur (connexion seulement, pas d'inscription)

Un compte ne peut se connecter que sur son propre site.

## Déployer sur Railway
1. Mettez ce dossier sur GitHub.
2. Railway → New Project → Deploy from GitHub repo (Python détecté via `requirements.txt`, démarrage via `Procfile`).
3. Dans le projet : **+ New → Database → PostgreSQL**.
4. Service web → Variables :
   - `DATABASE_URL` = `${{Postgres.DATABASE_URL}}`
   - `JWT_SECRET` = une longue phrase secrète aléatoire
   - `ADMIN_PHONE` = votre numéro, exactement 10 chiffres (ex : 0707000000)
   - `ADMIN_PASSWORD` = votre mot de passe admin
5. Settings → Networking → **Generate Domain**, puis ouvrez `/admin`.

## Test local
```
pip install -r requirements.txt
export DATABASE_URL=postgresql://user:pass@localhost:5432/danane JWT_SECRET=x ADMIN_PHONE=0700000000 ADMIN_PASSWORD=secret12
python app.py        # puis http://localhost:3000
```
Ouvrez les pages via le serveur, pas en double-cliquant sur les fichiers HTML.

## Notifications
Qui est prévenu :
- **Admin** : à chaque nouvelle demande (taxi ou commande).
- **Taximètre** : quand l'admin le choisit pour une course.
- **Client** : quand le taximètre appuie sur « J'accepte, je pars ».

Comment :
- **Dans la page** (page ouverte) : son, vibration, bandeau et titre de l'onglet qui clignote. Une cloche 🔔/🔕 dans l'en-tête coupe ou rétablit le son et la vibration. La page vérifie les changements toutes les 4 secondes (`/api/pulse`, très léger) et se met à jour tout de suite.
- **Notifications push** (application fermée) : un bandeau propose « Activer ». Aucune configuration : les clés VAPID sont créées au premier démarrage et gardées en base (table `app_settings`).
  - Recommandé : ajouter la variable `VAPID_SUBJECT` = `mailto:votre@email.com`.
  - Facultatif : `VAPID_PUBLIC_KEY` et `VAPID_PRIVATE_KEY` pour imposer vos propres clés.
  - Le site doit être en HTTPS (Railway le fait).
  - **iPhone** : les push ne marchent que si l'espace est ajouté à l'écran d'accueil (Partager → Sur l'écran d'accueil), puis ouvert depuis l'icône. iOS 16.4 minimum. Safari iPhone ne gère pas la vibration dans la page.
  - À la déconnexion, l'appareil est retiré : il ne reçoit plus les alertes de ce compte.

## Fonctionnalités reprises de NVD
- **Suivi du taxi** (client) : bouton « Suivre mon taxi » sur la demande. Dès que le taximètre a appuyé sur « J'accepte, je pars », le client voit sa distance à vol d'oiseau (taxi), une estimation du temps (≈ 25 km/h), l'heure de la dernière position et un lien vers la carte. Le numéro du taximètre n'est jamais montré. Le taximètre partage sa position pendant toute sa course, même s'il se met « indisponible ».
- **Messagerie client ↔ taximètre**, par course : ouverte de « taxi choisi » jusqu'à « terminée », puis en lecture seule. Messages de 500 caractères maximum, compteur de non lus, alerte son/vibration/push à la réception (pas d'alerte dans la page si la conversation est déjà ouverte).
- **Avis** : le client note le taximètre de 1 à 5 étoiles (commentaire facultatif) une fois la course terminée, une seule fois par course. Le taximètre voit sa note moyenne ; l'admin voit la note sur chaque demande, dans la liste des comptes et dans la liste des taxis proches au moment d'en choisir un.
- **Bouton SOS** (client et taximètre) : bouton rouge fixe en bas à droite, avec confirmation. Il prévient l'admin par un push urgent (son, vibration) et partage la position en direct. Le bandeau rouge « Terminer l'alerte » remplace le bouton, et l'alerte est reprise après un rechargement ou une reconnexion. L'admin voit un encadré rouge (téléphone, carte, ancienneté de la position) et peut clore l'alerte.

## Mot de passe oublié (repris de NVD)
Sur chaque page de connexion (client, taximètre, partenaire), le lien **« Mot de passe oublié ? »** ouvre une conversation avec l'administration, sans qu'il faille être connecté.
1. La personne saisit son numéro et écrit à l'administration (l'admin est prévenu par push et par son/bandeau dans la page).
2. Dans l'espace admin, onglet **🔑 Mot de passe**, l'admin ouvre la conversation, vérifie que c'est bien le propriétaire du compte, puis appuie sur **« Envoyer le code »**. Il peut aussi lire le code d'un compte depuis **Tous les comptes → Voir le dossier → Code de réinitialisation** (pour le donner par téléphone).
3. La personne saisit le code à 6 chiffres (proposé automatiquement) et son nouveau mot de passe (6 caractères minimum). Elle peut aussi saisir un code reçu par un autre moyen (« Je saisis mon code »).

Sécurité :
- Le code n'est **jamais stocké** : il est recalculé à partir de l'identifiant du compte et de l'heure, et change toutes les 5 minutes (le code précédent reste accepté 5 minutes de plus).
- **Verrouillage côté serveur, par numéro** : 4 essais faux → verrou de 10 min ; ensuite 2 essais avant chaque nouveau verrou, durée doublée à chaque fois (10, 20, 40 min… plafond 24 h). Un bon code remet le compteur à zéro. 5 demandes maximum par heure et par numéro.
- Après une réinitialisation, **toutes les sessions ouvertes sont fermées** et les appareils abonnés aux notifications du compte sont retirés.
- La réponse ne dit jamais si un numéro a un compte. Le compte administrateur n'utilise pas ce circuit.
- Variable facultative `RESET_CODE_SECRET` : secret qui sert à calculer les codes (par défaut, dérivé de `JWT_SECRET`). Les tables nécessaires sont créées toutes seules au démarrage.

## Paiement
`POST /api/requests/<id>/pay` valide le paiement sans argent réel (mode test).
Pour du vrai Mobile Money (Orange, MTN, Moov, Wave) : brancher CinetPay/Wave dans la fonction `pay()` de `app.py`.

## Connexion par QR code, changement de mot de passe et animation de vérification (repris de NVD)
Sur les 4 espaces (client, taximètre, partenaire, admin). Fichier `public/account.js`, route `app.py`, QR via `qrcode.min.js` (affichage) et `jsqr.min.js` (lecture), servis par le serveur lui-même (aucun site externe).

**Se connecter par QR code** (façon WhatsApp Web)
1. Sur l'appareil à connecter : page de connexion → **📷 Se connecter avec un QR code**. Un QR valable 2 minutes s'affiche.
2. Sur un appareil déjà connecté au même espace : **Mon compte → Connecter un autre appareil**, scanner le QR, puis **« Oui, connecter »**.
3. L'autre appareil est connecté tout seul.

Sécurité : le QR ne contient qu'un code de confirmation ; seul l'appareil qui l'a créé connaît le secret qui permet de récupérer la session (voir le QR ne suffit pas). Usage unique, 2 minutes, un compte ne peut confirmer qu'un QR affiché sur son propre espace, et une confirmation est demandée avant de connecter (contre un QR piégé présenté par quelqu'un d'autre). Caméra : le site doit être en HTTPS (Railway le fait).

**Changer son mot de passe** (connecté) : **Mon compte → Changer mon mot de passe**, avec
- le **mot de passe actuel**, ou
- le **code temporaire** à 6 chiffres (celui du « mot de passe oublié », qui change toutes les 5 minutes). Le bouton « Demander le code à l'administration » l'écrit à l'admin, et le code envoyé remplit les cases tout seul. Pas de code temporaire pour l'admin.
- Après le changement, l'appareil courant reste connecté et **tous les autres sont déconnectés** (leurs notifications push sont aussi retirées).
- Essais limités côté serveur comme pour « Mot de passe oublié » (4 essais, puis verrous de 10 min, 20 min, 40 min… plafond 24 h), séparément pour le mot de passe actuel et pour le code.

**Animation de vérification du code temporaire** : anneau qui tourne (1,15 s minimum) puis ✓ avec étincelles si le code est bon, ou tremblement rouge « Code incorrect » s'il est refusé. Elle accompagne le code temporaire dans le changement de mot de passe et dans « Mot de passe oublié » (`verifierCodeAvecAnimation(appel)` dans `account.js`, réutilisable ailleurs).

## Autres fonctionnalités reprises de NVD

**Protection contre les tentatives de connexion** (`/api/login`)
- 3 mots de passe faux pour un même numéro et un même espace → connexion bloquée **côté serveur** 15 min ; à chaque nouveau palier la durée double (15, 30, 60 min… plafond 24 h). Un bon mot de passe pendant le blocage reste refusé (429).
- Sur **/admin**, l'adresse IP est aussi bloquée (changer de numéro ne contourne rien) et les administrateurs reçoivent une alerte push quand un blocage se déclenche.
- Les compteurs sont dans la table `reset_attempts` (clés `login:…`), nettoyée automatiquement.

**Mes appareils connectés** (**Mon compte → Mes appareils connectés**)
- Chaque connexion (mot de passe ou QR) enregistre l'appareil (« Chrome · Android »…) avec sa dernière activité (table `device_sessions`, le jeton porte un identifiant d'appareil).
- On peut **déconnecter un appareil** ou **tous les autres** : leur session est coupée tout de suite et leurs notifications push retirées. « Quitter » retire aussi l'appareil de la liste. Les anciens jetons (avant cette version) restent valables jusqu'à leur expiration.

**QR de prise en charge et d'arrivée** (inspiré du double QR de livraison de NVD)
- Course avec taximètre en route : le client ouvre **📱 Mon QR** sur sa demande ; le taximètre appuie sur **📷 Scanner le QR du client** → « client pris en charge ». Le QR change ensuite tout seul : scanné une 2e fois, il termine la course.
- Le QR est signé (HMAC) : propre à la course, à l'étape et au client. Un QR d'une autre course, rejoué ou d'une autre étape est refusé. Les boutons manuels existants restent utilisables (batterie vide, pas de caméra).

**Mode sombre** : **Mon compte → Apparence** : Auto (suit le téléphone), Clair ou Sombre, mémorisé sur l'appareil.
