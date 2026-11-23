# Logika alarmów w ThingsBoard

Prototyp ma **jeden czujnik**: LoPy z akcelerometrem → LoPy-odbiornik → Raspberry Pi → ThingsBoard
(urządzenie „Wezel 1”). Logika z `backend/alerts` (normalizacja, filtry, potwierdzenie, histereza,
FAULT) działa w ThingsBoard 4.4 jako **pola obliczeniowe** i **reguły alarmów**. Bez czujnika
referencyjnego nie ma odejmowania zmian wspólnych dla terenu ani poziomu 2.
Instancja: ThingsBoard Cloud EU, wersja 4.4.1 PE.

## Od włączenia sprzętu

1. **Normalizacja.** Czujnik wysyła `pitch` i `roll`. Pole „Normalizacja węzłów” bierze 10 pierwszych
   pomiarów od chwili `baseline_since` i zapisuje ich medianę jako położenie wyjściowe (atrybut
   `baselines`). Przy obecnym interwale (~14 s) trwa to około 2.5 minuty; w tym czasie poziom = 0.
2. **Wykrywanie.** Pole „Poziom alarmu zapadliska” przy każdym pomiarze liczy zmianę nachylenia od
   położenia wyjściowego, odfiltrowuje szum i pojedyncze skoki (mediana 5, EWMA). Przechył w dowolnym
   kierunku powyżej 0.5° przez 3 kolejne pomiary daje poziom 1; trzyma się, dopóki zmiana nie spadnie
   poniżej 70% progu (histereza).
3. **Alarmy** (pod dzwonkiem w ThingsBoard, przez domyślne reguły powiadomień tenanta):
   - **„Przechył czujnika”** (WARNING): poziom 1, gaśnie przy powrocie do 0;
   - **„Brak danych z czujnika”** (MINOR): czujnik nie nadaje dłużej niż `inactivityTimeout` (15 min).

**Po przestawieniu czujnika:** `python -m thingsboard.configure --site prod --renormalize` — położenie
wyjściowe liczy się od nowa z 10 pierwszych pomiarów od tej chwili.

```
pitch, roll ──▶ „Normalizacja węzłów” ──▶ baselines
           └──▶ „Poziom alarmu zapadliska” ◀──┘ ──▶ site_level ──▶ alarm „Przechył czujnika”
active ─────────────────────────────────────────────────────────▶ alarm „Brak danych z czujnika”
```

## Pliki i polecenia

| Plik | Co |
| --- | --- |
| `common.tbel` | funkcje wspólne skryptów (mediana, kąty przez zero, łączenie osi) |
| `baseline.tbel` | pole „Normalizacja węzłów” |
| `site_level.tbel` | pole „Poziom alarmu zapadliska” (odpowiednik `evaluate` dla jednego czujnika) |
| `configure.py` | zakłada asset, relację, atrybuty, pola i reguły alarmów (idempotentny, `--dry-run`) |
| `check_parity.py` | porównuje skrypty z Pythonem przez `testScript`, nic nie zapisuje |
| `replay.py` | test end-to-end: scenariusze symulatora jako telemetria czujnika testowego |
| `tbclient.py` | minimalny klient REST, ponawia zapytania po HTTP 429 |

```bash
export THINGSBOARD_URL=https://eu.thingsboard.cloud THINGSBOARD_API_KEY=<klucz>
python -m thingsboard.configure --site prod --dry-run   # pokaż, co zostanie zapisane
python -m thingsboard.configure --site prod             # wdrożenie / aktualizacja
python -m thingsboard.configure --site prod --renormalize
python -m thingsboard.check_parity                      # TBEL == Python
python -m thingsboard.replay                            # test na „Zapadlisko TEST”
python -m thingsboard.replay --fault-test
```

TBEL nie ma importów, więc narzędzia doklejają `common.tbel` na początek każdego skryptu.
Plan ogranicza liczbę zapytań REST (HTTP 429): `check_parity` i `replay` uruchamiać po kolei.

## Konfiguracja

Oba pola mają argumenty `n1_x`, `n1_y` (TS_ROLLING `pitch`, `roll`; ostatnie 288 pomiarów z 30 dni),
`alert_config` i `baselines` (atrybuty serwerowe assetu). Pole poziomów ma też `n1_active`.

`alert_config` (parametry z `backend/alerts/config.yaml`; `configure.py` zachowuje `baseline_since`):

```json
{
  "baseline_n": 10, "median_window": 5, "ewma_alpha": 0.3, "angle_threshold_deg": 0.5,
  "confirm_count": 3, "direction_ratio": 0.7, "hysteresis_ratio": 0.7,
  "axes": "θx = pitch, θy = roll",
  "nodes": {"n1": {"alpha_deg": null, "baseline_since": 1795384515000}}
}
```

`alpha_deg: null` oznacza alarm przy przechyle w dowolnym kierunku. Liczba (kąt od osi θx do kierunku
ku lejowi) przełącza na alarm tylko dla ruchu w stronę leja.

Wynik pola poziomów (telemetria assetu): `level_n1` (−1 = FAULT, 0, 1), `site_level` (0–1), `fault`
(0/1), `normalized` (0 w trakcie normalizacji), `d_n1` (przechył po filtrach [°]).

## Ograniczenia

- **Brak kompensacji temperatury.** Bez czujnika referencyjnego dobowe zmiany temperatury przechodzą
  wprost na kąt (MPU-9250: do ok. 0.09°/°C). W symulatorze cykl ±8 °C daje fałszywy alarm przez kilka
  godzin (`temperature`). Obecny firmware nie wysyła temperatury, więc kompensacja nie jest możliwa;
  pozostaje dobór progu na prawdziwych danych.
- **Pole liczy się tylko, gdy w oknie 30 dni są jakieś `pitch`/`roll`** („Required arguments are
  missing”). Alarm „Brak danych z czujnika” od tego nie zależy.
- **Okno 288 pomiarów** (~70 min przy interwale ~14 s): histereza „pamięta” wejście w alarm tylko
  w obrębie okna. Normalizacja liczona jest z okna: jeśli pole powstanie po więcej niż 288 pomiarach od
  `baseline_since`, bazą będą najstarsze pomiary w oknie.
- **Kąty przez zero:** zmiany i baza liczone w (−180°, 180°], więc `roll` przy ±180° nie daje skoków o 360°.
- **`inactivityTimeout` = 15 min** (3 × 300 s z `config.yaml`). Przy interwale ~14 s można go skrócić
  (`configure --inactivity-s`), ale firmware gubi część pakietów, więc zbyt krótki da fałszywe FAULT.

## Weryfikacja (22.11.2026)

- **TBEL == Python** (`check_parity`, jeden czujnik): normalizacja (baza po dokładnie 10 pomiarach,
  ponowna normalizacja) i dane czujnika z 12 scenariuszy po 14 h: **0 różnic**. Celowo zepsuty „dowolny
  kierunek” daje 24 różnice na `sideways`, więc porównanie wykrywa błędy.
- **End-to-end w ThingsBoard** (`replay`, asset „Zapadlisko TEST”): bazę liczy ThingsBoard, zgodnie
  z Pythonem; poziomy zgodne w punktach kontrolnych co 30 min; alarm „Przechył czujnika” przy przechyle,
  test FAULT przechodzi. Sprawdzone scenariusze: `slow-tilt`, `calm`, `both-tilt` (0 różnic); pełny
  przebieg wszystkich scenariuszy przerwało zamknięcie sesji.
- Wcześniejsza wersja dla trzech węzłów (referencja, poziom 2) przeszła te same testy; jest w historii
  gita, a w Pythonie (`backend/alerts`) nadal działa obok trybu jednego czujnika.

Środowisko testowe ma czujnik jako asset „TEST Wezel 1”, a nie urządzenie, bo plan ma limit 5 urządzeń
i wszystkie są zajęte. `active` ustawia się ręcznie.

## TBEL: pułapki

- Przykład w dokumentacji `testScript` nie działa w 4.4.1: okno `TS_ROLLING` nie przyjmuje `limit`, a
  argumenty pojedyncze trafiają do skryptu jako zwykła wartość (`humidity`, a nie `humidity.value`).
- Dzielenie liczb całkowitych daje double, a indeks listy musi być int: stąd `toInt()` i środek listy
  liczony pętlą.
- Listy `values` z argumentów TS_ROLLING można tylko czytać bezpośrednio (`rx.values[i]`); przypisanie
  do zmiennej kończy się błędem „Unsupported value type”.
- Atrybut JSON przychodzi jako mapa, a wartość domyślna argumentu jako tekst (`asMap()`).
- Reguły alarmów (typ ALARM) listuje się przez `/api/alarm/rules/{entityType}/{entityId}`; nie ma ich
  na liście pól obliczeniowych.

## Pierwsze uruchomienie z prawdziwym czujnikiem (23.11.2026)

- Od 17:59 Wezel 1 nadaje co ~14 s; alarm „Brak danych z czujnika” zgasł sam.
- Normalizacja z pomiarów 17:59–18:02 (pitch −4.06°, roll −87.61°). O 18:07 czujnik został przestawiony
  (roll −87.6° → +148°) i o 18:08 pojawił się alarm „Przechył czujnika”: system zadziałał poprawnie, choć
  przyczyną był montaż, a nie grunt.
- O 18:34 ponowna normalizacja (`--renormalize`) na nowym położeniu: pitch −5.10°, roll 147.95°;
  poziom 0, alarm wygaszony.
- Szum w spoczynku: pitch ~0.25°, roll ~0.15° (odchylenie std), czyli wyraźnie poniżej progu 0.5°.
- Po montażu `pitch` przez ~20 min powoli dryfował (−6.3° → −5.2°, coraz wolniej): układanie się
  czujnika albo nagrzewanie. Normalizację po przestawieniu najlepiej robić, gdy czujnik się ustabilizuje.

## Stan prawdziwego assetu „Zapadlisko” (23.11.2026, 18:38)

- Podpięte tylko urządzenie **Wezel 1**; Wezel 2 i 3 odpięte (bez sprzętu), ich `inactivityTimeout`
  usunięty, same urządzenia i atrybut `level` nietknięte.
- Normalizacja od 23.11.2026 18:34:09, położenie wyjściowe pitch −5.10°, roll 147.95°.
- Pola: „Normalizacja węzłów”, „Poziom alarmu zapadliska”; reguły: „Przechył czujnika”, „Brak danych
  z czujnika”. Brak aktywnych alarmów.

Wycofanie: usunąć asset „Zapadlisko” (razem z nim znikają relacja, pola i reguły alarmów) oraz atrybut
`inactivityTimeout` z „Wezel 1”.
