# Symulator poszerzania leja (`sim/`)

Prosty model analityczny (stateczność skarpy), a nie MES ani DEM. Pozwala:

1. zobaczyć, jak cofa się krawędź leja i gdzie postawić pale (dwa prostopadłe przekroje),
2. wygenerować dane „jak z węzłów” w formacie z `docs/data-format.md`,
3. przepuścić je przez logikę alarmów (`backend/alerts.evaluate`) i porównać z prawdą.

## Model w skrócie

- Lej po zapadnięciu ma ściany prawie pionowe: krawędź w odległości `R0` od środka, głębokość `h`.
- Stateczny kąt ściany zależy od nawodnienia `w` (0–1): `tan β = tan φ · (1 − 0,5·w)`.
  Dla piasku (φ ≈ 30°) daje to β ≈ 30° na sucho i β ≈ 16° po pełnym nawodnieniu.
- Krawędź dąży do położenia równowagi `R0 + h / tan β`. Zasięg cofania `L = h / tan β`
  wynosi więc ≈ 1,7h na sucho i ≈ 3,5h na mokro.
- Krawędź cofa się skokowo, przez obrywy bloków szerokości 0,15–0,4h. Przed obrywem grunt
  pełznie, co daje zwiastun w nachyleniu. Obrywy są częstsze, gdy grunt jest nawodniony
  i gdy krawędź jest daleko od równowagi.
- Nachylenie pala zależy od odległości `d` od aktualnej krawędzi:
  `θ = θmax · exp(−π (d / h)²)` (profil typu Budryka–Knothego) plus pełzanie.
  Gdy krawędź dojdzie do pala, pal pada.
- 4 kierunki (N, E, S, W) z różnym φ (±2°) i własną losowością, czyli lej nierówny.
- Opad → nasycenie: prosty zbiornik (40 mm nasyca grunt, schnięcie ze stałą 5 dni).

Rozmieszczenie pali od krawędzi: P1 = max(2 m; 0,75h), P2 = 1,7h, P3 = 3,5h, REF = 6h.

Scenariusze: `dry`, `rain` (opady w 8. i 18. dniu), `deepening` (deszcz + środek
leja obniża się o 50 % między 10. a 15. dniem).
Warianty z raportów PIG-PIB: `A` (h = 3 m, średnica 6 m) i `B` (h = 10 m, średnica 30 m).

**Ograniczenia:** model jest jakościowy. Stałe (`THETA_MAX_DEG`, `K_DRY`, `K_WET`, rozmiar bloków,
tempo nasycania) są dobrane „na oko”, a nie skalibrowane. Należy je dostroić na makiecie
i na podstawie pomiaru kąta usypu naszego piasku. Model nie liczy bilansu mas (osypany
materiał nie podnosi dna) ani filtracji wody.

## Uruchomienie (z katalogu głównego repo)

```bash
pip install numpy matplotlib pyyaml
python sim/sinkhole_model.py                              # wariant A, rain, 30 dni
python sim/sinkhole_model.py --scenario dry
python sim/sinkhole_model.py --variant B --scenario deepening --gif
python sim/sinkhole_model.py --depth 4 --r0 3 --phi 32 --days 45
python sim/sinkhole_model.py --placement                  # tylko odległości pali
python sim/replay_alerts.py sim/results/data_A_rain.csv   # ok. 3 min
```

Wszystkie opcje: `python sim/sinkhole_model.py -h`.

## Pliki wynikowe (`sim/results/`, nie wrzucamy do gita)

| Plik | Zawartość |
| --- | --- |
| `data_*.csv` | rekordy pomiarów jak na RPi: `node_id, ts, theta_x, theta_y, temp_mcp, temp_mpu, n_samples` + `seq, battery_mv, vib_rms_g` |
| `nodes_*.csv` | konfiguracja węzłów: `node_id, radio_id, is_reference, alpha_deg` (+ `direction, pile, dist_from_edge_m`) |
| `truth_*.csv` | czego węzeł nie wie: `true_tilt_deg, true_dist_to_edge_m, true_saturation, rain_mm_h, true_collapse, true_pile_fallen` |
| `cross_sections_*.png` | przekroje N–S i E–W: start, stan końcowy, zasięgi sucho/mokro, pale |
| `time_series_*.png` | opad i nasycenie, cofanie krawędzi, nachylenie pali |
| `animation_*.gif` | przekrój S–N w czasie (`--gif`) |
| `alerts_*.png/.csv` | poziomy z `evaluate()` na tle prawdy (z `replay_alerts.py`) |

Domyślnie dane są dla prototypu: `n1` = P1, `n2` = P2, `ref` = REF w kierunku N.
Opcja `--all-nodes` daje 16 węzłów, ale `evaluate()` wymaga jednej referencji,
więc te dane służą tylko do wykresów i panelu.

Co symuluje węzeł: offset po wbiciu pala (±2°), losowy obrót osi płytki (`alpha_deg`),
dryf termiczny 0,005–0,015 °/°C na oś, szum 0,05°, obcięcie do zakresu i16 (±32,767°),
samonagrzewanie MPU (+1,5 °C), napięcie baterii z wymianą koszyka przy 3,65 V,
2 % zgubionych pakietów (`--loss`). Czas nadaje RPi.
