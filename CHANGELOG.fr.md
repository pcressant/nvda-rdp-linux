# Journal des modifications

Les changements notables de chaque version. Le format suit
[Keep a Changelog](https://keepachangelog.com/fr/1.1.0/) et les versions
suivent le [versionnage sémantique](https://semver.org/lang/fr/). Cette page
est la traduction de [CHANGELOG.md](CHANGELOG.md), qui fait référence.

## [Non publié]

## [0.5.1] - 2026-12-30

### Ajouté

- Client : plusieurs sessions RDP à la fois. Seule la première avait la parole
  et le braille ; c'est maintenant la session de la fenêtre ou de l'onglet
  Remmina qui a le focus.
- Client : la parole locale (celle d'Orca) est coupée quand le client RDP
  reprend le focus, pour qu'elle ne parle pas par-dessus le NVDA distant ;
  `--keep-local-speech-on-focus` la conserve.
- `--version` pour `nvda-rdp-client` et `nvda-rdp-settings`.
- Serveur : les canaux sont ouverts par la porte des canaux de GNOME Remote
  Desktop (D-Bus `org.gnome.RemoteDesktop.Rdp.Channels`,
  gnome-remote-desktop!475) quand GNOME Remote Desktop l'a, sans bibliothèque
  préchargée ; sinon par la bibliothèque préchargée comme avant. Le paquet
  inscrit `NVDA-SPEECH` et `NVDA-BRAILLE` dans la liste d'autorisation de
  GNOME Remote Desktop (`channels.d/nvda-rdp-server.conf`).
- Intégration continue : lint, tests unitaires, golden et système, construction
  des paquets.
- Publication automatique : les paquets Debian sont construits et joints à la
  release GitHub de chaque étiquette.

### Modifié

- Client : la parole distante est rendue muette, et non plus seulement
  interrompue, dès que le client RDP perd le focus et jusqu'à ce qu'il le
  reprenne ; la parole, les bips et les sons reçus entre-temps sont abandonnés.
- Paquets Nix : `freerdp-with-nvda-rdp` utilise le canal `rdaccess` propre à
  FreeRDP au lieu du greffon `nvda-rdp-dvc`. Les connexions créées pour les
  paquets Nix doivent changer leur canal virtuel dynamique de `nvda-rdp-dvc`
  en `rdaccess`. Les paquets Arch Linux et Debian gardent le greffon.
- Client : il écoute dans `$XDG_RUNTIME_DIR/rdaccess/` en plus de
  `$XDG_RUNTIME_DIR/nvda-rdp-linux/` ; `NVDA_RDP_SOCKET` et
  `NVDA_RDP_BRAILLE_SOCKET` remplacent les deux.
- Serveur : la table braille informatique et la langue du module de parole sans
  NVDA suivent la locale comme le client (`LC_ALL`, puis `LC_MESSAGES`, puis
  `LANG`), au lieu de `LANG` seul.
- `nvda-rdp-client` : `--cells` et `--rows` sont vérifiés au démarrage du
  client.

### Corrigé

- Client : la parole et le braille négocient avec RDAccess 3.0 sur l'ordinateur
  distant. Son serveur n'envoie rien avant le premier message du client ; le
  client annonce donc sa version du protocole dès la connexion, au lieu
  d'attendre celle du serveur. RDAccess 2.x reste pris en charge.
- Client : tant que BRLTTY tourne sans plage braille, le client garde une seule
  connexion BrlAPI et y attend une plage, au lieu d'ouvrir une nouvelle
  connexion toutes les 5 secondes. Avec BRLTTY 6.9.1, qui perd un descripteur
  de fichier à chaque autorisation polkit, cela finissait par inonder le
  journal.
- Serveur : un seul caractère parlé par NVDA (navigation caractère et
  épellation d'Orca) est entouré de `CharacterModeCommand` quand NVDA
  déclare la supporter, pour que le synthétiseur nomme la ponctuation ; les
  espaces, que le mode caractère laisse muets, sont envoyés comme leur nom
  parlé dans la langue de l'énoncé. Auparavant, les deux arrivaient bruts
  au synthétiseur et restaient muets.
- `nvda-rdp-client` : un seul caractère en mode caractère de NVDA est envoyé
  à Speech Dispatcher comme un `CHAR`, comme Orca envoie un caractère local,
  pour que Speech Dispatcher le nomme d'après ses propres tables de symboles,
  quel que soit le module de sortie. Le mode épellation, utilisé jusque-là,
  laissait la ponctuation au module : espeak-ng lisait « ● » (un champ de mot
  de passe) par son code de caractère, et d'autres modules ne disaient rien
  pour « . ».
- Serveur : une touche braille qui tape une barre oblique inversée en braille
  informatique la tape, au lieu de l'ignorer.
- Serveur : la connexion au Speech Dispatcher de la session, utilisée quand
  NVDA n'est pas attaché, est fermée quand elle échoue au lieu de rester
  ouverte.
- Serveur : un pair qui ne lit plus (le canal de GNOME Remote Desktop, un
  client BrlAPI) ne bloque plus le serveur de parole ou de braille ; ce qu'il
  ne prend pas attend, et au-delà de 1 Mio le serveur coupe la connexion.

### Retiré

- `overlays.brltty` : nixpkgs construit BRLTTY avec Polkit.

## [0.5.0] - 2026-11-26

### Ajouté

- Serveur : réglages des pilotes de NVDA, comme le pilote distant de
  RDAccess : les voix de NVDA dans Orca, et la nouvelle commande
  `nvda-rdp-settings` pour lire et changer les réglages du synthétiseur et de
  la plage braille de NVDA.
- Serveur : saisie en braille abrégé avec la table d'abrégé d'Orca ; gestes de
  la plage résolus dans l'ordre de NVDA, raccourcis du modèle compris ;
  verrouillage des touches de modification braille.
- Serveur : `timeSinceInput` répondu sur les deux canaux à partir du temps
  d'inactivité de Mutter.
- Serveur : pause à la prochaine marque de phrase de Speech Dispatcher ; icônes
  sonores et icône de majuscule d'Orca jouées par NVDA ; langues et pauses SSML
  au sein d'un message.

### Modifié

- Serveur : taille braille à partir des lignes et des colonnes ; une plage
  retirée est signalée à Orca ; un canal qui se rattache oublie les attributs
  du client précédent.
- Client : les mots d'Orca sont dits en un seul message, sans pause entre les
  mots, quand le serveur est celui de ce projet.

### Documenté

- Le verrouillage des majuscules n'est pas synchronisé par le serveur.

## [0.4.0] - 2026-11-22

### Corrigé

- Braille entre le client et le serveur de ce projet : le client envoie la
  taille de la plage après sa version de protocole, comme le gestionnaire de
  RDAccess, et le serveur la demande quand le canal est prêt, comme le pilote
  braille distant de RDAccess. Avant, chacun attendait l'autre et le braille
  d'Orca n'atteignait jamais un client Linux.

## [0.3.0] - 2026-11-22

### Ajouté

- Côté serveur : NVDA sous Windows, avec RDAccess et mstsc, prononce et
  affiche le braille d'Orca dans une session GNOME 49+ servie par GNOME Remote
  Desktop, écran de connexion distant compris.
- Pages de manuel `nvda-rdp-client(1)` et `nvda-rdp-server(7)`, avec leurs
  traductions françaises.

### Modifié

- Découpage en `nvda-rdp-common`, `nvda-rdp-freerdp-plugin`, `nvda-rdp-client`
  et `nvda-rdp-server`.
- Client : braille distant conservé en plein écran Remmina, priorité BrlAPI
  80, parole distante interrompue quand le client RDP perd le focus,
  reconnexion du greffon, contenu prononcé journalisé en DEBUG seulement.

[Non publié]: https://github.com/pcressant/nvda-rdp-linux/compare/v0.5.1...HEAD
[0.5.1]: https://github.com/pcressant/nvda-rdp-linux/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/pcressant/nvda-rdp-linux/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/pcressant/nvda-rdp-linux/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/pcressant/nvda-rdp-linux/releases/tag/v0.3.0
