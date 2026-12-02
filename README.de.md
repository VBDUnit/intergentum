<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Intergentum secure harness

<p align="center"><sub><a href="README.md">English</a> · <a href="README.ru.md">Русский</a> · <a href="README.zh-CN.md">简体中文</a> · <a href="README.es.md">Español</a> · <a href="README.hi.md">हिन्दी</a> · <a href="README.ja.md">日本語</a> · <b>Deutsch</b> · <a href="README.fr.md">Français</a> · <a href="README.pt-BR.md">Português (Brasil)</a> · <a href="README.pl.md">Polski</a></sub></p>

**Intergentum ist ein modulares System für die Arbeit mit einem Schwarm von KI-Agenten.** Binden Sie ein Modell an und arbeiten Sie mit den Agenten in der integrierten Weboberfläche. Sie können Intergentum auch in Ihre eigene Anwendung einbetten. Zum Starten genügt die Python-Standardbibliothek.

**Alpha-Version**

[**Schnellstart**](#schnellstart) · [Mit dem Schwarm arbeiten](#mit-dem-schwarm-arbeiten) · [Multimodalität](#multimodalität) · [Sicherheit](#sicherheit) · [Debugging](#pausieren-debuggen-und-zurückspulen) · [Einbettung](#module-und-einbettung)

![Agenten auf der Arbeitsfläche erstellen und ihnen Skills zuweisen](assets/swarm.webp)

## Schnellstart

Zum Starten brauchen Sie **Python 3.11 oder neuer**. Drittanbieterpakete sind nicht erforderlich.

Installieren Sie Intergentum von PyPI und starten Sie es im Terminal.

```sh
pip install intergentum
intergentum
```

<details>
<summary><b>Aus dem Quellcode starten</b></summary>

Laden Sie das Repository herunter.

| Plattform | Start im Hauptverzeichnis des Repositorys |
|---|---|
| Windows | Doppelklicken Sie auf `launch.bat` |
| macOS | Öffnen Sie `launch.command` |
| Linux | Führen Sie `./launch.sh` aus |

</details>

Die Weboberfläche öffnet sich im Browser.

1. Wählen Sie unter **Files and settings** den Eintrag `inference`. Binden Sie rechts ein lokales Modell oder einen KI-Anbieter in der Cloud an.
2. Ziehen Sie die Arbeitsfläche mit der linken oder mittleren Maustaste und zoomen Sie mit dem Mausrad. Klicken Sie im Feld **Hello!** auf **Create agent** und schreiben Sie dem neuen Agenten im Chat.

Der erste Agent ist standardmäßig ein Concierge. Er nimmt die Aufgabe entgegen und wählt dafür Subagenten mit passenden Rollen und Skills aus.

## Mit dem Schwarm arbeiten

**Jeder Agent auf der Arbeitsfläche ist ein Chat.** Während der Agent arbeitet, erscheinen in seinem Verlauf Nachrichten, Werkzeugaufrufe und Ergebnisse. Schreiben Sie direkt ins Eingabefeld, um mit dem Concierge oder einem seiner Subagenten zu sprechen.

Sobald ein Agent ein Werkzeug aufruft oder einen Subagenten erstellt, erscheint ein neuer Knoten auf der Arbeitsfläche. Zoomen Sie heraus, um das ganze Team zu sehen. Per Doppelklick auf einen Knoten können Sie heranzoomen, den Chat lesen, ein Bild betrachten oder ein fertiges Dokument durchblättern.

Intergentum bringt Rollen und Skills für die Quellenrecherche, die Dokumenterstellung und die Arbeit mit Medien und 3D-Modellen mit. Ein Agent kann Material für einen Bericht sammeln, während ein anderer das Dokument gestaltet und das Seitenlayout prüft. Sie können ein Team auch selbst zusammenstellen. Erstellen Sie Agenten, ziehen Sie Rollen und Skills aus der Palette auf die Agenten und verbinden Sie diejenigen, die Nachrichten austauschen sollen.

<details>
<summary><b>Verbindungen zwischen Agenten und Räume</b></summary>

Der Baum zeigt, wer welchen Knoten erstellt hat. Zusätzlich lassen sich Verbindungen für den Nachrichtenaustausch einzeichnen. Eine solche Verbindung erteilt die Berechtigung, `send_message` für einen bestimmten Empfänger aufzurufen. Ein vorab definierter Graph kann innerhalb einer Aufgabe mit Subagenten zusammenarbeiten, die erst im Laufe der Arbeit entstehen.

Sie können ein Team in einem eigenen Raum unterbringen. Von außen erscheint der Raum als einzelnes Werkzeug mit eigenem Nachrichtenverlauf. Im Raum arbeiten eigene Agenten und Werkzeuge. Räume lassen sich verschachteln.

</details>

## Multimodalität

Der Kernel unterstützt Nachrichten, die sowohl Text als auch Binärdaten enthalten. Ein Dokument, ein Bild, ein Audioclip oder ein 3D-Modell kann direkt neben der Aufgabe im Nachrichtenverlauf stehen. Werkzeuge verarbeiten diese Daten und geben die Ergebnisse an den Chat zurück.

![Ein Agent rendert eine Szene und erhält das Bild eines Radios](assets/render.webp)

| Daten | Mögliche Aufgaben für Agenten |
|---|---|
| Bilder und Animationen | Ein Bild zuschneiden, die Belichtung anhand eines Histogramms prüfen oder eine Animation erstellen |
| Dokumente und Tabellen | Ein PDF lesen, Daten aus einer XLSX-Datei extrahieren oder einen DOCX-Bericht bzw. eine PPTX-Präsentation gestalten |
| Archive | Den Inhalt eines ZIP- oder RAR-Archivs prüfen und ausgewählte Dokumente extrahieren |
| Video und Audio | Ein Storyboard mit Zeitcodes erstellen, ein bestimmtes Bild finden, ein Spektrogramm erzeugen oder Stille herausschneiden |
| 3D und CAD | Ein Bauteil nach Maßen modellieren, die Geometrie prüfen und es aus mehreren Blickwinkeln rendern |

![Spektrogramm der beiden Kanäle einer Stereoaufnahme](assets/spectrogram.webp)

<details>
<summary><b>Wie die Daten zum Modell gelangen</b></summary>

Der Kernel wählt eine Kette von Konvertierungen, die zum Modell passt. Enthält eine Nachricht etwa eine STL-Datei, kann das 3D-Modul eine Ansicht des Bauteils rendern. Das Bildmodul kann daraus eine PNG-Datei für ein Modell mit Bildverständnis erstellen. Audio lässt sich als Spektrogramm darstellen, für reine Textmodelle auch in Form von Schriftzeichen. Die Originaldatei bleibt für Werkzeuge zugänglich.

</details>

## Sicherheit

Die Berechtigungen eines Agenten legen fest, welche Werkzeuge er **sieht** und aufrufen kann. Für jedes Werkzeug lassen sich die zulässigen Argumentwerte einschränken. Ein Rechercheagent kann beispielsweise Zugriff auf die Suche erhalten, während ein Berichtsagent nur ins Arbeitsverzeichnis schreiben darf. Liegt ein Argument außerhalb der zulässigen Werte, weist Intergentum den Aufruf ab, bevor das Werkzeug startet.

Zur Codeausführung stehen Sandboxes für **Typhon**, eine eingeschränkte Variante von Python, bereit. Mit **TyphonLight** kann ein Agent rechnen und Text verarbeiten. **TyphonHeavy** bietet zusätzlich Zugriff auf freigegebene Dateien und Bibliotheken. Für Befehle und Pipelines gibt es die virtuelle Shell **SafeShell** mit eigenen Befehlsimplementierungen.

![Sandboxes, Werkzeugberechtigungen und Acts für den Zugriff auf externe Ressourcen](assets/security-en.svg)

Der Zugriff auf die Außenwelt läuft über *Acts*. Dateizugriffe, Netzwerkanfragen, das Starten von Prozessen und selbst das Abfragen der Uhrzeit passieren ein gemeinsames Gateway des Kernels. Über denselben Mechanismus arbeiten Werkzeuge mit virtuellen Laufwerken und lesen Anhänge aus dem Nachrichtenverlauf als Dateien.

## Pausieren, debuggen und zurückspulen

Im Tab **Timeline** können Sie das gesamte System pausieren, einen Haltepunkt setzen, einen Schnappschuss herunterladen oder eine Aufzeichnung starten. Wenn ein Agent ein unerwartetes Ergebnis liefert, verschieben Sie den Regler an die Stelle vor dem Werkzeugaufruf. Auf der Arbeitsfläche sehen Sie, welche Nachrichten der Agent bereits erhalten hatte, was er an das Werkzeug übergeben hat und wann die Antwort einging.

![Zustand der Agenten in einer gespeicherten Aufzeichnung prüfen](assets/rewind.webp)

Bewegen Sie den Regler durch die Aufzeichnung, um das Geschehen im Schwarm zu verfolgen. Mit **Return here** setzen Sie die Arbeit vom ausgewählten Bild aus fort. Intergentum stellt den internen Zustand wieder her. Änderungen außerhalb des Systems bleiben bestehen. Eine bereits versandte Nachricht bleibt zum Beispiel beim Empfänger.

Das Modul `loop_guard` erkennt Wiederholungen bei der Generierung und im Nachrichtenverlauf des Agenten, darunter wiederholte Werkzeugaufrufe mit gleichem Ergebnis. Je nach gewählter Richtlinie kann das Modul den wiederholten Abschnitt entfernen, die Aufmerksamkeit des Agenten mit einem kurzen Text oder einem Katzenbild umlenken, den Schritt neu starten oder den Agenten anhalten.

`idle_guard` überwacht inaktive Agenten. Das Modul prüft, auf wen sie warten und welche Agenten möglicherweise fertig sind, ohne das gemeldet zu haben.

## Module und Einbettung

Intergentum besteht aus einem Mikrokernel und zuschaltbaren Modulen. Die Weboberfläche ist als Modul enthalten und standardmäßig aktiv. Sie können Intergentum auch als Dienst betreiben oder als Python-Bibliothek in eine Anwendung einbetten.

Module ergänzen Werkzeuge, Rollen und Skills, die Unterstützung für Dateiformate, Modellanbindungen und Oberflächenelemente. Mitgelieferte Module komprimieren multimodalen Kontext, erfassen Tokens und Budgets und zeichnen den Zustand auf, damit er wiederhergestellt werden kann. Wählen Sie die Module für Ihre Anwendung aus und ergänzen Sie bei Bedarf eigene.

Sie können Intergentum über die Weboberfläche oder in TOML-Dateien konfigurieren. Lesen Sie für die Ersteinrichtung die Anleitungen unter [`docs_ru/guides`](https://github.com/VBDUnit/intergentum/tree/main/docs_ru/guides) oder bitten Sie Ihren KI-Assistenten darum. Sie zeigen, wie Sie Intergentum ohne grafische Oberfläche starten, die unterstützten Formate ändern, ein Modul mit Werkzeugen erstellen und ungenutzte Module deaktivieren.

Wenn Sie ein eigenes Modul, ein Werkzeug oder eine Agentenrolle benötigen, bitten Sie Ihren Assistenten, die passenden `SKILL.md`-Dateien unter [`.claude/skills`](https://github.com/VBDUnit/intergentum/tree/main/.claude/skills) zu lesen. Dort finden Sie die Entwicklungsrichtlinien für Erweiterungen von Intergentum.

**Eine Intergentum-Instanz kann selbst als Werkzeug dienen.** Sie können zum Beispiel ein Rechercheteam in einer eigenen Instanz zusammenstellen und es wie ein einzelnes Werkzeug aufrufen. Das Team erhält eine Frage und liefert einen Bericht. Die MCP-Integration funktioniert in beide Richtungen. Intergentum kann externe Werkzeuge verwenden und eigene bereitstellen.

[Dokumentation auf Russisch](https://github.com/VBDUnit/intergentum/tree/main/docs_ru) · [Konzept](https://github.com/VBDUnit/intergentum/tree/main/docs_ru/canon/concept) · [Architektur](https://github.com/VBDUnit/intergentum/tree/main/docs_ru/canon/architecture) · [Module](https://github.com/VBDUnit/intergentum/tree/main/modules)

## Urheberschaft und Lizenz von ИНТЕРГЕНТУМ (INTERGENTUM)

Autor des Systems ist Dmitry Moskvin (VBDUnit).

[Artikel über Intergentum auf Habr (auf Russisch)](https://habr.com/ru/articles/1105070/)

Der Code steht unter [Apache 2.0](https://github.com/VBDUnit/intergentum/blob/main/LICENSE), die Dokumentation unter [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
