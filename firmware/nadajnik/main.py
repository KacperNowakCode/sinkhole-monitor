# Płytka A - nadajnik: LoPy + MPU-9250, pomiar kąta co PERIOD_S
# (z głębokim snem albo bez - przełącznik DEEP_SLEEP).
# Połączenie (expansion board): VCC->3V3, GND->GND, SDA->P9 (G16), SCL->P10 (G17),
# AD0 do GND -> adres 0x68.
#
# Cykl: pobudka -> init MPU -> pomiar -> uśpienie MPU -> wysyłka LoRa (czeka na ACK)
#       -> uśpienie radia -> deep sleep do końca okresu.
# Okres liczony jest od startu płytki, więc wysyłka wypada zawsze co PERIOD_S -
# odbiornik budzi się na ten moment (patrz odbiornik/main.py).
# Reset przyciskiem / włączenie zasilania = ponowne zerowanie pozycji odniesienia.
import machine, math, pycom, socket, time
from machine import I2C
from network import LoRa

# ---------------- konfiguracja ----------------
PERIOD_S        = 20       # okres pomiaru [s] - MUSI być taki sam w odbiorniku (docelowo 600)
SAMPLES_AVG     = 50       # ile próbek uśredniać na jeden pomiar
SAMPLE_DELAY_MS = 5        # ms między próbkami
ZERO_SAMPLES    = 100      # próbek do pozycji odniesienia
ACK_TIMEOUT_MS  = 1000     # ile czekać na ACK po każdej wysyłce
RETRIES         = 3        # ile razy próbować wysłać
MPU_ADDR        = 0x68     # 0x69 jeśli AD0 podpięty do 3V3
REF_FILE        = '/flash/ref.txt'
BOOT_MS         = 3000     # start firmware (~1 s) + pauza w boot.py (2 s)
WDT_MS          = 30000    # watchdog
DEEP_SLEEP      = False    # True: deep sleep między pomiarami (bateria); False: płytka cały czas włączona

# rejestry MPU-9250
REG_PWR_MGMT_1   = 0x6B
REG_ACCEL_CONFIG = 0x1C
REG_ACCEL_CONF2  = 0x1D
REG_ACCEL_XOUT_H = 0x3B
REG_WHO_AM_I     = 0x75

ACC_SCALE = 16384.0        # LSB/g dla zakresu ±2g
RAD2DEG   = 180.0 / math.pi


def nvs_get(key, default):
    try:
        v = pycom.nvs_get(key)
        return default if v is None else v
    except Exception:
        return default


# ---------------- I2C / MPU ----------------
i2c = I2C(0, mode=I2C.MASTER, pins=('P9', 'P10'), baudrate=400000)


def write_reg(reg, val):
    i2c.writeto_mem(MPU_ADDR, reg, bytes([val]))


def read_accel_g():
    d = i2c.readfrom_mem(MPU_ADDR, REG_ACCEL_XOUT_H, 6)
    out = []
    for k in (0, 2, 4):
        v = (d[k] << 8) | d[k + 1]
        if v & 0x8000:
            v -= 65536
        out.append(v / ACC_SCALE)
    return out


def read_accel_avg(n):
    s = [0.0, 0.0, 0.0]
    ok = 0
    for _ in range(n):
        try:
            x = read_accel_g()
            s[0] += x[0]; s[1] += x[1]; s[2] += x[2]
            ok += 1
        except OSError:
            pass
        time.sleep_ms(SAMPLE_DELAY_MS)
    return [v / ok for v in s] if ok else None


def mpu_init():
    try:
        who = i2c.readfrom_mem(MPU_ADDR, REG_WHO_AM_I, 1)[0]
    except OSError:
        print('# Blad: brak MPU-9250 na I2C')
        return False
    print('# WHO_AM_I = 0x%02X' % who)
    if who not in (0x70, 0x71, 0x73):
        print('# Uwaga: nietypowy WHO_AM_I, sprawdz polaczenie/adres')
    write_reg(REG_PWR_MGMT_1, 0x80)    # reset
    time.sleep_ms(100)
    write_reg(REG_PWR_MGMT_1, 0x01)    # wybudzenie, zegar z PLL
    time.sleep_ms(50)
    write_reg(REG_ACCEL_CONFIG, 0x00)  # zakres ±2g
    write_reg(REG_ACCEL_CONF2, 0x05)   # filtr DLPF ~10 Hz
    time.sleep_ms(100)                 # czas na ustabilizowanie filtra
    read_accel_avg(5)                  # odrzucamy pierwsze próbki
    return True


def mpu_sleep():
    try:
        write_reg(REG_PWR_MGMT_1, 0x40)  # bit SLEEP: MPU pobiera kilka µA
    except OSError:
        pass


# ---------------- pozycja odniesienia (przetrwa deep sleep, w pliku) ----------------
def load_ref():
    try:
        with open(REF_FILE) as f:
            return [float(v) for v in f.read().split(',')]
    except Exception:
        return None


def save_ref(r):
    with open(REF_FILE, 'w') as f:
        f.write(','.join('%.5f' % v for v in r))


# ---------------- pomiar ----------------
def measure(ref):
    a = read_accel_avg(SAMPLES_AVG)
    if a is None:
        return None
    ax, ay, az = a
    g = math.sqrt(ax * ax + ay * ay + az * az)
    roll  = math.atan2(ay, az) * RAD2DEG
    pitch = math.atan2(-ax, math.sqrt(ay * ay + az * az)) * RAD2DEG
    tilt  = math.atan2(math.sqrt(ax * ax + ay * ay), az) * RAD2DEG
    change = 0.0
    if ref:
        nr = math.sqrt(ref[0] ** 2 + ref[1] ** 2 + ref[2] ** 2)
        if g * nr > 0:
            c = (ax * ref[0] + ay * ref[1] + az * ref[2]) / (g * nr)
            change = math.acos(max(-1.0, min(1.0, c))) * RAD2DEG
    return (ax, ay, az, g, roll, pitch, tilt, change)


# ---------------- radio LoRa ----------------
def send_lora(msg, nr):
    lora = LoRa(mode=LoRa.LORA, region=LoRa.EU868,
                frequency=868100000, sf=7, bandwidth=LoRa.BW_125KHZ)
    s = socket.socket(socket.AF_LORA, socket.SOCK_RAW)
    s.setblocking(False)
    ack = ('ACK,%d' % nr).encode()
    acked = False
    for attempt in range(RETRIES):
        s.send(msg)
        print('# Wyslano (%d/%d): %s' % (attempt + 1, RETRIES, msg))
        t0 = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), t0) < ACK_TIMEOUT_MS:
            if s.recv(64) == ack:
                acked = True
                break
            time.sleep_ms(20)
        if acked:
            break
    print('# ACK odebrany, RSSI %d dBm' % lora.stats().rssi if acked else '# Brak ACK')
    s.close()
    lora.power_mode(LoRa.SLEEP)
    return acked


def go_to_sleep():
    # ticks_ms na Pycom nie zeruje się po deep sleep - liczymy od startu main.py
    sleep_ms = max(1000, PERIOD_S * 1000 - BOOT_MS - work_ms())
    print('# Sen na %d ms' % sleep_ms)
    time.sleep_ms(20)                  # dokończ wypisywanie po UART
    machine.deepsleep(sleep_ms)        # nic dalej się nie wykona


# ---------------- program ----------------
T_START = time.ticks_ms()


def work_ms():
    return time.ticks_diff(time.ticks_ms(), T_START)


wdt = machine.WDT(timeout=WDT_MS)         # zawieszenie (np. I2C) -> reset po 30 s


def wait_until(t_next):
    # czekanie bez usypiania (tryb DEEP_SLEEP = False), watchdog karmiony
    while time.ticks_diff(t_next, time.ticks_ms()) > 0:
        wdt.feed()
        time.sleep_ms(min(500, max(1, time.ticks_diff(t_next, time.ticks_ms()))))


def main():
    pycom.heartbeat(False)
    if pycom.heartbeat_on_boot():
        pycom.heartbeat_on_boot(False)

    from_timer = machine.reset_cause() == machine.DEEPSLEEP_RESET
    print('# --- Start (%s, %s) ---' % ('timer' if from_timer else 'start/reset',
                                       'deep sleep' if DEEP_SLEEP else 'bez usypiania'))

    ref = None
    mpu_ok = False
    t_next = time.ticks_ms()
    while True:
        t_cycle = t_next
        nr = nvs_get('boot', 0) + 1
        pycom.nvs_set('boot', nr)
        print('# --- Pomiar #%d ---' % nr)

        m = None
        if not mpu_ok:                        # w trybie ciągłym: czujnik można podpiąć później
            mpu_ok = mpu_init()
        if mpu_ok:
            if ref is None:
                ref = load_ref() if from_timer else None   # zerowanie tylko po resecie / włączeniu
            if ref is None:
                print('# Zerowanie - nie ruszaj czujnika...')
                ref = read_accel_avg(ZERO_SAMPLES)
                if ref:
                    save_ref(ref)
                    print('# Pozycja odniesienia: x=%.3f y=%.3f z=%.3f g' % tuple(ref))
            m = measure(ref)
            if m is None:
                mpu_ok = False                # czujnik zniknął - spróbuj ponownie w następnym cyklu
            if DEEP_SLEEP:
                mpu_sleep()

        if m:
            msg = 'M,%d,%.3f,%.3f,%.3f,%.3f,%.2f,%.2f,%.2f,%.2f' % ((nr,) + m)
        else:
            msg = 'E,%d' % nr                 # błąd odczytu - odbiornik i tak dostaje znak życia

        acked = send_lora(msg, nr)

        # krótkie mignięcie diodą - widać, że płytka żyje (np. na płytce stykowej):
        # zielony = OK, żółty = odbiornik potwierdził, ale brak czujnika, czerwony = brak ACK
        pycom.rgbled(0x001000 if acked and m else 0x101000 if acked else 0x100000)
        time.sleep_ms(30 if acked else 200)
        pycom.rgbled(0)

        if DEEP_SLEEP:
            print('# Czas pracy: %d ms' % work_ms())
            go_to_sleep()                     # nic dalej się nie wykona
        t_next = time.ticks_add(t_cycle, PERIOD_S * 1000)
        print('# Czas cyklu: %d ms, nastepny pomiar za %d ms' % (
            time.ticks_diff(time.ticks_ms(), t_cycle), time.ticks_diff(t_next, time.ticks_ms())))
        wait_until(t_next)


try:
    main()
except KeyboardInterrupt:
    print('# Przerwano (Ctrl+C) - watchdog zrestartuje plytke za %d s' % (WDT_MS // 1000))
except Exception as e:
    if DEEP_SLEEP:
        print('# Blad: %r - mimo to idziemy spac' % e)   # nie zostawiaj płytki włączonej
        go_to_sleep()
    print('# Blad: %r - restart' % e)
    time.sleep_ms(500)
    machine.reset()
