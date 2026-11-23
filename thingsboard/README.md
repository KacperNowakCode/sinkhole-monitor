# Logika alarmów w ThingsBoard

Port `backend/alerts` (kroki 2–6 potoku, poziomy 0–2 i FAULT) jako **pole obliczeniowe** (calculated
field) ThingsBoard 4.4. Instancja: ThingsBoard Cloud EU, wersja 4.4.1 PE.

| Plik | Co |
| --- | --- |
| `site_level.tbel` | skrypt TBEL pola obliczeniowego, odpowiednik `evaluate` |
| `check_parity.py` | porównuje skrypt z Pythonem na scenariuszach symulatora, bez zmian w ThingsBoard |
| `configure.py` | zakłada asset, relacje, atrybuty, pole obliczeniowe i reguły alarmów (idempotentny) |
| `replay.py` | odtwarza scenariusze jako telemetrię środowiska testowego i porównuje z Pythonem |
| `tbclient.py` | minimalny klient REST (adres i klucz ze zmiennych środowiskowych) |

Wszystkie narzędzia czytają `THINGSBOARD_URL` i `THINGSBOARD_API_KEY` ze zmiennych środowiskowych.

## Jak to działa

Jedno pole obliczeniowe typu SCRIPT na assecie „Zapadlisko” widzi wszystkie trzy węzły naraz, tak jak
`evaluate`. Przelicza się przy każdym nowym pomiarze dowolnego węzła i przy zmianie `active`.

### Argumenty (10)

| Argument | Typ | Źródło |
| --- | --- | --- |
| `n1_x`, `n1_y` | TS_ROLLING, ostatnie 40 | Wezel 1: `pitch`, `roll` (**mapowanie tymczasowe**) |
| `n2_x`, `n2_y` | TS_ROLLING, ostatnie 40 | Wezel 2: `pitch`, `roll` |
| `ref_x`, `ref_y` | TS_ROLLING, ostatnie 40 | Wezel 3 (referencja): `pitch`, `roll` |
| `n1_active`, `n2_active`, `ref_active` | ATTRIBUTE (serwerowy) | `active` każdego węzła, domyślnie `true` |
| `alert_config` | ATTRIBUTE (serwerowy, JSON) | asset „Zapadlisko” |

Mapowanie osi (która telemetria to θx, a która θy) jest zapisane w argumentach pola, a nie w skrypcie.
Zmiana mapowania nie wymaga więc zmiany skryptu.

### `alert_config` (atrybut serwerowy assetu)

```json
{
  "median_window": 5, "ewma_alpha": 0.3, "angle_threshold_deg": 0.5,
  "confirm_count": 3, "direction_ratio": 0.7,
  "mapping_status": "tymczasowe: pitch→θx, roll→θy, ref = Wezel 3",
  "nodes": {
    "n1":  {"alpha_deg": 0.0, "baseline_x": null, "baseline_y": null},
    "n2":  {"alpha_deg": 0.0, "baseline_x": null, "baseline_y": null},
    "ref": {"alpha_deg": 0.0, "baseline_x": null, "baseline_y": null}
  }
}
```

Parametry odpowiadają `backend/alerts/config.yaml`. `baseline_x/y` to baza θ₀. Ustawia się ją raz,
po montażu, z pierwszych spokojnych pomiarów. Węzeł bez bazy ma poziom 0, tak jak w Pythonie przed
zebraniem N pomiarów.

### Wynik (telemetria assetu)

| Klucz | Znaczenie |
| --- | --- |
| `level_n1`, `level_n2`, `level_ref` | −1 = FAULT, 0–2 = poziom alarmu |
| `site_level` | 0–2, najwyższy poziom na assecie |
| `fault` | liczba węzłów w FAULT |
| `d_n1`, `d_n2` | zmiana w stronę leja po filtrach i odjęciu referencji [°] |

FAULT wynika z atrybutu `active`, który ThingsBoard ustawia na `false` po czasie `inactivityTimeout`
(atrybut serwerowy węzła, ustawiany na 3 interwały pomiaru). Brak danych z referencji oznacza FAULT na
wszystkich węzłach.

### Różnice względem Pythona

- **EWMA** liczona jest od początku okna 40 pomiarów, a nie od początku historii. Wpływ na wynik przy
  α = 0.3 to rzędu 1e-6 (0.7^~35).
- **Baza θ₀** pochodzi z atrybutu, a nie z pierwszych N pomiarów w historii.

`check_parity.py` sprawdza, że te różnice nie zmieniają poziomów. Wynik dla 10 scenariuszy po 14 h, przy
porównaniu każdego pomiaru: 1580 chwil, **0 różnic**. Celowo zepsuty warunek d/m daje 27 różnic na
scenariuszu `diagonal`, więc porównanie wykrywa błędy.

## Sprawdzenie zgodności

```bash
export THINGSBOARD_URL=https://eu.thingsboard.cloud THINGSBOARD_API_KEY=<klucz>
python -m thingsboard.check_parity                     # wszystkie scenariusze, co 3. pomiar
python -m thingsboard.check_parity --scenario both-tilt --stride 1
```

Skrypt korzysta z `/api/calculatedField/testScript` (wymaga konta TENANT_ADMIN). Ten endpoint wykonuje
TBEL na serwerze i niczego nie zapisuje.

## Konfiguracja w ThingsBoard

```bash
python -m thingsboard.configure --site test --dry-run   # pokaż, co zostanie zapisane
python -m thingsboard.configure --site test             # środowisko testowe
python -m thingsboard.configure --site prod             # prawdziwe węzły Wezel 1–3
```

Skrypt zakłada na assecie zapadliska:
- pole obliczeniowe **„Poziom alarmu zapadliska”** (SCRIPT, `site_level.tbel`). Wynik zapisuje z
  `processCfs`, żeby uruchamiał reguły alarmów;
- regułę alarmu **„Ruch w stronę leja”**: WARNING przy `site_level ≥ 1`, MAJOR przy `site_level = 2`,
  gaśnie przy `site_level < 1`;
- regułę alarmu **„Brak danych z węzła”**: MINOR, gdy którykolwiek węzeł ma `active = false`, gaśnie,
  gdy wszystkie są aktywne. Reguła czyta `active` bezpośrednio, a nie `fault` z pola poziomów (patrz niżej).

**Ważne:** ThingsBoard nie uruchamia pola obliczeniowego, gdy argument TS_ROLLING nie ma żadnej
wartości w oknie czasu („Required arguments are missing”). Dlatego:
- okno argumentów to 30 dni, żeby węzeł milczący przez kilka dni nie blokował obliczeń dla pozostałych;
- alarm „Brak danych z węzła” nie zależy od pola poziomów, bo to pole nie liczy się właśnie wtedy, gdy
  węzły milczą;
- pole poziomów zacznie działać dopiero, gdy **wszystkie trzy** węzły wyślą `pitch`/`roll`.

Na prawdziwych węzłach zapisuje tylko `inactivityTimeout` (3 interwały). Profili, telemetrii ani
atrybutu `level` nie zmienia. Istniejące bazy θ₀ i `alpha_deg` w `alert_config` są zachowywane.

**Środowisko testowe** ma węzły jako assety „TEST Wezel 1–3” (typ „Wezel TEST”), a nie urządzenia,
bo plan ThingsBoard ma limit 5 urządzeń i wszystkie są zajęte. Pole obliczeniowe czyta telemetrię
assetów tak samo jak urządzeń. Assety nie mają stanu aktywności, więc `active` ustawia się ręcznie, co
pozwala testować FAULT.

**Powiadomienia:** domyślne reguły tenanta „New alarm” i „Alarm update” wysyłają każdy alarm do
dzwonka w ThingsBoard (administratorzy tenanta). Dla prawdziwego assetu trzeba dodać e-mail.

## Test na środowisku testowym

```bash
python -m thingsboard.replay                 # wszystkie scenariusze poza dropout, paczki co 30 min
python -m thingsboard.replay --fault-test    # FAULT i alarm „Brak danych z węzła”
```

`replay.py` przed każdym scenariuszem czyści telemetrię węzłów testowych i zapisuje pole obliczeniowe
ponownie, żeby wyzerować jego stan. Wynik pola ma znacznik czasu obliczenia, a nie pomiaru, dlatego
narzędzie czeka, aż wynik przestanie się zmieniać.

**Wyniki (22.11.2026):**
- 9 scenariuszy po 14 h (bez `dropout`), 252 punkty kontrolne: **0 różnic** względem Pythona;
- alarm „Ruch w stronę leja”: WARNING w `slow-tilt`, MAJOR w `both-tilt`, fałszywy WARNING w
  `temperature-uneven` (brak kompensacji temperatury), brak w pozostałych;
- `--fault-test`: FAULT n2, FAULT wszystkich przy braku referencji i powrót do normy; alarm
  „Brak danych z węzła” podniesiony i wygaszony.

W `temperature-uneven` alarm raz zgasł i zapalił się ponownie wewnątrz jednej paczki: dane n1 doszły
przed danymi referencji, więc wspólny dryf nie został chwilowo odjęty. Przy prawdziwych węzłach
opóźnienie to najwyżej jeden interwał, ale ten sam mechanizm może w pobliżu progu powodować miganie
alarmu. To argument za histerezą (gaśnięcie poniżej 70% progu).

## TBEL: pułapki znalezione przy porcie

- Przykład w dokumentacji `testScript` nie działa w 4.4.1: okno `TS_ROLLING` nie przyjmuje `limit`, a
  argumenty pojedyncze trafiają do skryptu jako zwykła wartość (`humidity`, a nie `humidity.value`).
- Dzielenie liczb całkowitych daje double, a indeks listy musi być int. Stąd `toInt()` i liczenie środka
  listy pętlą.
- Listy `values` z argumentów TS_ROLLING można tylko czytać bezpośrednio (`rx.values[i]`). Przypisanie
  do zmiennej kończy się błędem „Unsupported value type”.
- Atrybut JSON przychodzi jako mapa. Skrypt obsługuje też postać tekstową (`JSON.parse`).
- Reguły alarmów (typ ALARM) zapisuje się przez `/api/calculatedField` albo `/api/alarm/rule`, ale
  listuje tylko przez `/api/alarm/rules/{entityType}/{entityId}`. Nie ma ich na liście pól obliczeniowych.

## Stan prawdziwego assetu „Zapadlisko” (22.11.2026)

Skonfigurowany przez `configure --site prod`: relacje do Wezel 1–3, `alert_config` (bazy θ₀ puste),
`inactivityTimeout` = 15 min na węzłach (wcześniej nieustawiony, czyli domyślny), pole poziomów i obie
reguły alarmów. Atrybuty `level` węzłów, ich profile i telemetria są nietknięte.

- Aktywny alarm **„Brak danych z węzła”**: zgodnie z rzeczywistością, węzły nie nadają od 17.11.
- Pole poziomów czeka na dane: Wezel 2 i 3 nigdy nie wysłały `pitch`/`roll`.

Wycofanie: usunąć asset „Zapadlisko” (razem z nim znikają relacje, pole obliczeniowe i reguły alarmów)
oraz atrybut `inactivityTimeout` z Wezel 1–3.

## Dalsze kroki

1. **Potwierdzenie mapowania osi** (`AXIS_KEYS` w `configure.py`) i `alpha_deg` każdego węzła.
2. **Wysyłanie `pitch`/`roll` ze wszystkich węzłów** (firmware).
3. **Bazy θ₀** (`baseline_x/y` w `alert_config`) po zamontowaniu węzłów, z pierwszych spokojnych pomiarów.
4. **Histereza:** alarm gaśnie dopiero poniżej 70% progu (patrz miganie w `temperature-uneven`).
5. **E-mail** przy alarmach prawdziwego assetu.
