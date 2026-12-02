<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Intergentum secure harness

<p align="center"><sub><a href="README.md">English</a> · <a href="README.ru.md">Русский</a> · <a href="README.zh-CN.md">简体中文</a> · <a href="README.es.md">Español</a> · <a href="README.hi.md">हिन्दी</a> · <a href="README.ja.md">日本語</a> · <a href="README.de.md">Deutsch</a> · <a href="README.fr.md">Français</a> · <a href="README.pt-BR.md">Português (Brasil)</a> · <b>Polski</b></sub></p>

**Intergentum to modułowy system do pracy z rojem agentów AI.** Podłącz model i pracuj z agentami we wbudowanym interfejsie webowym albo osadź Intergentum we własnej aplikacji. Do uruchomienia wystarczy biblioteka standardowa Pythona.

**Wersja alfa**

[**Szybki start**](#szybki-start) · [Praca z rojem](#praca-z-rojem) · [Multimodalność](#multimodalność) · [Bezpieczeństwo](#bezpieczeństwo) · [Debugowanie](#pauza-debugowanie-i-przewijanie) · [Integracja](#moduły-i-integracja)

![Tworzenie agentów i przypisywanie im umiejętności na planszy](assets/swarm.webp)

## Szybki start

Do uruchomienia wystarczy **Python 3.11 lub nowszy**. Dodatkowe pakiety nie są potrzebne.

Zainstaluj Intergentum z PyPI i uruchom go w terminalu.

```sh
pip install intergentum
intergentum
```

<details>
<summary><b>Uruchamianie z kodu źródłowego</b></summary>

Pobierz repozytorium.

| Platforma | Uruchamianie z katalogu głównego repozytorium |
|---|---|
| Windows | Kliknij dwukrotnie `launch.bat` |
| macOS | Otwórz `launch.command` |
| Linux | Uruchom `./launch.sh` |

</details>

Interfejs otworzy się w przeglądarce.

1. W panelu **Files and settings** wybierz `inference`. W panelu po prawej podłącz model lokalny lub usługę AI w chmurze.
2. Przeciągaj planszę lewym lub środkowym przyciskiem myszy i zmieniaj powiększenie kółkiem. W panelu **Hello!** kliknij **Create agent** i napisz do nowego agenta na czacie.

Domyślnie pierwszym agentem jest konsjerż. Przyjmuje zadanie i dobiera do niego podagentów o odpowiednich rolach i umiejętnościach.

## Praca z rojem

**Każdy agent na planszy to czat.** Podczas pracy agenta w jego historii pojawiają się wiadomości, wywołania narzędzi i wyniki. Pisz bezpośrednio w polu wiadomości, aby rozmawiać z konsjerżem lub dowolnym z podagentów.

Kiedy agent wywołuje narzędzie lub tworzy podagenta, na planszy pojawia się nowy węzeł. Oddal widok, aby zobaczyć cały zespół. Kliknij węzeł dwukrotnie, aby go przybliżyć i przeczytać rozmowę, obejrzeć obraz lub przejrzeć gotowy dokument.

Intergentum zawiera role i umiejętności do wyszukiwania źródeł, przygotowywania dokumentów oraz pracy z multimediami i modelami 3D. Jeden agent może zebrać materiały do raportu, a drugi złożyć dokument i sprawdzić wygląd stron. Zespół możesz też zbudować samodzielnie. Utwórz agentów, przeciągnij na nich role i umiejętności z palety i połącz tych, którzy mają wymieniać wiadomości.

<details>
<summary><b>Połączenia między agentami i pokoje</b></summary>

Drzewo pokazuje, kto utworzył każdy węzeł. Możesz dodać połączenia umożliwiające wymianę wiadomości. Połączenie nadaje uprawnienie do wywołania `send_message` z określonym odbiorcą. W ramach jednego zadania mogą współistnieć wcześniej zdefiniowany graf i podagenci tworzeni w trakcie pracy.

Zespół możesz umieścić w osobnym pokoju. Z zewnątrz pokój wygląda jak jedno narzędzie z własną historią wiadomości. Wewnątrz działają jego własni agenci i narzędzia. Pokoje można zagnieżdżać.

</details>

## Multimodalność

Jądro pozwala łączyć tekst i dane binarne w jednej wiadomości. Dokument, obraz, dźwięk lub model 3D może pojawić się w historii obok treści zadania. Narzędzia przetwarzają te dane i zwracają wynik na czacie.

![Agent renderuje scenę i otrzymuje obraz radioodbiornika](assets/render.webp)

| Dane | Co można zlecić agentowi |
|---|---|
| Obrazy i animacje | Przycięcie obrazu, sprawdzenie ekspozycji na histogramie lub przygotowanie animacji |
| Dokumenty i arkusze kalkulacyjne | Odczyt PDF, wydobycie danych z XLSX lub skład raportu DOCX albo prezentacji PPTX |
| Archiwa | Sprawdzenie zawartości archiwum ZIP lub RAR i wypakowanie wybranych dokumentów |
| Wideo i dźwięk | Przygotowanie storyboardu z kodami czasowymi, znalezienie wskazanej klatki, wygenerowanie spektrogramu lub wycięcie ciszy |
| 3D i CAD | Zamodelowanie części o podanych wymiarach, sprawdzenie geometrii i renderowanie z kilku stron |

![Spektrogram obu kanałów nagrania stereo](assets/spectrogram.webp)

<details>
<summary><b>Jak dane trafiają do modelu</b></summary>

Jądro dobiera ciąg konwersji do możliwości modelu. Gdy wiadomość zawiera plik STL, moduł 3D może wyrenderować widok części, a moduł obrazów przygotować PNG dla modelu obsługującego obrazy. Dźwięk można przedstawić jako spektrogram, także złożony ze znaków dla modelu tekstowego. Oryginalny plik nadal jest dostępny dla narzędzi.

</details>

## Bezpieczeństwo

Uprawnienia agenta określają, które narzędzia **widzi** i może wywoływać. Dla każdego narzędzia możesz ograniczyć dozwolone wartości argumentów. Na przykład agent badający źródła może mieć dostęp do wyszukiwania, a agent redagujący raport może zapisywać pliki tylko w katalogu roboczym. Gdy argument nie spełnia ograniczeń, Intergentum odrzuca wywołanie przed uruchomieniem narzędzia.

Do wykonywania kodu służą izolowane środowiska dla **Typhona**, ograniczonego podzbioru Pythona. **TyphonLight** umożliwia wykonywanie obliczeń i przetwarzanie tekstu. **TyphonHeavy** zapewnia również dostęp do dozwolonych plików i bibliotek. **SafeShell** to wirtualna powłoka z własnymi implementacjami poleceń, obsługująca również potoki.

![Izolowane środowiska, uprawnienia do narzędzi i akty interakcji z otoczeniem](assets/security-en.svg)

Dostęp do świata zewnętrznego odbywa się przez *akty*. Odczyt pliku, żądanie sieciowe, uruchomienie procesu, a nawet pobranie aktualnego czasu przechodzą przez wspólną bramę jądra. Tą samą drogą narzędzia korzystają z dysków wirtualnych i odczytują załączniki wiadomości jako pliki.

## Pauza, debugowanie i przewijanie

Na karcie **Timeline** możesz wstrzymać cały system, ustawić punkt przerwania, pobrać migawkę lub rozpocząć nagrywanie. Jeśli agent zwróci niespodziewany wynik, przesuń suwak do chwili sprzed wywołania narzędzia. Na planszy widać, jakie wiadomości agent zdążył odebrać, co przekazał narzędziu i kiedy nadeszła odpowiedź.

![Podgląd stanu agentów w zapisanym nagraniu](assets/rewind.webp)

Przesuwaj suwak, aby zobaczyć, co działo się w roju. Aby wznowić pracę od wybranej klatki, kliknij **Return here**. Intergentum odtworzy swój stan wewnętrzny. Zmiany poza systemem pozostają w mocy. Na przykład wysłana wiadomość pozostanie u odbiorcy.

Moduł `loop_guard` wykrywa powtórzenia w generowanych treściach i w historii agenta, w tym powtarzające się wywołania narzędzi z tym samym wynikiem. W zależności od wybranej polityki może usunąć powtarzany fragment, przekierować uwagę agenta krótkim tekstem lub obrazkiem kota, ponowić krok albo zatrzymać agenta.

Moduł `idle_guard` monitoruje bezczynnych agentów. Sprawdza, na kogo czekają i kto mógł ukończyć pracę bez zgłoszenia tego.

## Moduły i integracja

Intergentum składa się z mikrojądra i podłączanych modułów. Interfejs webowy jest dostarczany jako moduł i domyślnie włączony. Intergentum można też uruchomić jako usługę lub osadzić w aplikacji jako bibliotekę Pythona.

Moduły dodają narzędzia, role, umiejętności, obsługę formatów, połączenia z modelami i elementy interfejsu. Dołączone moduły kompresują kontekst multimodalny, śledzą zużycie tokenów i budżety oraz zapisują i odtwarzają stan. Możesz wybrać moduły potrzebne aplikacji i dodać własne.

Intergentum można skonfigurować w interfejsie WWW lub w plikach TOML. Przy pierwszej konfiguracji zajrzyj do poradników w [`docs_ru/guides`](https://github.com/VBDUnit/intergentum/tree/main/docs_ru/guides) lub poproś swojego asystenta AI o ich przeczytanie. Pokazują, jak uruchomić Intergentum bez interfejsu graficznego, zmienić zestaw obsługiwanych formatów, utworzyć moduł z narzędziami i wyłączyć zbędne moduły.

Jeśli potrzebujesz własnego modułu, narzędzia lub roli agenta, poproś asystenta o przeczytanie odpowiednich plików `SKILL.md` w [`.claude/skills`](https://github.com/VBDUnit/intergentum/tree/main/.claude/skills). Opisują one zasady tworzenia rozszerzeń dla Intergentum.

**Instancja Intergentum sama może działać jako narzędzie.** Na przykład możesz zbudować zespół badawczy w osobnej instancji i wywoływać go jako jedno narzędzie, które przyjmuje pytanie i zwraca raport. Integracja MCP działa w obu kierunkach. Intergentum może używać narzędzi zewnętrznych i udostępniać własne.

[Dokumentacja po rosyjsku](https://github.com/VBDUnit/intergentum/tree/main/docs_ru) · [Koncepcja](https://github.com/VBDUnit/intergentum/tree/main/docs_ru/canon/concept) · [Architektura](https://github.com/VBDUnit/intergentum/tree/main/docs_ru/canon/architecture) · [Moduły](https://github.com/VBDUnit/intergentum/tree/main/modules)

## Autorstwo i licencja ИНТЕРГЕНТУМ (INTERGENTUM)

Autorem systemu jest Dmitry Moskvin (VBDUnit).

[Artykuł o Intergentum na Habrze (po rosyjsku)](https://habr.com/ru/articles/1105070/)

Kod jest udostępniany na licencji [Apache 2.0](https://github.com/VBDUnit/intergentum/blob/main/LICENSE), a dokumentacja na licencji [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
