<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Intergentum secure harness

<p align="center"><sub><a href="README.md">English</a> · <a href="README.ru.md">Русский</a> · <a href="README.zh-CN.md">简体中文</a> · <a href="README.es.md">Español</a> · <a href="README.hi.md">हिन्दी</a> · <a href="README.ja.md">日本語</a> · <a href="README.de.md">Deutsch</a> · <b>Français</b> · <a href="README.pt-BR.md">Português (Brasil)</a> · <a href="README.pl.md">Polski</a></sub></p>

**Intergentum est un système modulaire pour travailler avec un essaim d’agents IA.** Connectez un modèle et utilisez les agents dans l’interface web intégrée, ou intégrez Intergentum à votre propre application. La bibliothèque standard de Python suffit pour le lancer.

**Version alpha**

[**Démarrage rapide**](#démarrage-rapide) · [Travailler avec l’essaim](#travailler-avec-lessaim) · [Multimodalité](#multimodalité) · [Sécurité](#sécurité) · [Débogage](#pause-débogage-et-retour-en-arrière) · [Intégration](#modules-et-intégration)

![Création d’agents et attribution de compétences sur le canevas](assets/swarm.webp)

## Démarrage rapide

Pour démarrer, il suffit de disposer de **Python 3.11 ou d’une version ultérieure**. Aucun paquet tiers n’est requis.

Installez Intergentum depuis PyPI, puis lancez-le dans votre terminal.

```sh
pip install intergentum
intergentum
```

<details>
<summary><b>Lancer depuis les sources</b></summary>

Téléchargez le dépôt.

| Système | Lancement depuis la racine du dépôt |
|---|---|
| Windows | Double-cliquez sur `launch.bat` |
| macOS | Ouvrez `launch.command` |
| Linux | Exécutez `./launch.sh` |

</details>

L’interface web s’ouvre dans votre navigateur.

1. Dans le panneau **Files and settings**, sélectionnez `inference`. Dans le panneau de droite, connectez un modèle local ou un fournisseur d’IA dans le cloud.
2. Déplacez le canevas en maintenant le bouton gauche ou central de la souris et zoomez avec la molette. Dans le panneau **Hello!**, cliquez sur **Create agent** et écrivez au nouvel agent dans le chat.

Par défaut, le premier agent est un concierge. Il reçoit la tâche et choisit des sous-agents qui ont les rôles et les compétences nécessaires.

## Travailler avec l’essaim

**Sur le canevas, chaque agent est un chat.** Pendant que l’agent travaille, son fil affiche les messages, les appels d’outils et les résultats. Saisissez votre message directement dans le champ de texte pour parler au concierge ou à l’un des sous-agents.

Lorsqu’un agent appelle un outil ou crée un sous-agent, un nouveau nœud apparaît sur le canevas. Dézoomez pour voir toute l’équipe. Double-cliquez sur un nœud pour zoomer dessus et lire la conversation, examiner une image ou feuilleter un document terminé.

Intergentum propose des rôles et des compétences pour la recherche de sources, la préparation de documents et le travail sur les médias et la 3D. Un agent peut réunir les sources d’un rapport pendant qu’un autre met le document en page et vérifie le rendu des pages. Vous pouvez aussi composer une équipe vous-même. Créez des agents, faites glisser les rôles et les compétences de la palette vers eux et reliez ceux qui doivent échanger des messages.

<details>
<summary><b>Liens entre agents et salles</b></summary>

L’arbre montre qui a créé chaque nœud. Vous pouvez y ajouter des liens pour permettre les échanges de messages. Un lien accorde le droit d’appeler `send_message` avec un destinataire précis. Une même tâche peut combiner un graphe défini à l’avance et des sous-agents créés en cours de travail.

Vous pouvez placer une équipe dans une salle distincte. Vue de l’extérieur, la salle apparaît comme un outil unique avec son propre fil de messages. À l’intérieur, les agents et les outils de la salle travaillent ensemble. Les salles peuvent être imbriquées.

</details>

## Multimodalité

Le noyau permet de mêler texte et données binaires dans un même message. Un document, une image, un extrait audio ou un modèle 3D peut figurer dans le fil à côté de la tâche. Les outils traitent ces données et renvoient le résultat dans le chat.

![Un agent lance le rendu d’une scène et reçoit l’image d’un poste de radio](assets/render.webp)

| Données | Ce que vous pouvez demander à un agent |
|---|---|
| Images et animations | Recadrer une image, vérifier l’exposition à l’aide d’un histogramme ou créer une animation |
| Documents et feuilles de calcul | Lire un PDF, extraire des données d’un fichier XLSX ou mettre en page un rapport DOCX ou une présentation PPTX |
| Archives | Examiner le contenu d’une archive ZIP ou RAR et en extraire les documents voulus |
| Vidéo et audio | Créer un storyboard avec des codes temporels, retrouver une image précise, produire un spectrogramme ou couper les silences |
| 3D et CAO | Modéliser une pièce aux dimensions voulues, vérifier sa géométrie et en produire un rendu sous plusieurs angles |

![Spectrogramme des deux canaux d’un enregistrement stéréo](assets/spectrogram.webp)

<details>
<summary><b>Comment les données parviennent au modèle</b></summary>

Le noyau choisit une chaîne de conversions adaptée aux capacités du modèle. Par exemple, si un message contient un fichier STL, le module 3D peut produire une vue de la pièce et le module d’images préparer un PNG pour un modèle capable d’interpréter des images. Un son peut être représenté sous forme de spectrogramme, y compris en caractères pour un modèle textuel. Le fichier d’origine reste accessible aux outils.

</details>

## Sécurité

Les droits d’un agent déterminent quels outils il peut **voir** et appeler. Vous pouvez limiter les valeurs d’arguments acceptées par chaque outil. Par exemple, un agent de recherche peut avoir accès à la recherche, tandis qu’un agent chargé du rapport peut écrire uniquement dans le dossier de travail. Si un argument enfreint les restrictions, Intergentum rejette l’appel avant d’exécuter l’outil.

Pour exécuter du code, Intergentum intègre des bacs à sable pour **Typhon**, une version restreinte de Python. **TyphonLight** permet aux agents d’effectuer des calculs et de traiter du texte. **TyphonHeavy** donne aussi accès aux fichiers et bibliothèques autorisés. **SafeShell** est un shell virtuel pour les commandes et les pipelines, avec ses propres implémentations de commandes.

![Bacs à sable, droits d’accès aux outils et actes d’interaction externe](assets/security-en.svg)

Les accès au monde extérieur passent par des *actes*. Lire un fichier, effectuer une requête réseau, démarrer un processus et même consulter l’heure passent par une passerelle commune du noyau. Les outils utilisent le même mécanisme pour accéder aux disques virtuels et lire les pièces jointes du fil comme des fichiers.

## Pause, débogage et retour en arrière

Dans l’onglet **Timeline**, vous pouvez mettre le système en pause, définir un point d’arrêt, télécharger un instantané ou démarrer un enregistrement. Si un agent obtient un résultat inattendu, placez le curseur juste avant l’appel de l’outil. Le canevas affiche les messages déjà reçus par l’agent, les données qu’il a transmises à l’outil et le moment où la réponse est arrivée.

![Inspection de l’état des agents dans un enregistrement sauvegardé](assets/rewind.webp)

Déplacez le curseur dans l’enregistrement pour suivre le déroulement du travail de l’essaim. Pour reprendre à l’image sélectionnée, cliquez sur **Return here**. Intergentum restaure son état interne. Les changements externes persistent, par exemple un message déjà envoyé reste chez son destinataire.

Le module `loop_guard` repère les répétitions dans la génération et dans le fil d’un agent, notamment les appels répétés à un outil qui renvoient le même résultat. Selon la politique choisie, le module peut retirer le passage répété, détourner l’attention de l’agent avec un court texte ou une photo de chat, relancer l’étape ou arrêter l’agent.

Le module `idle_guard` surveille les agents inactifs. Il vérifie quels agents ils attendent et lesquels ont pu terminer sans le signaler.

## Modules et intégration

Intergentum repose sur un micronoyau et des modules enfichables. L’interface web est fournie sous forme de module et activée par défaut. Vous pouvez aussi exécuter Intergentum comme service ou l’intégrer à une application comme bibliothèque Python.

Les modules ajoutent des outils, des rôles, des compétences, la prise en charge de formats, des connecteurs de modèles et des éléments d’interface. Des modules intégrés permettent de compresser le contexte multimodal, de suivre les jetons et les budgets, et d’enregistrer puis de restaurer l’état. Vous pouvez sélectionner les modules dont votre application a besoin et ajouter les vôtres.

Vous pouvez configurer Intergentum dans l’interface web ou en modifiant les fichiers TOML. Pour la première configuration, consultez les guides pratiques dans [`docs_ru/guides`](https://github.com/VBDUnit/intergentum/tree/main/docs_ru/guides) ou demandez à votre assistant IA de les lire. Ils expliquent comment lancer Intergentum sans interface graphique, modifier les formats pris en charge, créer un module avec des outils et désactiver les modules inutilisés.

Si vous avez besoin de créer un module, un outil ou un rôle d’agent, demandez à votre assistant de lire les fichiers `SKILL.md` correspondants dans [`.claude/skills`](https://github.com/VBDUnit/intergentum/tree/main/.claude/skills). Ils décrivent les conventions de développement pour étendre Intergentum.

**Une instance d’Intergentum peut elle-même servir d’outil.** Par exemple, vous pouvez réunir une équipe de recherche dans une instance distincte et l’appeler comme un seul outil qui reçoit une question et renvoie un rapport. L’intégration MCP fonctionne dans les deux sens. Intergentum peut utiliser des outils externes et mettre les siens à disposition.

[Documentation en russe](https://github.com/VBDUnit/intergentum/tree/main/docs_ru) · [Concept](https://github.com/VBDUnit/intergentum/tree/main/docs_ru/canon/concept) · [Architecture](https://github.com/VBDUnit/intergentum/tree/main/docs_ru/canon/architecture) · [Modules](https://github.com/VBDUnit/intergentum/tree/main/modules)

## Auteur et licence de ИНТЕРГЕНТУМ (INTERGENTUM)

L’auteur du système est Dmitry Moskvin (VBDUnit).

[Article sur Intergentum publié sur Habr (en russe)](https://habr.com/ru/articles/1105070/)

Le code est distribué sous licence [Apache 2.0](https://github.com/VBDUnit/intergentum/blob/main/LICENSE) et la documentation sous licence [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
