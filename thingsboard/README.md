# Logika alarmów w ThingsBoard

Port `backend/alerts` (kroki 2–6 potoku, poziomy 0–2 i FAULT) jako **pole obliczeniowe** (calculated
field) ThingsBoard 4.4. Instancja: ThingsBoard Cloud EU, wersja 4.4.1 PE.

| Plik | Co |
| --- | --- |
| `site_level.tbel` | skrypt TBEL pola obliczeniowego, odpowiednik `evaluate` |
| `check_parity.py` | porównuje skrypt z Pythonem na scenariuszach symulatora, bez zmian w ThingsBoard |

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

## TBEL: pułapki znalezione przy porcie

- Przykład w dokumentacji `testScript` nie działa w 4.4.1: okno `TS_ROLLING` nie przyjmuje `limit`, a
  argumenty pojedyncze trafiają do skryptu jako zwykła wartość (`humidity`, a nie `humidity.value`).
- Dzielenie liczb całkowitych daje double, a indeks listy musi być int. Stąd `toInt()` i liczenie środka
  listy pętlą.
- Listy `values` z argumentów TS_ROLLING można tylko czytać bezpośrednio (`rx.values[i]`). Przypisanie
  do zmiennej kończy się błędem „Unsupported value type”.
- Atrybut JSON przychodzi jako mapa. Skrypt obsługuje też postać tekstową (`JSON.parse`).

## Dalsze kroki

1. **Środowisko testowe:** asset „Zapadlisko TEST”, 3 urządzenia testowe, to samo pole obliczeniowe i
   reguły alarmów. Odtworzenie scenariuszy symulatora jako telemetrii i porównanie z Pythonem.
2. **Reguły alarmów** (w 4.4 to pole obliczeniowe typu ALARM na assecie):
   - „Ruch w stronę leja”: WARNING przy `site_level ≥ 1`, MAJOR przy `site_level = 2`, gaśnie przy 0;
   - „Brak danych”: MINOR przy `fault ≥ 1`, gaśnie przy 0.
3. **Powiadomienia:** dla testów tylko w ThingsBoard (dzwonek), dla prawdziwego assetu także e-mail.
4. **Asset „Zapadlisko”** z prawdziwymi węzłami: relacje, `alert_config`, `inactivityTimeout`,
   pole obliczeniowe. Bazy θ₀ dopiero po zamontowaniu węzłów.
