# Podgląd na żywo tego, co odbiera odbiornik (USB).
# Użycie:  python3 podglad.py [port]      (Ctrl+C kończy)
# Domyślny port: pierwszy /dev/cu.usbmodemPy* (Mac) lub /dev/ttyACM0 (Raspberry Pi).
#         python3 podglad.py -a [port]   (-a: pokaż też komunikaty '#' i log startu)
import glob, json, sys, time
import serial

args = [a for a in sys.argv[1:] if a != '-a']
show_all = '-a' in sys.argv[1:]
port = args[0] if args else (
    (sorted(glob.glob('/dev/cu.usbmodemPyace*')) or sorted(glob.glob('/dev/cu.usbmodemPy*')) or ['/dev/ttyACM0'])[0])
print('Port:', port, '- czekam na pomiary (Ctrl+C konczy)\n')

with serial.Serial(port, 115200, timeout=1) as s:
    while True:
        line = s.readline().decode(errors='replace').strip()
        if not line.startswith('{'):
            if show_all and line:          # komunikaty '#' i log startu - tylko z -a
                print('%s     %s' % (time.strftime('%H:%M:%S'), line))
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        t = time.strftime('%H:%M:%S')
        if d.get('status') == 'missed':
            print('%s  !! zgubiony pakiet (%d z rzedu)' % (t, d['misses']))
        elif d.get('ok'):
            print('%s  #%-4d zmiana=%6.2f°  roll=%7.2f°  pitch=%7.2f°  tilt=%6.2f°  '
                  '|g|=%.3f  RSSI=%d dBm' % (t, d['nr'], d['change'], d['roll'],
                                             d['pitch'], d['tilt'], d['g'], d['rssi']))
        else:
            print('%s  #%-4d BLAD czujnika  RSSI=%d dBm' % (t, d['nr'], d['rssi']))
