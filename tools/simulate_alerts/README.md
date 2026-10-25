# Symulator logiki alarmów

Generuje sztuczne serie pomiarów trzech węzłów (n1, n2, ref) i przepuszcza je przez
`backend.alerts.evaluate` krok po kroku, tak jakby pomiary przychodziły na żywo co `interval_s`.
Następnie sprawdza, czy poziomy alarmu zgadzają się z oczekiwaniami, i pokazuje wyniki.

```bash
pip install -r tools/simulate_alerts/requirements.txt
python -m tools.simulate_alerts.run                        # wszystkie scenariusze, doba
python -m tools.simulate_alerts.run --scenario slow-tilt --hours 12
python -m tools.simulate_alerts.run --no-plot              # bez matplotlib
```

Uruchamiać z katalogu głównego repo. Wyniki trafiają do `tools/simulate_alerts/output/`:
- tabela w konsoli: PASS/FAIL, najwyższy poziom, czas do pierwszego poziomu 1 i 2;
- `<scenariusz>.csv` z poziomami po każdym pomiarze;
- `<scenariusz>.png`: surowa zmiana kąta w stronę leja i przebieg poziomu alarmu.

Kod wyjścia 1 oznacza, że któryś scenariusz nie spełnił oczekiwań.

## Model sygnału

θ = nachylenie po montażu + zmiana gruntu + dryf temperaturowy + szum (σ = 0.02°)

Dryf temperaturowy to dobowy cykl ±8 °C razy współczynnik węzła [°/°C]. Wartość 0.08°/°C to rząd
wielkości z noty MPU-9250 (zmiana zera ±1.5 mg/°C). Szum jest losowy, ale z ustalonym ziarnem
(`--seed`), więc wyniki są powtarzalne.

## Scenariusze

| Scenariusz | Oczekiwanie |
| --- | --- |
| `calm` | cały czas poziom 0 |
| `slow-tilt` | n1 (0.1°/h ku lejowi) osiąga poziom 1 do 8.5 h, nikt nie osiąga 2 |
| `both-tilt` | n1 i n2 osiągają poziom 2 do 12 h |
| `common-tilt` | ta sama zmiana na wszystkich węzłach z referencją: poziom 0 |
| `sideways` | przechył prostopadle do leja: poziom 0 |
| `diagonal` | przechył 60° od kierunku leja: d przekracza próg, ale d/m = 0.5 < 0.7, więc poziom 0 |
| `spikes` | pojedyncze skoki ±3°: poziom 0 |
| `dropout` | n2 milknie na 1 h: FAULT, po powrocie poziom 0 |
| `temperature` | wspólny dryf temperaturowy: poziom 0 |
| `temperature-uneven` | **poglądowy (INFO)**: n1 dryfuje mocniej niż referencja; bez kompensacji temperatury daje fałszywy poziom 1 |

Scenariusze ze sprawdzaniem działają też jako testy: `tests/alerts/test_scenarios.py`
(skrócone do 14 h).

## Ograniczenia modelu
- Zmiana „wspólna” (`common-tilt`, `temperature`) jest zadawana w osiach czujnika. Logika odejmuje
  referencję właśnie w osiach czujnika, więc ten model zakłada, że węzły są zamontowane z tak samo
  ustawionymi osiami.
- Brak zmian szumu w czasie, zgubionych pojedynczych pakietów i opóźnień między węzłami.
