# sinkhole-monitor

System IoT do monitorowania poszerzania się zapadliska. Węzły z czujnikami nachylenia MEMS mierzą ruch gruntu przy krawędzi leja, przesyłają dane przez LoRa do serwera na Raspberry Pi, a serwer filtruje pomiary i wysyła alarmy.

Projekt studencki realizowany w ramach przedmiotu IoT na AGH.

## Jak to działa

1. **Węzły pomiarowe** (LoPy + czujniki) co kilka minut wybudzają się, mierzą nachylenie i temperaturę, wysyłają wynik przez LoRa i wracają w stan uśpienia.
2. **Odbiornik** (LoPy podłączony do Raspberry Pi) odbiera pakiety i przekazuje je do serwera.
3. **Serwer** zapisuje dane w bazie, kompensuje wpływ temperatury, odejmuje punkt referencyjny i sprawdza, czy nachylenie rośnie w stronę leja.
4. **Panel i alarmy** pokazują stan węzłów na mapie i powiadamiają o wykryciu zagrożenia.

Prototyp: 3 węzły pomiarowe (dwa przy leju na jednej linii, jeden referencyjny z dala od leja) i 1 odbiornik.

## Sprzęt

| Element | Rola |
| --- | --- |
| LoPy (ESP32) + Expansion Board v2 | Węzły pomiarowe i odbiornik, radio LoRa 868 MHz |
| Raspberry Pi 3 B+ | Serwer: odbiór danych, baza, panel, alarmy |
| MPU-9250 | Pomiar nachylenia |
| MCP9808 | Temperatura czujnika nachylenia (kompensacja dryfu) |
| DS18B20 | Temperatura gruntu |
| BME280 | Warunki pogodowe (węzeł referencyjny) |
| Czujnik piezo, US-015 | Testy na makiecie: obryw krawędzi, osiadanie |

## Struktura repozytorium
