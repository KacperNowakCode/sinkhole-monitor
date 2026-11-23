# sinkhole-monitor

System IoT do monitorowania poszerzania się zapadliska. Węzły LoPy (MicroPython) z czujnikiem nachylenia MPU-9250 i temperatury MCP9808 wysyłają pomiary przez LoRa do odbiornika LoPy podłączonego do Raspberry Pi 3 B+. Serwer na RPi zapisuje dane, filtruje je i generuje alarmy.

Prototyp: **jeden czujnik** (LoPy + MPU-9250, w ThingsBoard urządzenie „Wezel 1”, telemetria `pitch`/`roll`) → LoPy-odbiornik → Raspberry Pi → ThingsBoard. Firmware jest zamknięty, format danych się nie zmieni. Logika działa w ThingsBoard (`thingsboard/`, pola obliczeniowe); `backend/alerts` jest wzorcem w Pythonie i obsługuje też docelowy układ (node 1 i node 2 przy leju, węzeł referencyjny daleko od leja).

## Mój zakres (Kacper)
Logika filtrowania i alarmów w `backend/alerts/`. Inne części (firmware, odbiornik, baza, panel) robią inne osoby. Nie modyfikuj plików poza `backend/alerts/` i `tests/alerts/` bez pytania.

## Zasady kodu
- Python 3.11+, typowanie (type hints) we wszystkich funkcjach publicznych
- Moduł logiki jest czysty: bez I/O, bez bazy, bez sieci. Wejście: lista pomiarów (dict), wyjście: poziom alarmu per węzeł. Integracja z backendem należy do Norberta.
- Zależności: tylko standardowa biblioteka + numpy + PyYAML (do `config.yaml`). Nowe zależności tylko po zapytaniu.
- Progi i parametry w pliku `backend/alerts/config.yaml`, nigdy wpisane na sztywno w kodzie
- Nazwy w kodzie po angielsku, komentarze mogą być po polsku
- Testy: pytest w `tests/alerts/`. Uruchom `pytest tests/alerts` po każdej zmianie logiki

## Format pomiaru (wstępny, do potwierdzenia z Norbertem)
`node_id: str, ts: int (unix s), theta_x: float (°), theta_y: float (°), temp_mcp: float (°C), temp_mpu: float | None, n_samples: int`
Konfiguracja węzła (nie w pomiarze): `is_reference: bool`, `alpha_deg: float` (odchył osi X od kierunku do leja).

## Potok przetwarzania (kolejność)
1. Kompensacja temperatury: błąd = a + b·T + c·T² per oś per węzeł (współczynniki z kalibracji; na razie domyślnie 0)
2. Zmiana od bazy: Δθ = θ − θ₀, gdzie θ₀ to mediana z pierwszych N pomiarów
3. Mediana krocząca (okno 5), potem EWMA (α z config)
4. Odjęcie referencji: Δθ_kor = Δθ_node − Δθ_ref
5. Rzut na kierunek leja: d = Δθx·cos(α) + Δθy·sin(α); m = √(Δθx² + Δθy²)
6. „W stronę leja” gdy d > próg i d/m > 0.7
7. Później: tempo z regresji liniowej w oknie czasu, CUSUM (tylko gałąź g⁺)

## Poziomy alarmu
- 0 normalny; 1 uwaga: jeden węzeł przekracza próg przez 3 kolejne pomiary
- 2 ostrzeżenie: poziom 1 na node 1 i node 2, referencja spokojna
- 3 alarm: poziom 2 + tempo powyżej progu V (później)
- osobny stan `FAULT`: brak danych > 3 interwały, bez alarmu geotechnicznego
- Histereza: alarm gaśnie poniżej 70% progu

## Git
- Nie pushuj do `main`. Praca na branchu `feature/alerts-*`, zmiany przez PR
- Commity małe, opis po angielsku w trybie rozkazującym