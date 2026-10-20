# Uruchomienie Raspberry Pi 3 B+

Checklista od czystej karty SD do działającego serwera z dostępem przez SSH.
Część automatyczną robi [`setup.sh`](setup.sh).

## Potrzebne
- Raspberry Pi 3 B+ i zasilacz 5 V / 2.5 A (słabszy powoduje losowe restarty)
- karta microSD (≥ 16 GB) i czytnik
- sieć: kabel Ethernet albo Wi-Fi 2.4 GHz
- komputer z [Raspberry Pi Imager](https://www.raspberrypi.com/software/)

## 1. Instalacja systemu
1. W Imagerze wybierz: urządzenie **Raspberry Pi 3**, system **Raspberry Pi OS Lite (64-bit)**
   (bez pulpitu, bo serwer nie potrzebuje GUI), kartę SD.
2. W ustawieniach systemu (*OS customisation*) ustaw:
   - nazwę hosta, np. `sinkhole-rpi`;
   - użytkownika i hasło (domyślnego użytkownika `pi` już nie ma);
   - Wi-Fi i kraj `PL`, jeśli bez kabla;
   - strefę czasową `Europe/Warsaw`;
   - **włączone SSH**. Najlepiej z kluczem publicznym; hasło też zadziała.
3. Zapisz kartę, włóż ją do RPi, podłącz sieć i zasilanie. Pierwszy start trwa kilka minut.

## 2. Pierwsze logowanie
```bash
ssh <użytkownik>@sinkhole-rpi.local
```
Jeśli nazwa `.local` się nie rozwiązuje (bywa tak w Windowsie i w niektórych sieciach),
znajdź adres IP RPi w panelu routera i użyj `ssh <użytkownik>@<IP>`.

Klucz SSH możesz dodać też teraz, z komputera: `ssh-copy-id <użytkownik>@<IP>`.
W Windowsie nie ma `ssh-copy-id`, więc dopisz zawartość `~/.ssh/id_ed25519.pub`
do `~/.ssh/authorized_keys` na RPi.

## 3. Skrypt
```bash
sudo apt-get update && sudo apt-get install -y git
git clone https://github.com/KacperNowakCode/sinkhole-monitor.git
cd sinkhole-monitor
bash deploy/rpi/setup.sh
```
Skrypt:
- aktualizuje system i instaluje `git`, `python3-venv`, `python3-pip`, `picocom`;
- dodaje użytkownika do grupy `dialout` (dostęp do portu odbiornika LoPy);
- włącza SSH;
- włącza synchronizację czasu NTP. RPi nie ma zegara RTC z baterią, a znaczniki `ts`
  pomiarów nadaje RPi (docs/data-format.md), więc bez sieci i NTP czas będzie zły;
- tworzy `.venv` w repo i instaluje zależności z `backend/alerts/requirements.txt`, jeśli plik
  jest. Od Bookworm pip nie instaluje pakietów do systemowego Pythona (PEP 668).

Po skrypcie **wyloguj się i zaloguj ponownie**, żeby zadziałała grupa `dialout`.

Gdy logowanie kluczem działa, możesz wyłączyć logowanie hasłem:
```bash
bash deploy/rpi/setup.sh --skip-upgrade --harden-ssh
```
Skrypt nie wyłączy haseł, jeśli w `~/.ssh/authorized_keys` nie ma żadnego klucza.

## 4. Test odbiornika LoPy
Podłącz Expansion Board z odbiornikiem przez USB. Ma ona konwerter FTDI, więc port to zwykle
`/dev/ttyUSB0`, czasem `/dev/ttyACM0`. Sprawdź: `ls /dev/ttyUSB* /dev/ttyACM*`.

```bash
picocom -b 115200 /dev/ttyUSB0      # wyjście: Ctrl-A, potem Ctrl-X
```
Powinny być widoczne linie `RX ...` (docs/data-format.md). **Nic nie wpisuj w picocom**:
port USB to też konsola REPL odbiornika i np. Ctrl-C przerwie jego skrypt.

## Sprawdzenie
- [ ] `ssh` działa po nazwie hosta albo po IP
- [ ] `timedatectl` pokazuje `System clock synchronized: yes`
- [ ] `groups` zawiera `dialout`
- [ ] `.venv/bin/python -c "import numpy, yaml"` działa
- [ ] w `picocom` widać linie `RX` z odbiornika
