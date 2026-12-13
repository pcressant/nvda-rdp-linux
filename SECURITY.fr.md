# Politique de sécurité

Cette page est la traduction de [SECURITY.md](SECURITY.md), qui fait
référence.

## Versions prises en charge

Seules la dernière version publiée et `main` reçoivent les correctifs de
sécurité.

## Signaler une vulnérabilité

N'ouvrez pas d'issue publique. Signalez-la en privé avec le
[signalement privé de vulnérabilité](https://github.com/pcressant/nvda-rdp-linux/security/advisories/new)
de GitHub (onglet Security du dépôt, « Report a vulnerability »). Décrivez le
problème, le côté concerné (client, serveur, greffon FreeRDP, bibliothèque de
GNOME Remote Desktop) et comment le reproduire.

Ce projet est maintenu sur le temps libre : comptez une réponse sous deux
semaines. Un correctif est publié dès qu'il est prêt, avec un avis de sécurité
qui remercie la personne qui l'a signalé, sauf si elle préfère ne pas être
citée.

## Périmètre

En particulier :

- le traitement par le client de ce qu'envoie le NVDA distant (messages
  RDAccess, demandes de bips et de sons, chemins de fichiers) ;
- les sockets Unix du client et du serveur, et qui peut s'y connecter ;
- la bibliothèque chargée dans GNOME Remote Desktop (`nvda-rdp-grd-preload`)
  et le greffon FreeRDP (`nvda-rdp-dvc`) ;
- les canaux ouverts par la porte des canaux de GNOME Remote Desktop, et le
  fichier de liste d'autorisation que le paquet serveur installe pour elle ;
- le serveur BrlAPI, le module Speech Dispatcher et le service de réglages du
  serveur.

La sécurité de RDP lui-même, de FreeRDP, de GNOME Remote Desktop, de NVDA et
de RDAccess relève de ces projets.
