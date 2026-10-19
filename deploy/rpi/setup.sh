#!/usr/bin/env bash
# Przygotowanie Raspberry Pi (Raspberry Pi OS Lite) jako serwera sinkhole-monitor.
#
# Uruchamiać na RPi, jako zwykły użytkownik z sudo, z katalogu sklonowanego repo:
#   bash deploy/rpi/setup.sh [--skip-upgrade] [--harden-ssh]
#
# Skrypt jest idempotentny: można go puścić ponownie bez szkody.
#   --skip-upgrade  pomija apt full-upgrade (np. przy kolejnym uruchomieniu)
#   --harden-ssh    wyłącza logowanie hasłem i jako root; tylko gdy jest już klucz SSH

set -euo pipefail

SKIP_UPGRADE=0
HARDEN_SSH=0
for arg in "$@"; do
    case "$arg" in
        --skip-upgrade) SKIP_UPGRADE=1 ;;
        --harden-ssh) HARDEN_SSH=1 ;;
        -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
        *) echo "Nieznana opcja: $arg" >&2; exit 2 ;;
    esac
done

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
APT_PACKAGES=(git python3-venv python3-pip picocom)

step() { printf '\n==> %s\n' "$*"; }
warn() { printf 'UWAGA: %s\n' "$*" >&2; }

if [[ $EUID -eq 0 ]]; then
    echo "Uruchom jako zwykły użytkownik (nie root); skrypt sam użyje sudo." >&2
    exit 1
fi
if ! grep -qi 'raspberry pi' /proc/device-tree/model 2>/dev/null; then
    warn "to nie wygląda na Raspberry Pi; kontynuuję"
fi

step "Pakiety systemowe"
sudo apt-get update
if [[ $SKIP_UPGRADE -eq 0 ]]; then
    sudo DEBIAN_FRONTEND=noninteractive apt-get full-upgrade -y
fi
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y "${APT_PACKAGES[@]}"

step "Dostęp do portu szeregowego (odbiornik LoPy)"
# Porty /dev/ttyUSB* i /dev/ttyACM* należą do grupy dialout
if id -nG "$USER" | grep -qw dialout; then
    echo "$USER jest już w grupie dialout"
else
    sudo usermod -aG dialout "$USER"
    echo "Dodano $USER do grupy dialout; zadziała po ponownym zalogowaniu"
fi

step "SSH"
sudo systemctl enable --now ssh
if [[ $HARDEN_SSH -eq 1 ]]; then
    if [[ -s "$HOME/.ssh/authorized_keys" ]]; then
        sudo tee /etc/ssh/sshd_config.d/10-sinkhole.conf >/dev/null <<'EOF'
# sinkhole-monitor: logowanie tylko kluczem
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
EOF
        sudo sshd -t
        sudo systemctl reload ssh
        echo "Logowanie hasłem wyłączone (/etc/ssh/sshd_config.d/10-sinkhole.conf)"
    else
        warn "brak ~/.ssh/authorized_keys; nie wyłączam haseł, żeby nie odciąć dostępu"
    fi
fi

step "Synchronizacja czasu"
# RPi nie ma zegara RTC z baterią, a znaczniki ts pomiarów nadaje RPi, więc czas z NTP jest konieczny
sudo timedatectl set-ntp true
if [[ "$(timedatectl show -p NTPSynchronized --value)" == "yes" ]]; then
    echo "Czas zsynchronizowany: $(date -u '+%Y-%m-%d %H:%M:%S UTC')"
else
    warn "czas jeszcze niezsynchronizowany (sprawdź sieć i 'timedatectl status')"
fi

step "Środowisko Pythona"
python3 --version
# Od Bookworm pip nie instaluje do systemowego Pythona (PEP 668), więc venv w repo
if [[ ! -d "$REPO_DIR/.venv" ]]; then
    python3 -m venv "$REPO_DIR/.venv"
fi
"$REPO_DIR/.venv/bin/pip" install --upgrade pip
REQUIREMENTS="$REPO_DIR/backend/alerts/requirements.txt"
if [[ -f "$REQUIREMENTS" ]]; then
    "$REPO_DIR/.venv/bin/pip" install -r "$REQUIREMENTS"
else
    warn "brak $REQUIREMENTS; pomijam zależności logiki alarmów"
fi

step "Podsumowanie"
echo "Host:      $(hostname)"
echo "Adresy IP: $(hostname -I)"
echo "Python:    $REPO_DIR/.venv/bin/python"
shopt -s nullglob
ports=(/dev/ttyUSB* /dev/ttyACM*)
if [[ ${#ports[@]} -gt 0 ]]; then
    echo "Porty szeregowe: ${ports[*]}"
else
    echo "Porty szeregowe: brak (odbiornik LoPy niepodłączony?)"
fi
echo
echo "Gotowe. Jeśli dodano grupę dialout, wyloguj się i zaloguj ponownie."
