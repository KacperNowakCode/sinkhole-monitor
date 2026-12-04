# sinkhole-monitor

System IoT do wykrywania przechyłu gruntu przy krawędzi zapadliska: czujnik nachylenia na palu, łączność LoRa, brama na Raspberry Pi i platforma ThingsBoard. Platforma zapamiętuje położenie wyjściowe czujnika, filtruje pomiary i zgłasza alarm, gdy czujnik przechyli się względem tego położenia, a także gdy przestanie nadawać.

Projekt zespołowy w ramach przedmiotu *Internet rzeczy dla systemów lokalnych* (AGH). Pełny opis: **Monitorowanie zapadlisk – dokumentacja techniczna** (stan prototypu na 3 grudnia 2026 r.).

## Zakres prototypu

- jeden węzeł pomiarowy: LoPy z akcelerometrem MPU-9250, zasilany z koszyka 2×18650 przez BMS 1S, zamknięty w hermetycznej puszce; w ThingsBoard urządzenie „Wezel 1”,
- stacja bazowa: odbiornik LoPy na Expansion Board podłączony przez USB do Raspberry Pi 3 B+ pełniącego rolę bramy IoT,
- ThingsBoard Cloud (EU, wersja 4.4.1 PE) z normalizacją i wykrywaniem przechyłu, alarmami i pulpitem „Mapa”.

Pierwotnym celem było przewidywanie nowych zapadlisk w rejonie Trzebini i Olkusza. Po konsultacji z prof. Tomaszem Lipeckim (miejsca i czasu nowego zapadliska nie da się przewidzieć) zakres zmieniono na monitorowanie poszerzania się istniejącego leja.

## Architektura

```
MPU-9250 ──I²C──▶ LoPy (węzeł) ──LoRa 868 MHz──▶ LoPy (odbiornik) ──USB 115 200 bd, JSON──▶ Raspberry Pi (brama.py)
                                                                                                   │ MQTT, Gateway API
                                                                                                   ▼
                       użytkownik ◀── pulpit „Mapa”, alarmy ◀── reguły alarmów ◀── pola obliczeniowe ◀── ThingsBoard Cloud
```

| Komponent | Sprzęt / oprogramowanie | Rola |
| --- | --- | --- |
| Węzeł pomiarowy | LoPy (Pycom), MPU-9250, BMS 1S, 2×18650 | pomiar nachylenia, nadawanie LoRa |
| Odbiornik | LoPy na Expansion Board | odbiór LoRa, przekazanie przez USB |
| Brama IoT | Raspberry Pi 3 B+, Raspberry Pi OS, Python 3 | parsowanie, znacznik czasu, wysyłka MQTT |
| Platforma | ThingsBoard Cloud EU, wersja 4.4.1 PE | przechowywanie danych, logika alarmów, wizualizacja |
| Wzorzec logiki | Python 3.11+, numpy, PyYAML | implementacja referencyjna i testy |

Znacznik czasu nadaje Raspberry Pi w chwili odbioru, bo węzeł nie ma zegara synchronizowanego z siecią.

### Połączenia węzła

| Od | Do (LoPy) |
| --- | --- |
| MPU-9250 VCC / GND | 3V3 / GND |
| MPU-9250 SDA / SCL | P9 / P10 (I²C, adres 0x68) |
| BMS P+ / P− | VIN / GND |
| ogniwa 2×18650 (równolegle) | BMS B+ / B− |

Odbiornik łączy się kablem USB z Raspberry Pi zasilanym z sieci (5 V, 2,5 A).

## Struktura repozytorium

| Ścieżka | Zawartość |
| --- | --- |
| `backend/alerts/` | wzorzec logiki alarmów w Pythonie (normalizacja, filtry, poziomy, histereza); parametry w `config.yaml` |
| `thingsboard/` | logika w ThingsBoard: skrypty pól obliczeniowych (`*.tbel`), `configure.py` (wdrożenie), `check_parity.py`, `replay.py` |
| `deploy/rpi/` | przygotowanie Raspberry Pi: `setup.sh` i lista kontrolna |
| `tests/alerts/` | testy pytest logiki alarmów |
| `tools/simulate_alerts/` | symulator scenariuszy do testowania logiki |
| `docs/` | wstępna specyfikacja formatu danych |

Program bramy `backend/gateway/brama.py` jest na gałęzi `gateway-thingsboard`. Firmware węzła i odbiornika (MicroPython, Pycom) nie jest jeszcze w repozytorium.

## Uruchomienie

1. **ThingsBoard.** Założyć konto w ThingsBoard Cloud (EU), utworzyć urządzenie-bramę z opcją „Is gateway” i skopiować jego token (`TB_TOKEN`).
2. **Węzeł i odbiornik.** Zmontować węzeł według tabeli połączeń i odbiornik (LoPy na Expansion Board), wgrać firmware.
3. **Montaż.** Wbić pal przy krawędzi leja (w terenie 1,2–1,5 m, poniżej strefy przemarzania; pierwszy pal 0,5–1 głębokości leja od krawędzi, nie bliżej niż 2 m) i przykręcić węzeł sztywno do pala.
4. **Raspberry Pi.** Wgrać Raspberry Pi OS Lite (64-bit) z włączonym SSH, a potem:

   ```bash
   git clone https://github.com/KacperNowakCode/sinkhole-monitor.git
   cd sinkhole-monitor
   bash deploy/rpi/setup.sh
   ```

   Skrypt instaluje pakiety, dodaje użytkownika do grupy `dialout`, włącza SSH i NTP oraz tworzy `.venv`. Szczegóły: `deploy/rpi/README.md`.
5. **Brama.** Podłączyć odbiornik przez USB i utworzyć `~/tb.env` (poza repozytorium):

   | Zmienna | Znaczenie | Domyślnie |
   | --- | --- | --- |
   | `TB_TOKEN` | token urządzenia-bramy (wymagany, nie commitować) | – |
   | `TB_HOST` | adres serwera MQTT | `mqtt.eu.thingsboard.cloud` |
   | `TB_PORT` | port odbiornika (`ls /dev/ttyUSB* /dev/ttyACM*`) | `/dev/ttyACM0` |
   | `TB_SIMULATE` | `1` – dane symulowane, `0` – prawdziwy odbiornik | `1` (ustawić `0`) |
   | `TB_NODE` | nazwa urządzenia w ThingsBoard | `Wezel 1` |

   ```bash
   git checkout gateway-thingsboard
   source .venv/bin/activate && pip install pyserial tb-mqtt-client
   set -a && . ~/tb.env && set +a
   python3 backend/gateway/brama.py
   ```

   Po pierwszych danych w ThingsBoard pojawi się urządzenie „Wezel 1”.
6. **Logika alarmów.** Na komputerze z Pythonem 3.11+ (urządzenie „Wezel 1” musi już istnieć):

   ```bash
   pip install -r backend/alerts/requirements.txt
   export THINGSBOARD_URL=https://eu.thingsboard.cloud
   export THINGSBOARD_API_KEY=<klucz API>     # profil użytkownika → API keys, administrator tenanta
   python -m thingsboard.configure --site prod --dry-run   # podgląd zmian
   python -m thingsboard.configure --site prod             # asset, pola, reguły alarmów
   ```

   Skrypt jest idempotentny: zakłada asset „Zapadlisko”, relację z „Wezel 1”, atrybuty, oba pola obliczeniowe i obie reguły alarmów.
7. **Normalizacja.** Gdy wskazania czujnika się ustabilizują (ok. 20 min po montażu):

   ```bash
   python -m thingsboard.configure --site prod --renormalize
   ```

   Koniec normalizacji sygnalizuje telemetria `normalized = 1` na assecie „Zapadlisko”.
8. **Sprawdzenie.** Przechylić czujnik o kilka stopni: po ok. 1 min pojawi się alarm „Przechył czujnika”. Po odłączeniu zasilania węzła, po 15 min – alarm „Brak danych z czujnika”.

## Logika wykrywania przechyłu

Logika działa w ThingsBoard jako dwa pola obliczeniowe (TBEL) i dwie reguły alarmów na assecie „Zapadlisko”:

1. **Normalizacja.** Od chwili `baseline_since` zbiera 10 pomiarów i zapisuje ich medianę jako położenie wyjściowe θ₀.
2. **Zmiana kąta.** Δθ = θ − θ₀ w obu osiach, liczona przez ±180°.
3. **Filtracja.** Mediana krocząca z 5 pomiarów, potem EWMA (α = 0,3).
4. **Przechył.** d = √(Δθx² + Δθy²), w dowolnym kierunku.
5. **Alarm „Przechył czujnika” (WARNING).** Gdy d > 0,5° przez 3 kolejne pomiary; gaśnie poniżej 0,35°.
6. **Alarm „Brak danych z czujnika” (MINOR).** Gdy urządzenie nie nadaje dłużej niż 15 min.

| Parametr (`backend/alerts/config.yaml`) | Wartość |
| --- | --- |
| `baseline_n` | 10 |
| `median_window` | 5 |
| `ewma_alpha` | 0,3 |
| `angle_threshold_deg` | 0,5° |
| `confirm_count` | 3 |
| `hysteresis_ratio` | 0,7 |

## Testy

```bash
pip install -r backend/alerts/requirements-dev.txt
pytest tests/alerts                                   # testy logiki
python -m tools.simulate_alerts.run                   # scenariusze symulatora
python -m thingsboard.check_parity                    # zgodność TBEL z Pythonem
```

## Zespół

| Osoba | Rola |
| --- | --- |
| Wiktor Banek | kierownik projektu |
| Oskar Jasiak | węzeł: czujnik |
| Daniel Kubiela | węzeł: łączność i zasilanie |
| Norbert Bochenek | backend: brama |
| Kacper Nowak | backend: logika alarmów |
| Bartosz Śnieg | frontend i mechanika |

Prowadzący: Katarzyna Kosek-Szott, Lucjan Janowski, Sławomir Ziętek, Krzysztof Grochot.

## Licencja

MIT, zob. [LICENSE](LICENSE).
