# Płytka B - odbiornik: budzi się razem z nadajnikiem, odbiera pomiar przez LoRa,
# odsyła ACK, wypisuje pomiar jako linię JSON na USB (dla Raspberry Pi) i zasypia.
#
# Synchronizacja: po każdym odebranym pakiecie odbiornik liczy, kiedy przyjdzie
# następny (za PERIOD_S) i budzi się GUARD wcześniej, nasłuchując przez 2*GUARD.
# Zegary RTC obu płytek trochę się rozjeżdżają, ale każdy odbiór na nowo je wyrównuje.
# Po zgubionym pakiecie okno się poszerza; po MAX_MISSES odbiornik nasłuchuje ciągle,
# aż złapie nadajnik. Start / reset = nasłuch ciągły do pierwszego pakietu.
#
# Wyjście na USB: linie zaczynające się od '{' to dane (JSON), od '#' to komunikaty.
#
# Odporność: uszkodzony pakiet jest pomijany, każdy nieoczekiwany błąd kończy się
# restartem płytki, a watchdog resetuje ją, gdy program stanie na dłużej niż WDT_MS
# (także gdy ktoś przerwie go Ctrl+C - po 30 s płytka sama wraca do pracy).
import machine, json, pycom, socket, time
from network import LoRa

# ---------------- konfiguracja ----------------
PERIOD_S      = 20                         # MUSI być taki sam jak w nadajniku (docelowo 600)
GUARD_MS      = max(3000, PERIOD_S * 30)   # zapas na rozjazd zegarów: 3% okresu, min 3 s
DUP_LISTEN_MS = 3500                       # po odbiorze: odpowiadaj ACK na powtórki
MAX_MISSES    = 3
BOOT_MS       = 3000                       # start firmware (~1 s) + pauza w boot.py (2 s)
ACK_DELAY_MS  = 100                        # nadajnik musi zdążyć przełączyć się na odbiór
PERIOD_MS     = PERIOD_S * 1000
# deep sleep odbiornika ma sens dopiero, gdy okres > start (~3 s) + okno (2*GUARD) + ACK powtórek
ALWAYS_ON     = True                       # odbiornik zasilany stale - nasłuch ciągły
WDT_MS        = 30000                      # watchdog: zawieszony program -> reset po 30 s
RADIO_RESET_MISSES = 6                     # tyle zgubionych z rzędu -> restart radia (tryb ciągły)


def nvs_get(key, default):
    try:
        v = pycom.nvs_get(key)
        return default if v is None else v
    except Exception:
        return default


def nvs_put(key, val):
    if nvs_get(key, None) != val:
        pycom.nvs_set(key, val)


def go_to_sleep(next_expected, guard_next, boot_overhead):
    # obudź się guard_next przed spodziewanym pakietem
    sleep_ms = time.ticks_diff(next_expected, time.ticks_ms()) - guard_next - boot_overhead
    sleep_ms = max(1000, sleep_ms)
    print('# Sen na %d ms' % sleep_ms)
    lora.power_mode(LoRa.SLEEP)
    time.sleep_ms(50)                      # dokończ wypisywanie po UART
    machine.deepsleep(sleep_ms)


def parse(pkt):
    # uszkodzony / obcy pakiet -> None, nigdy wyjątek
    try:
        p = pkt.decode().split(',')
        if p[0] == 'M' and len(p) == 10:
            keys = ('ax', 'ay', 'az', 'g', 'roll', 'pitch', 'tilt', 'change')
            d = {'nr': int(p[1]), 'ok': True}
            for k, v in zip(keys, p[2:]):
                d[k] = float(v)
            return d
        if p[0] == 'E' and len(p) == 2:
            return {'nr': int(p[1]), 'ok': False, 'error': 'brak odczytu akcelerometru'}
    except Exception:
        pass
    return None


def radio_init():
    global lora, s
    lora = LoRa(mode=LoRa.LORA, region=LoRa.EU868,
                frequency=868100000, sf=7, bandwidth=LoRa.BW_125KHZ)
    s = socket.socket(socket.AF_LORA, socket.SOCK_RAW)
    s.setblocking(False)


def ack_and_report(d, report=True):
    st = lora.stats()
    time.sleep_ms(ACK_DELAY_MS)
    s.send('ACK,%d' % d['nr'])
    if report:
        d['rssi'] = st.rssi
        d['snr'] = st.snr
        print(json.dumps(d))               # <- to czyta Raspberry Pi


def run_always_on():
    # krótki okres: odbiornik nie śpi, nasłuchuje ciągle
    global s
    print('Czekam na wiadomosci... (okres %d s - odbiornik bez usypiania)' % PERIOD_S)
    last_nr = None
    last_rx = time.ticks_ms()
    misses = 0
    while True:
        wdt.feed()
        pkt = s.recv(256)
        if pkt:
            d = parse(pkt)
            if d is None:
                print('# Nieznany pakiet:', pkt)
            else:
                ack_and_report(d, report=d['nr'] != last_nr)   # powtórki tylko potwierdzamy
                last_nr = d['nr']
                last_rx = time.ticks_ms()
                misses = 0
        elif time.ticks_diff(time.ticks_ms(), last_rx) > PERIOD_MS * 3 // 2:
            misses += 1
            print(json.dumps({'status': 'missed', 'misses': misses}))
            last_rx = time.ticks_add(last_rx, PERIOD_MS)
            if misses % RADIO_RESET_MISSES == 0:
                print('# Restart radia LoRa')
                s.close()
                radio_init()
        time.sleep_ms(10)


def run_synced():
    from_timer = machine.reset_cause() == machine.DEEPSLEEP_RESET
    synced = from_timer and nvs_get('sync', 0) == 1
    misses = nvs_get('miss', 0) if synced else 0
    guard = GUARD_MS * (1 + misses)

    listen_start = time.ticks_ms()
    boot_overhead = BOOT_MS + time.ticks_diff(listen_start, T_START)
    if synced:
        window = 2 * guard
        print('# Nasluchuje %d ms (zgubione: %d)' % (window, misses))
    else:
        window = None
        print('Czekam na wiadomosci...')

    # ---- nasłuch ----
    got = None
    while window is None or time.ticks_diff(time.ticks_ms(), listen_start) < window:
        wdt.feed()
        pkt = s.recv(256)
        if pkt:
            t_rx = time.ticks_ms()
            d = parse(pkt)
            if d is not None:
                got = (d, t_rx)
                break
            print('# Nieznany pakiet:', pkt)
        time.sleep_ms(10)

    if got:
        d, t_rx = got
        ack_and_report(d)

        # nadajnik mógł nie dostać ACK i powtarza - potwierdzamy powtórki
        t0 = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), t0) < DUP_LISTEN_MS:
            wdt.feed()
            pkt = s.recv(256)
            if pkt:
                dup = parse(pkt)
                if dup and dup['nr'] == d['nr']:
                    ack_and_report(dup, report=False)
            time.sleep_ms(10)

        nvs_put('sync', 1)
        nvs_put('miss', 0)
        go_to_sleep(t_rx + PERIOD_MS, GUARD_MS, boot_overhead)
    else:
        misses += 1
        print(json.dumps({'status': 'missed', 'misses': misses}))
        if misses > MAX_MISSES:
            print('# Utrata synchronizacji - nasluch ciagly')
            nvs_put('sync', 0)
            nvs_put('miss', 0)
            machine.reset()                # po resecie: nasłuch do pierwszego pakietu
        nvs_put('miss', misses)
        expected = listen_start + guard    # tu powinien był przyjść pakiet
        go_to_sleep(expected + PERIOD_MS, GUARD_MS * (1 + misses), boot_overhead)


# ---------------- program ----------------
T_START = time.ticks_ms()                  # ticks_ms na Pycom nie zeruje się po deep sleep
pycom.heartbeat(False)
if pycom.heartbeat_on_boot():
    pycom.heartbeat_on_boot(False)

wdt = machine.WDT(timeout=WDT_MS)
try:
    radio_init()
    if ALWAYS_ON:
        run_always_on()
    else:
        run_synced()
except KeyboardInterrupt:
    print('# Przerwano (Ctrl+C) - watchdog zrestartuje plytke za %d s' % (WDT_MS // 1000))
except Exception as e:
    print('# Blad: %r - restart' % e)
    time.sleep_ms(500)
    machine.reset()
