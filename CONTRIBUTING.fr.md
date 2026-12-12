# Contribuer

Merci de votre intérêt pour NVDA RDP Linux. Les rapports de bug, les tests en
session réelle et les pull requests sont les bienvenus. Cette page est la
traduction de [CONTRIBUTING.md](CONTRIBUTING.md), qui fait référence.

## Signaler un bug

Ouvrez une issue avec le formulaire de rapport de bug. Il demande ce qu'il
faut pour reproduire : le côté (client ou serveur), la distribution et la
façon dont les paquets ont été installés, les versions
(`nvda-rdp-client --version`, FreeRDP ou Remmina, NVDA et RDAccess, GNOME pour
le serveur) et les journaux au niveau DEBUG
([run.fr.md](run.fr.md), [docs/server.fr.md](docs/server.fr.md)).

Les journaux au niveau DEBUG contiennent ce qui a été prononcé et affiché en
braille : relisez-les avant de les joindre et retirez ce qui est privé.

Un problème de sécurité ne se signale pas dans une issue : voir
[SECURITY.fr.md](SECURITY.fr.md).

## Environnement de développement

Tout vient de la flake Nix :

```bash
nix develop
pytest -q          # tests unitaires, de contrat et golden
scripts/lint       # ruff, mypy, clang-format, clang-tidy, mandoc
nix flake check    # aussi le test système NixOS dans des VM (KVM)
pre-commit install # facultatif : ruff et clang-format avant chaque commit
```

[run.fr.md](run.fr.md) décrit l'architecture et les tests manuels ;
[docs/packaging.fr.md](docs/packaging.fr.md) les paquets et leurs tests dans
des VM Arch Linux et Debian.

## Pull requests

- Un changement par pull request, avec des tests : des tests unitaires pour
  la logique, et un scénario golden (`tests/golden/`) pour un comportement
  visible de l'extérieur.
- La CI doit passer : lancer `scripts/lint` et `pytest` avant de pousser
  évite un aller-retour.
- Les transcriptions golden font référence. En réenregistrer une est un
  changement de comportement que la pull request explique ; relisez chaque
  ligne modifiée de la transcription.
- Le code, les commentaires, les journaux, les tests et les messages de
  commit sont en anglais. La documentation utilisateur (`README.md`, `run.md`,
  `docs/*.md`, `CHANGELOG.md`) et les pages de manuel ont une traduction
  française (`*.fr.md`, `man/fr/`), tenue à jour : modifiez les deux, ou
  signalez dans la pull request que la traduction manque.
- Messages de commit : un sujet court à l'impératif, en anglais (« Mute
  remote speech while… »), puis la raison du changement.
- Ajoutez une ligne à la section « Unreleased » de `CHANGELOG.md` pour tout
  changement visible par un utilisateur.
- Les changements du protocole RDAccess suivent le comportement de
  RDAccess ; citez le code de RDAccess ou une session capturée.

## Publications

Voir [docs/packaging.fr.md](docs/packaging.fr.md) : une étiquette `vX.Y.Z`
publie la version.

## Licence

Les contributions sont acceptées sous la licence du projet,
GPL-2.0-or-later ([LICENSE](LICENSE)).
