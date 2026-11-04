# Bramka (Raspberry Pi) – `brama.py`

Odbiera pomiary z odbiornika LoPy przez USB (port szeregowy) i wysyła je do
ThingsBoard Cloud przez Gateway API (`tb-mqtt-client`).

## Format ramki z LoPy

Odbiornik wysyła zwykły tekst, jedna linia na pomiar:

```
#2 ax=-0.322 ay=-0.802 az=-0.157 |g|=0.878 | roll=-101.08 pitch=21.49 tilt=100.30 | zmiana=109.88
```

- `ax, ay, az` – przyspieszenia [g], `|g|` – długość wektora (wysyłane jako `g`)
- `roll, pitch, tilt` – kąty [°], `zmiana` – zmiana pochylenia względem pozycji odniesienia
- `#N` – numer pobudki (wysyłany jako `seq`, służy do wykrywania zgubionych pomiarów). To **nie** jest numer węzła.

Pozostałe linie (komunikaty startowe, `WHO_AM_I`, `Czas pracy`, `Sen na` itp.) są pomijane.
Znacznik czasu nadaje Pi w chwili odbioru.

## Konfiguracja

Zmienne środowiskowe w pliku `~/tb.env` (poza repo, **nie commitować tokenu**):

```
TB_TOKEN=<token bramy>
TB_HOST=mqtt.eu.thingsboard.cloud
TB_PORT=/dev/ttyUSB0
TB_SIMULATE=1        # 1 = dane symulowane, 0 = prawdziwy LoPy
TB_NODE=Wezel 1      # nazwa urządzenia w ThingsBoard (domyślnie "Wezel 1")
```

## Uruchomienie

```bash
cd ~/sinkhole-monitor
source <ścieżka-do-venv>/bin/activate
set -a && . ~/tb.env && set +a
python3 backend/gateway/brama.py
```

Wymagane biblioteki (w venv): `pip install pyserial tb-mqtt-client`

- **Symulacja:** `TB_SIMULATE=1` – co 3 s wysyłane są losowe dane z tymi samymi polami.
- **Prawdziwy LoPy:** `TB_SIMULATE=0`, sprawdź port (`ls /dev/ttyUSB*`). Brak dostępu do portu:
  `sudo usermod -aG dialout $USER`, a potem wyloguj się i zaloguj ponownie.

Gdy USB się rozłączy, bramka próbuje połączyć się ponownie co 5 s.

## TODO

Ramka nie zawiera identyfikatora węzła, więc obsługiwany jest jeden węzeł (`TB_NODE`).
Docelowo LoPy powinien wysyłać numer węzła w ramce, żeby obsłużyć wiele węzłów.
