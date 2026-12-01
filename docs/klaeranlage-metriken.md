# Kläranlage – Metrik-Referenz

Vollständige Liste der Metriken von `source/wwtp_metrics_gen.py`, wie sie in VictoriaMetrics ankommen (`<klasse>_<feld>`). Überblick, Störfälle und Konfiguration stehen in der [README](../README.md#metrik-simulator-kläranlage-telegraf-opc-ua).

**Tags an jeder Metrik:** `host`, `plant`, `area`, `unit`, `id` (NodeId `ns=<namespace>;s=<area>.<unit>.<feld>`) sowie die zusätzlichen Tags aus `--tag`.

Werte mit Messrauschen sind mit ~ markiert. Boolesche Werte (bool) stehen in VictoriaMetrics als 1/0. Größen skalieren mit `--pe` (Einwohnerwerte); die Zahlen unten gelten für 100.000 EW.

## Anlagenteile (Standard: 100.000 EW, 4 Belebungsbecken)

| Bereich | `unit` | Klasse |
|---|---|---|
| A000 | `WERK` | `plant` |
| A100 Zulauf | `PW101` (Zulaufpumpwerk) | `pumping_station` |
| | `P101A` … `P101D` (Zulaufpumpen mit FU, max. 3 in Betrieb) | `pump` |
| | `RE101` (Rechen) | `screen` |
| | `ZU101` (Zulaufmessung) | `influent` |
| A200 Vorklärung | `VK201` | `primary_clarifier` |
| A300 Biologie | `BB301` … `BB3NN` (Belebungsbecken) | `aeration_tank` |
| | `P301` … `P3NN` (interne Rezirkulation) | `pump` |
| | `GB301A/B/C` (Gebläse) | `blower` |
| | `LV301` (Luftverteilung) | `aeration_air` |
| A400 Nachklärung | `NK401` … (Nachklärbecken, halb so viele wie Belebungsbecken) | `clarifier` |
| | `P401` … (Rücklaufschlamm), `P490` (Überschussschlamm) | `pump` |
| A500 Ablauf | `AB501` (Ablaufmessung) | `effluent` |
| | `FD501` (Fällmitteldosierung) | `dosing` |
| A600 Schlamm/Energie | `FT601` (Faulturm) | `digester` |
| | `GS601` (Gasspeicher mit Fackel) | `gas_storage` |
| | `BH601`, `BH602` (BHKW) | `chp` |
| je Bereich | `EM-A100` … `EM-A600` | `energy` |

## Metriken

### `plant` – Anlage gesamt

| Metrik | Einheit | Bedeutung |
|---|---|---|
| `plant_rain_intensity` | mm/h | Regenintensität im Einzugsgebiet ~ |
| `plant_rain_total` | mm | Niederschlagszähler |
| `plant_ambient_temperature` | °C | Außentemperatur |
| `plant_dry_weather` | bool | Trockenwetter (Regenwasseranteil < 5 %) |
| `plant_inflow_total` | m³ | Zähler behandeltes Abwasser |
| `plant_overflow_total` | m³ | Zähler Mischwasserentlastung |
| `plant_power_consumption` | kW | Stromverbrauch gesamt |
| `plant_power_generation` | kW | Stromerzeugung der BHKW |
| `plant_grid_import` | kW | Netzbezug |
| `plant_self_sufficiency` | % | Eigenversorgung mit Strom |
| `plant_alarms_active` | Anzahl | aktive Alarme (Stand des vorigen Zyklus) |
| `plant_population_equivalent` | EW | Ausbaugröße |

### `pumping_station` – Zulaufpumpwerk

| Metrik | Einheit | Bedeutung |
|---|---|---|
| `pumping_station_wet_well_level` | m | Niveau Pumpensumpf (Sollwert 2,0 m, Überlauf ab 3,6 m) ~ |
| `pumping_station_inflow` | m³/h | Zufluss aus dem Kanalnetz ~ |
| `pumping_station_pumped_flow` | m³/h | zur Kläranlage gefördert (max. ca. 2,6 × mittlerer Trockenwetterzufluss) |
| `pumping_station_overflow_flow` | m³/h | Mischwasserentlastung ~ |
| `pumping_station_overflow_active` | bool | Entlastung aktiv |
| `pumping_station_pumps_running` | Anzahl | laufende Zulaufpumpen |

### `screen` – Rechen

| Metrik | Einheit | Bedeutung |
|---|---|---|
| `screen_differential_level` | cm | Differenzwasserstand (Reinigung ab 14 cm) ~ |
| `screen_running` | bool | Reinigungslauf aktiv |
| `screen_cycles` | Anzahl | Zähler der Reinigungsläufe |
| `screen_bypass_active` | bool | Umlaufgerinne in Betrieb (Differenzstand > 35 cm) |
| `screen_container_level` | % | Füllgrad Rechengutcontainer |

### `influent` – Zulaufmessung

| Metrik | Einheit | Bedeutung |
|---|---|---|
| `influent_flow` | m³/h | Zulauf Kläranlage ~ |
| `influent_cod` | mg/l | CSB ~ |
| `influent_ammonium` | mg/l | NH4-N ~ |
| `influent_phosphorus_total` | mg/l | Pges ~ |
| `influent_tss` | mg/l | abfiltrierbare Stoffe ~ |
| `influent_temperature` | °C | Abwassertemperatur ~ |
| `influent_ph` | – | pH-Wert ~ |
| `influent_conductivity` | µS/cm | Leitfähigkeit ~ |

### `primary_clarifier` – Vorklärung

| Metrik | Einheit | Bedeutung |
|---|---|---|
| `primary_clarifier_flow` | m³/h | Durchfluss ~ |
| `primary_clarifier_sludge_pump_running` | bool | Primärschlammabzug (stündlich ca. 12 min) |
| `primary_clarifier_sludge_flow` | m³/h | Primärschlamm |
| `primary_clarifier_surface_load` | m/h | Flächenbeschickung |

### `aeration_tank` – Belebungsbecken

| Metrik | Einheit | Bedeutung |
|---|---|---|
| `aeration_tank_dissolved_oxygen` | mg/l | Sauerstoff (Messwert, inkl. Sondendrift) ~ |
| `aeration_tank_do_setpoint` | mg/l | Sauerstoff-Sollwert (2,0) |
| `aeration_tank_air_flow` | Nm³/h | Luftmenge ~ |
| `aeration_tank_air_valve` | % | Stellung Luftregelklappe |
| `aeration_tank_ammonium` | mg/l | NH4-N im Becken ~ |
| `aeration_tank_nitrate` | mg/l | NO3-N im Becken ~ |
| `aeration_tank_mlss` | g/l | Trockensubstanz Belebtschlamm ~ |
| `aeration_tank_temperature` | °C | Beckentemperatur ~ |
| `aeration_tank_ph` | – | pH-Wert ~ |
| `aeration_tank_redox` | mV | Redoxpotenzial Denitrifikationszone ~ |
| `aeration_tank_recirculation_flow` | m³/h | interne Rezirkulation ~ |
| `aeration_tank_inflow` | m³/h | Zulauf zum Becken |

### `aeration_air` und `blower` – Belüftung

| Metrik | Einheit | Bedeutung |
|---|---|---|
| `aeration_air_header_pressure` | mbar | Druck in der Luftleitung ~ |
| `aeration_air_total_air_flow` | Nm³/h | gelieferte Luft gesamt ~ |
| `aeration_air_air_demand` | Nm³/h | angeforderte Luft (Summe der Sauerstoffregler) |
| `aeration_air_blowers_running` | Anzahl | laufende Gebläse |
| `blower_running` | bool | Gebläse läuft |
| `blower_air_flow` | Nm³/h | Luftmenge (Regelbereich 40–100 %) ~ |
| `blower_speed` | % | Drehzahl ~ |
| `blower_power` | kW | Leistungsaufnahme ~ |
| `blower_discharge_pressure` | mbar | Druck ~ |
| `blower_outlet_temperature` | °C | Austrittstemperatur ~ |
| `blower_operating_hours` | h | Betriebsstunden |
| `blower_starts` | Anzahl | Zähler der Starts |

### `clarifier` – Nachklärbecken

| Metrik | Einheit | Bedeutung |
|---|---|---|
| `clarifier_sludge_blanket` | m | Schlammspiegel ~ |
| `clarifier_inflow` | m³/h | Zulauf zum Becken |
| `clarifier_surface_load` | m/h | Flächenbeschickung |
| `clarifier_turbidity` | FNU | Trübung im Ablauf des Beckens ~ |
| `clarifier_ras_flow` | m³/h | Rücklaufschlamm ~ |
| `clarifier_sludge_volume_index` | ml/g | Schlammindex (ISV, Labor) |

### `effluent` – Ablauf

| Metrik | Einheit | Bedeutung |
|---|---|---|
| `effluent_flow` | m³/h | Ablaufmenge ~ |
| `effluent_cod` | mg/l | CSB ~ |
| `effluent_ammonium` | mg/l | NH4-N ~ |
| `effluent_nitrate` | mg/l | NO3-N ~ |
| `effluent_total_nitrogen` | mg/l | Nges ~ |
| `effluent_phosphate` | mg/l | PO4-P ~ |
| `effluent_phosphorus_total` | mg/l | Pges ~ |
| `effluent_tss` | mg/l | abfiltrierbare Stoffe ~ |
| `effluent_turbidity` | FNU | Trübung ~ |
| `effluent_temperature` | °C | Abwassertemperatur ~ |
| `effluent_ph` | – | pH-Wert ~ |

### `dosing` – Fällmitteldosierung

| Metrik | Einheit | Bedeutung |
|---|---|---|
| `dosing_dosing_flow` | l/h | Dosiermenge (Regelung auf 0,4 mg/l PO4-P) ~ |
| `dosing_pump_running` | bool | Dosierpumpe läuft |
| `dosing_specific_dose` | ml/m³ | Dosierung je m³ Abwasser |
| `dosing_tank_level` | % | Füllstand Vorratstank (Anlieferung unter 18 %) ~ |
| `dosing_delivery_active` | bool | Tankwagen-Anlieferung läuft |
| `dosing_operating_hours` | h | Betriebsstunden |

### `digester`, `gas_storage`, `chp` – Schlammfaulung und BHKW

| Metrik | Einheit | Bedeutung |
|---|---|---|
| `digester_temperature` | °C | Faulturmtemperatur (Sollwert 37,5) ~ |
| `digester_ph` | – | pH-Wert ~ |
| `digester_biogas_flow` | Nm³/h | Faulgasanfall ~ |
| `digester_methane` | % | Methangehalt ~ |
| `digester_level` | % | Füllstand ~ |
| `digester_sludge_feed` | m³/h | Beschickung (alle 2 h für 20 min) ~ |
| `gas_storage_fill_level` | % | Füllstand Gasspeicher ~ |
| `gas_storage_volume` | m³ | Gasvolumen |
| `gas_storage_flare_active` | bool | Fackel brennt (ab 96 %) |
| `gas_storage_flare_flow` | Nm³/h | über die Fackel verbranntes Gas |
| `chp_running` | bool | BHKW läuft |
| `chp_load` | % | Last (55–100 %) |
| `chp_electrical_power` | kW | elektrische Leistung ~ |
| `chp_thermal_power` | kW | thermische Leistung ~ |
| `chp_gas_flow` | Nm³/h | Gasverbrauch ~ |
| `chp_exhaust_temperature` | °C | Abgastemperatur ~ |
| `chp_operating_hours` | h | Betriebsstunden |
| `chp_starts` | Anzahl | Zähler der Starts |
| `chp_energy` | kWh | erzeugte elektrische Energie (Zähler) |

### `pump` – Pumpen

| Metrik | Einheit | Bedeutung |
|---|---|---|
| `pump_running` | bool | Pumpe läuft |
| `pump_flow` | m³/h | Fördermenge ~ |
| `pump_speed` | % | Drehzahl (Frequenzumrichter) ~ |
| `pump_motor_current` | A | Motorstrom, steigt bei Verzopfung ~ |
| `pump_vibration` | mm/s | Schwingung ~ |
| `pump_operating_hours` | h | Betriebsstunden |
| `pump_starts` | Anzahl | Zähler der Starts |

### `energy` – Stromzähler je Bereich

| Metrik | Einheit | Bedeutung |
|---|---|---|
| `energy_power` | kW | aktuelle Leistung ~ |
| `energy_energy` | kWh | Zählerstand |

## Alarme

Jeder Alarm ist eine eigene Zeitreihe `alarm_active` (bool) mit den Tags `alarm` (`<unit>.<code>`), `text` und `priority` (1 hoch, 2 mittel, 3 niedrig). Sie wird in jedem Zyklus gesendet, auch wenn der Alarm nicht aktiv ist.

| Klasse | Code | Meldung | Prio | Bedingung |
|---|---|---|---|---|
| `effluent` | CSB_GW, NH4_GW, NGES_GW, PGES_GW | Überwachungswert … überschritten | 1 | CSB > 75, NH4-N > 10, Nges > 13 (nur ab 12 °C), Pges > 1,0 mg/l |
| | CSB_VW, NH4_VW, NGES_VW, PGES_VW | … über 80 % des Überwachungswerts | 3 | 80 % der Werte oben |
| `pumping_station` | LAH | Pumpensumpf Niveau hoch | 2 | Niveau > 3,0 m |
| | QA | Mischwasserentlastung aktiv | 1 | Entlastung > 1 m³/h |
| `screen` | LDAH | Rechen Differenzstand hoch | 2 | > 25 cm |
| | XA | Rechen gestört / Umlaufgerinne | 1 | > 35 cm |
| `aeration_tank` | OAL | Sauerstoff niedrig | 2 | Messwert < 0,8 mg/l |
| | QAH | Ammonium im Becken hoch | 3 | NH4-N > 5 mg/l |
| `aeration_air` | FAL | Luftmangel | 1 | Bedarf > Gebläseleistung |
| `blower` | XA | Gebläse gestört | 2 | Gebläse nicht verfügbar |
| | TAH | Austrittstemperatur hoch | 2 | > 120 °C |
| `clarifier` | LAH | Schlammspiegel hoch | 2 | > 2,5 m |
| | LAHH | Schlammabtrieb | 1 | > 3,2 m |
| `dosing` | XA | Fällmitteldosierung gestört | 2 | Pumpe ausgefallen oder Tank leer |
| | LAL | Fällmittelvorrat niedrig | 2 | Tank < 15 % |
| `digester` | TAL | Faulturm Temperatur niedrig | 2 | < 35,5 °C |
| `gas_storage` | LAH | Gasspeicher fast voll | 3 | > 92 % |
| | QA | Gasfackel in Betrieb | 3 | Fackel brennt |
| `chp` | XA | BHKW gestört | 2 | BHKW nicht verfügbar |
| `pump` | XA | Pumpe gestört / in Reinigung | 2 | Pumpe nicht verfügbar |
| | IAH | Motorstrom hoch (Verzopfung) | 3 | Verzopfung > 50 % bei laufender Pumpe |

## Beispiel-Abfragen (MetricsQL)

```promql
# Ablaufwerte im Verhältnis zum Überwachungswert (1 = Grenzwert erreicht)
effluent_ammonium / 10
effluent_phosphorus_total / 1.0

# Spezifischer Stromverbrauch in kWh/m³ über den Tag
sum(increase(energy_energy[1d])) / sum(increase(plant_inflow_total[1d]))

# Mischwasserentlastung heute in m³
sum(increase(plant_overflow_total[1d]))

# Verdacht auf Sondendrift: Becken mit deutlich mehr Luft als der Durchschnitt
aeration_tank_air_flow / on () group_left avg(aeration_tank_air_flow) > 1.3

# Verzopfung: Strom je Drehzahl steigt
pump_motor_current{area="A100"} / pump_speed{area="A100"} and on (unit) pump_running == 1
```
