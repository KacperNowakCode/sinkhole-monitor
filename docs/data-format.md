# Format danych: węzeł → odbiornik → Raspberry Pi → logika alarmów

> **Status: PROJEKT do uzgodnienia** (Kacper + Norbert, potem zespół firmware).
> Nic tu nie jest jeszcze wiążące. Otwarte kwestie są zebrane na końcu.

## Przepływ

```
węzeł LoPy ──LoRa (pakiet binarny)──▶ odbiornik LoPy ──UART/USB (linia tekstu)──▶ RPi
                                                                                 │ dekodowanie + zapis do bazy
                                                                                 ▼
                                                              backend/alerts: evaluate(...) → poziom per węzeł
```

Dokument opisuje trzy warstwy:

1. **Pakiet LoRa.** Propozycja, decyzja należy do osób od firmware.
2. **Linia od odbiornika do RPi.** Propozycja dla Norberta.
3. **Rekord pomiaru na RPi.** Tego potrzebuje logika alarmów i to trzeba uzgodnić najpierw.

---

## 1. Pakiet LoRa (węzeł → odbiornik)

Proponuję zwarty pakiet binarny: 16 bajtów, big-endian (format `>BBHhhhhHH`; na węźle
`ustruct.pack`, na RPi `struct.unpack`).
Krótki pakiet oznacza krótszy czas nadawania, a przy 868 MHz obowiązuje limit duty cycle.

W trybie raw LoRa (`LoRa.LORA`, gniazdo `AF_LORA`/`SOCK_RAW`) w ramce idą dokładnie bajty
podane do `s.send()`. Pycom nie dodaje adresu ani szyfrowania. Dlatego:
- `node_id` musi być w payloadzie;
- odbiornik odbierze każdą ramkę raw LoRa nadaną z tymi samymi ustawieniami radia, więc RPi
  odrzuca pakiety o długości innej niż 16 B albo z nieznanym `version`;
- na forum Pycom zgłaszano limit 64 B na payload w trybie raw, a 16 B mieści się z zapasem.

| Bajty | Pole | Typ | Jednostka / skala | Uwagi |
| --- | --- | --- | --- | --- |
| 0 | `version` | u8 | — | wersja formatu, teraz `1` |
| 1 | `node_id` | u8 | — | numer węzła (1, 2, 3) |
| 2–3 | `seq` | u16 | — | licznik pakietów, przekręca się po 65535 |
| 4–5 | `theta_x` | i16 | 0.001° | zakres ±32.767°, po uśrednieniu `n_samples` próbek |
| 6–7 | `theta_y` | i16 | 0.001° | jw. |
| 8–9 | `temp_mcp` | i16 | 0.01 °C | MCP9808 |
| 10–11 | `temp_mpu` | i16 | 0.01 °C | MPU-9250, `0x7FFF` = brak |
| 12–13 | `n_samples` | u16 | — | ile próbek uśredniono |
| 14–15 | `battery_mv` | u16 | mV | niepotrzebne do alarmów, przydatne do diagnozy FAULT |

**Węzeł nie wysyła znacznika czasu.** RTC LoPy trzeba ustawić przez `rtc.init()` albo
`rtc.ntp_sync()`, a NTP wymaga sieci, której w terenie nie ma. Na forum Pycom zgłaszano
też gubienie czasu przy deep sleep. Dlatego czas nadaje RPi w chwili odbioru, a `seq`
pozwala wykryć zgubione pakiety.

Przykład: node 1, seq 42, θx = 0.125°, θy = −0.040°, 18.25 °C / 19.50 °C, 64 próbki, 3712 mV:

```
01 01 00 2A 00 7D FF D8 07 21 07 9E 00 40 0E 80
```

---

## 2. Odbiornik → RPi

Odbiornik niczego nie dekoduje. Każdy pakiet wypisuje przez `print()` jako jedną linię
tekstu z surowym payloadem w hex oraz parametrami radia z `lora.stats()`:

```
RX 0101002A007DFFD80721079E00400E80 rssi=-97 snr=7.5
```

Wtedy dekodowanie jest w jednym miejscu (Python na RPi), a zmiana formatu pakietu
nie wymaga wgrywania nowego kodu na odbiornik.

Port USB na Expansion Board to UART0 (115200 baud), czyli ten sam kanał, na którym działa
REPL. Na tym porcie pojawią się też komunikaty startowe, błędy i znak zachęty `>>>`, dlatego
RPi czyta tylko linie zaczynające się od `RX ` i nic na ten port nie wysyła
(np. Ctrl-C przerwałby skrypt odbiornika).

---

## 3. Rekord pomiaru na RPi (wejście logiki alarmów)

Po dekodowaniu RPi zapisuje i przekazuje do `backend/alerts` rekordy w postaci `dict`:

| Pole | Typ | Jednostka | Opis |
| --- | --- | --- | --- |
| `node_id` | `str` | — | np. `"n1"`; mapowanie u8 → str w konfiguracji węzłów |
| `ts` | `int` | unix s (UTC) | czas **odbioru** na RPi |
| `theta_x` | `float` | ° | już przeskalowane (`raw / 1000`) |
| `theta_y` | `float` | ° | jw. |
| `temp_mcp` | `float` | °C | |
| `temp_mpu` | `float \| None` | °C | `None` gdy `0x7FFF` |
| `n_samples` | `int` | — | |

Pola dodatkowe (`seq`, `battery_mv`, `rssi`, `snr`) mogą być w bazie. Logika alarmów
ich nie używa i ignoruje nieznane klucze.

```python
{"node_id": "n1", "ts": 1760900000, "theta_x": 0.125, "theta_y": -0.04,
 "temp_mcp": 18.25, "temp_mpu": 19.5, "n_samples": 64}
```

### Konwencja osi (krytyczne dla kierunku „w stronę leja”)

- MPU-9250 podaje przyspieszenia w osiach X/Y/Z, a nie kąty. `theta_x`/`theta_y` liczy
  firmware węzła, więc znak zależy od jego wzoru. Ustalamy konwencję:
  `theta_x` > 0 oznacza, że czujnik pochyla się w stronę dodatniej osi X płytki. Tak samo dla Y.
- `alpha_deg` to kąt od osi X węzła do kierunku *ku lejowi*, mierzony przeciwnie
  do ruchu wskazówek zegara, patrząc z góry.
- Logika liczy `d = Δθx·cos(α) + Δθy·sin(α)`. Przy złym znaku albo złym `α` przechył ku
  lejowi wyjdzie jako ruch w przeciwną stronę i alarm się nie włączy. **Trzeba to
  sprawdzić fizycznie przy montażu**, np. lekko przechylając węzeł w stronę leja.

### Konfiguracja węzła (nie w pomiarze, trzymana na RPi)

| Pole | Typ | Opis |
| --- | --- | --- |
| `node_id` | `str` | jak w rekordzie |
| `radio_id` | `int` | `node_id` z pakietu LoRa (u8) |
| `is_reference` | `bool` | węzeł referencyjny, z dala od leja |
| `alpha_deg` | `float` | patrz konwencja osi |

### Wywołanie logiki i wynik

Planowany interfejs, jeszcze niezaimplementowany:

```python
evaluate(measurements: list[dict], nodes: list[NodeConfig], config: AlertConfig, now: int)
    -> dict[str, AlertLevel]          # np. {"n1": CAUTION, "n2": NORMAL, "n3": NORMAL}
```

- `measurements`: wszystkie węzły razem, kolejność dowolna. Ponieważ baza θ₀ to mediana
  z **pierwszych N pomiarów**, RPi musi przekazać historię od instalacji węzła.
  W prototypie to ok. 288 rekordów/dobę/węzeł przy interwale 5 min, więc nie ma problemu.
- `now`: bieżący czas unix s, potrzebny do wykrycia `FAULT` (brak danych > 3 interwały).
- `AlertLevel`: `NORMAL` (0), `CAUTION` (1), `WARNING` (2), `FAULT`.

---

## Otwarte kwestie na spotkanie

1. **Interwał pomiaru.** Proponuję 300 s. Od niego zależy próg `FAULT` (3 interwały = 15 min).
2. **Ponowny montaż lub przesunięcie węzła.** Bazę θ₀ trzeba wtedy wyznaczyć od nowa.
   Propozycja: pole `baseline_since: int` w konfiguracji węzła, a RPi przekazuje
   pomiary tylko od tej chwili.
3. **DS18B20 (grunt) i BME280 (pogoda, węzeł ref.).** Czy wchodzą do pakietu `version 1`?
   Alarmy ich na razie nie potrzebują, więc można je dodać później jako `version 2`.
4. **LoRa raw czy LoRaWAN.** Ten projekt zakłada raw LoRa (LoPy ↔ LoPy).
5. **Wynik dla panelu.** Czy panel potrzebuje oprócz poziomu wartości `d` / `m`
   (np. do wykresu)? Wtedy `evaluate` może zwracać rozszerzony wynik.
6. **Strefa czasowa.** W bazie i w `ts` zawsze UTC, a panel przelicza na czas lokalny.
