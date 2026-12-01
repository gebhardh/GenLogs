# Chemieanlage – Metrik-Referenz

Vollständige Liste der Metriken von `source/chem_plant_metrics_gen.py`, wie sie in VictoriaMetrics ankommen (`<klasse>_<feld>`). Überblick, Störfälle und Konfiguration stehen in der [README](../README.md#metrik-simulator-chemieanlage-telegraf-opc-ua).

**Tags an jeder Metrik:** `host`, `plant`, `area`, `unit`, `id` (NodeId `ns=<namespace>;s=<area>.<unit>.<feld>`) sowie die zusätzlichen Tags aus `--tag`.

Werte mit Messrauschen sind mit ~ markiert. Boolesche Werte (bool) stehen in VictoriaMetrics als 1/0.

## Anlagenteile (Standard mit 3 Reaktoren)

| Bereich | `unit` | Klasse |
|---|---|---|
| A000 | `WERK` | `plant` |
| A100 Tanklager | `T101` (Rohstoff A, 2000 m³), `T102` (Rohstoff B, 1200 m³) | `tank` |
| | `P101A`, `P101B` (Rohstoff A), `P102A`, `P102B` (Rohstoff B) | `pump` |
| | `EM-A100` | `energy` |
| A200 Reaktion | `R201` … `R20N` | `reactor` |
| | `E201` … `E20N` (Produktkühler) | `heat_exchanger` |
| | `P201A/B` … `P20NA/B` (Produktpumpen) | `pump` |
| | `EM-A200` | `energy` |
| A300 Destillation | `K301` | `column` |
| | `P301A/B` (Rücklauf), `P302A/B` (Sumpf) | `pump` |
| | `EM-A300` | `energy` |
| A400 Energie | `CT401` (Kühlturm) | `cooling_tower` |
| | `P401A/B/C` (Kühlwasser, 2 in Betrieb, 1 Reserve) | `pump` |
| | `PA401` (Instrumentenluftnetz) | `instrument_air` |
| | `C401A/B/C` | `compressor` |
| | `D401` (Dampfnetz) | `steam` |
| | `EM-A400` | `energy` |
| A500 Produktlager | `T501`, `T502` (Produkt, je 1500 m³), `T503` (Rückstand, 600 m³) | `tank` |
| | `P501` (Verladepumpe) | `pump` |
| | `EM-A500` | `energy` |

## Metriken

### `plant` – Anlage gesamt

| Metrik | Einheit | Bedeutung |
|---|---|---|
| `plant_production_rate` | t/h | Destillat in Spezifikation (Reinheit ≥ 98,5 %) ~ |
| `plant_production_total` | t | Zähler der Produktion |
| `plant_load_setpoint` | % | Lastvorgabe (80–105 %) |
| `plant_ambient_temperature` | °C | Außentemperatur (Jahres- und Tagesgang, Wetter) |
| `plant_humidity` | % | relative Luftfeuchte |
| `plant_reactors_running` | Anzahl | Reaktoren im Zustand „Betrieb“ |
| `plant_alarms_active` | Anzahl | aktive Alarme (Stand des vorigen Zyklus) |

### `reactor` – Rührkesselreaktor

| Metrik | Einheit | Bedeutung |
|---|---|---|
| `reactor_state` | – | 0 Stillstand, 1 Anfahren, 2 Betrieb, 3 Störung, 4 Reinigung |
| `reactor_temperature` | °C | Reaktortemperatur ~ |
| `reactor_temperature_sp` | °C | Sollwert (82–88 °C je Reaktor) |
| `reactor_cooling_valve` | % | Kühlwasserventil (Split-Range-Regler, positiver Teil) ~ |
| `reactor_heating_valve` | % | Dampfventil (negativer Teil) |
| `reactor_pressure` | bar | Reaktordruck ~ |
| `reactor_level` | % | Füllstand ~ |
| `reactor_feed_flow` | m³/h | Zulauf (Nennwert 12 m³/h) ~ |
| `reactor_cooling_water_flow` | m³/h | Kühlwasser durch den Mantel ~ |
| `reactor_jacket_temperature_in` | °C | Mantel-Vorlauf (= Kühlwasser-Vorlauf) |
| `reactor_jacket_temperature_out` | °C | Mantel-Rücklauf ~ |
| `reactor_cooling_duty` | kW | abgeführte Wärme |
| `reactor_agitator_running` | bool | Rührwerk läuft |
| `reactor_agitator_speed` | 1/min | Rührwerksdrehzahl ~ |
| `reactor_agitator_current` | A | Rührwerksstrom ~ |
| `reactor_conversion` | % | Umsatz ~ |
| `reactor_operating_hours` | h | Betriebsstunden im Zustand „Betrieb“ |

### `heat_exchanger` – Produktkühler

| Metrik | Einheit | Bedeutung |
|---|---|---|
| `heat_exchanger_hot_flow` | m³/h | Produktstrom |
| `heat_exchanger_hot_in_temperature` | °C | Produkt Eintritt (= Reaktortemperatur) |
| `heat_exchanger_hot_out_temperature` | °C | Produkt Austritt, steigt mit Fouling ~ |
| `heat_exchanger_cold_in_temperature` | °C | Kühlwasser Eintritt |
| `heat_exchanger_cold_out_temperature` | °C | Kühlwasser Austritt ~ |
| `heat_exchanger_cold_flow` | m³/h | Kühlwassermenge ~ |
| `heat_exchanger_duty` | kW | übertragene Wärme |

### `column` – Destillationskolonne

| Metrik | Einheit | Bedeutung |
|---|---|---|
| `column_feed_flow` | m³/h | Zulauf aus den Reaktoren ~ |
| `column_distillate_flow` | m³/h | Destillat (Produkt) ~ |
| `column_bottoms_flow` | m³/h | Sumpfabzug (Rückstand) ~ |
| `column_reflux_flow` | m³/h | Rücklauf ~ |
| `column_steam_flow` | t/h | Heizdampf Verdampfer ~ |
| `column_top_temperature` | °C | Kopftemperatur ~ |
| `column_bottom_temperature` | °C | Sumpftemperatur ~ |
| `column_top_pressure` | bar abs | Kopfdruck ~ |
| `column_differential_pressure` | mbar | Differenzdruck über die Kolonne ~ |
| `column_sump_level` | % | Sumpfstand ~ |
| `column_purity` | % | Reinheit Destillat ~ |

### `pump` – Pumpen

| Metrik | Einheit | Bedeutung |
|---|---|---|
| `pump_running` | bool | Pumpe läuft |
| `pump_flow` | m³/h | Fördermenge ~ |
| `pump_discharge_pressure` | bar | Druck auf der Druckseite ~ |
| `pump_motor_current` | A | Motorstrom ~ |
| `pump_speed` | 1/min | Drehzahl ~ |
| `pump_vibration` | mm/s | Schwingschnelle (ISO 10816-3: < 4,5 gut, < 7,1 zulässig, Abschaltung bei 11) ~ |
| `pump_bearing_temperature` | °C | Lagertemperatur ~ |
| `pump_operating_hours` | h | Betriebsstundenzähler |
| `pump_starts` | Anzahl | Zähler der Anläufe |

### `tank` – Tanks

| Metrik | Einheit | Bedeutung |
|---|---|---|
| `tank_level` | % | Füllstand ~ |
| `tank_volume` | m³ | Inhalt |
| `tank_temperature` | °C | Temperatur ~ |
| `tank_transfer_active` | bool | Anlieferung (T101/T102) bzw. Verladung (T501–T503) läuft |

### `cooling_tower` – Kühlwasser

| Metrik | Einheit | Bedeutung |
|---|---|---|
| `cooling_tower_supply_temperature` | °C | Vorlauf (Sollwert 20 °C, im Sommer höher) ~ |
| `cooling_tower_return_temperature` | °C | Rücklauf ~ |
| `cooling_tower_flow` | m³/h | Umlaufmenge ~ |
| `cooling_tower_fans_running` | Stufen | Lüfterstufen 0–4 |
| `cooling_tower_heat_load` | kW | abgeführte Wärme gesamt |
| `cooling_tower_basin_level` | % | Füllstand Kühlturmtasse ~ |

### `instrument_air` und `compressor` – Druckluft

| Metrik | Einheit | Bedeutung |
|---|---|---|
| `instrument_air_pressure` | bar | Netzdruck (Last bei < 6,8, Leerlauf bei > 7,3 bar) ~ |
| `instrument_air_consumption` | Nm³/h | Verbrauch ~ |
| `instrument_air_dew_point` | °C | Drucktaupunkt ~ |
| `compressor_state` | – | 0 aus/gestört, 1 Leerlauf, 2 Last |
| `compressor_running` | bool | Kompressor in Betrieb |
| `compressor_flow` | Nm³/h | Liefermenge (1500 unter Last) ~ |
| `compressor_power` | kW | Leistungsaufnahme ~ |
| `compressor_outlet_temperature` | °C | Verdichtungsendtemperatur ~ |
| `compressor_discharge_pressure` | bar | Druck am Austritt ~ |
| `compressor_operating_hours` | h | Betriebsstunden |
| `compressor_loaded_hours` | h | Laststunden |

### `steam` – Dampfnetz

| Metrik | Einheit | Bedeutung |
|---|---|---|
| `steam_pressure` | bar | Netzdruck (Sollwert 12 bar) ~ |
| `steam_flow` | t/h | Verbrauch (Kolonne, Reaktorheizung, Begleitheizung) ~ |
| `steam_temperature` | °C | Dampftemperatur ~ |

### `energy` – Stromzähler je Bereich

| Metrik | Einheit | Bedeutung |
|---|---|---|
| `energy_power` | kW | aktuelle Leistung ~ |
| `energy_energy` | kWh | Zählerstand |

## Alarme

Jeder Alarm ist eine eigene Zeitreihe `alarm_active` (bool) mit den Tags `alarm` (`<unit>.<code>`), `text` und `priority` (1 hoch, 2 mittel, 3 niedrig). Sie wird in jedem Zyklus gesendet, auch wenn der Alarm nicht aktiv ist.

| Klasse | Code | Meldung | Prio | Bedingung |
|---|---|---|---|---|
| `reactor` | TAH | Reaktortemperatur hoch | 2 | Temperatur > Sollwert + 6 K (in Anfahren/Betrieb) |
| | TAHH | Reaktortemperatur sehr hoch | 1 | Temperatur > Sollwert + 12 K, löst Schnellabschaltung aus |
| | PAH | Reaktordruck hoch | 2 | Druck > 5,2 bar |
| | ZA | Kühlventil am Anschlag | 3 | Kühlventil > 98 % im Betrieb |
| | XA | Reaktor ausgelöst | 1 | Zustand „Störung“ |
| `heat_exchanger` | TAH | Produkt nach Kühler zu warm | 3 | Austritt > 48 °C |
| `column` | PDAH | Differenzdruck hoch (Fluten) | 1 | Differenzdruck > 55 mbar |
| | QAL | Reinheit Destillat niedrig | 2 | Reinheit < 99,0 % |
| | LAH | Sumpfstand hoch | 2 | Sumpfstand > 70 % |
| `pump` | VAH | Schwingung hoch | 2 | Schwingung > 7,1 mm/s |
| | TAH | Lagertemperatur hoch | 2 | Lagertemperatur > 80 °C |
| | XA | Pumpe gestört / in Reparatur | 3 | Pumpe nicht verfügbar |
| `tank` | LAH | Füllstand hoch | 2 | Füllstand > 92 % |
| | LAL | Füllstand niedrig | 2 | Füllstand < 8 % |
| `cooling_tower` | TAH | Kühlwasser-Vorlauf zu warm | 2 | Vorlauf > 29 °C |
| | FAL | Kühlwassermenge niedrig | 1 | weniger als 2 Kühlwasserpumpen in Betrieb |
| `instrument_air` | PAL | Instrumentenluft Druck niedrig | 1 | Netzdruck < 6,2 bar (unter 5 bar stoppen die Zuläufe) |
| `compressor` | XA | Kompressor gestört | 2 | Kompressor nicht verfügbar |
| | TAH | Verdichtungsendtemperatur hoch | 2 | Austritt > 95 °C |
| `steam` | PAL | Dampfdruck niedrig | 1 | Netzdruck < 10 bar |

## Beispiel-Abfragen (MetricsQL)

```promql
# Reaktoren mit Abweichung vom Sollwert > 2 K
abs(reactor_temperature - on (unit) reactor_temperature_sp) > 2

# Fouling-Trend: mittlere Kühlventilstellung je Reaktor über einen Tag
avg_over_time(reactor_cooling_valve{unit=~"R2.*"}[1d])

# Pumpen mit steigender Schwingung (Anstieg in der letzten Stunde, nur laufende)
deriv(pump_vibration[1h]) * 3600 > 0.5 and on (unit) pump_running == 1

# Energieverbrauch je Bereich heute
sum by (area) (increase(energy_energy[1d]))

# Aktive Alarme mit Text
alarm_active == 1
```
