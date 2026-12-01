#!/usr/bin/env python3
"""
wwtp_metrics_gen.py - Metrik-Simulator für eine kommunale Kläranlage, wie Telegraf
                      (inputs.opcua) die Werte aus dem Prozessleitsystem liest, mit
                      Versand an VictoriaMetrics (Influx Line Protocol).

Simuliert wird eine Belebungsanlage mit Stickstoff- und Phosphorelimination und
Schlammfaulung (Standard 100.000 EW):

  A100 Zulauf          Zulaufpumpwerk PW101 (Pumpensumpf, Pumpen P101A-D mit FU),
                       Rechen RE101, Zulaufmessung ZU101, Mischwasserentlastung
  A200 Vorklärung      VK201 mit Primärschlammabzug
  A300 Biologie        Belebungsbecken BB301.. (Standard 4) mit Sauerstoffregelung,
                       Rezirkulationspumpen P301.., Gebläse GB301A/B/C, Luftnetz LV301
  A400 Nachklärung     Nachklärbecken NK401.. mit Rücklaufschlammpumpen,
                       Überschussschlammpumpe P490
  A500 Ablauf          Ablaufmessung AB501, Fällmitteldosierung FD501
  A600 Schlamm/Energie Faulturm FT601, Gasspeicher GS601 mit Fackel, BHKW BH601/BH602

Die Werte folgen vereinfachten Modellen: Trockenwetter-Tagesgang mit Wochenende,
Regenereignisse mit Verdünnung, Spülstoß und Abkühlung, Nitrifikation/Denitri-
fikation (Monod-Kinetik, Temperaturabhängigkeit), Sauerstoffeintrag über die
Belüftung mit PI-Regelung, Schlammspiegel abhängig von Flächenbeschickung und
Schlammindex, Phosphatfällung mit Regelung, Faulgas, Gasspeicher und BHKW.

Störfälle: Starkregen mit Mischwasserentlastung, Verzopfung der Zulaufpumpen,
Rechenstörung, Gebläse-Ausfall, Drift einer Sauerstoffsonde, Hemmung der
Nitrifikation (Industrieeinleitung), Blähschlamm, Ausfall der Fällmittel-
dosierung, BHKW-Störung, Sensorfehler.

Format wie Telegraf inputs.opcua: ein Wert je OPC-UA-Knoten, Messgröße = Anlagen-
klasse, Feld = Knotenname, Tags host, plant, area, unit, id (NodeId).
In VictoriaMetrics z.B. aeration_tank_ammonium{unit="BB301"}, effluent_cod{unit="AB501"}.

Nur Python-Standardbibliothek (Python >= 3.9).

Beispiele:
  ./wwtp_metrics_gen.py --url http://victoriametrics:8428
  ./wwtp_metrics_gen.py --backfill 1440 --pe 250000 --lanes 6
  ./wwtp_metrics_gen.py --stdout --no-send
"""

from __future__ import annotations

import argparse
import base64
import gzip
import json
import logging
import math
import os
import random
import signal
import sys
import time
import urllib.error
import urllib.request

log = logging.getLogger("wwtp-metrics-gen")

HOUR = 3600.0
DAY = 86400.0

# Überwachungswerte im Ablauf (Größenklasse 5, AbwV Anhang 1), mg/l
LIMITS = {"cod": 75.0, "ammonium": 10.0, "total_nitrogen": 13.0, "phosphorus_total": 1.0}


def clamp(x: float, lo: float, hi: float) -> float:
    return lo if x < lo else hi if x > hi else x


def lag(value: float, target: float, dt: float, tau: float) -> float:
    return value + (target - value) * (1.0 - math.exp(-dt / tau))


def fmt_ts(ts: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))


# ---------------------------------------------------------------------------
# Basisklasse
# ---------------------------------------------------------------------------

class Unit:
    measurement = ""
    STATE: tuple[str, ...] = ()
    NOISE: dict[str, float] = {}

    def __init__(self, sim: "WWTP", area: str, name: str):
        self.sim, self.area, self.name = sim, area, name
        self.rnd = sim.rnd

    def substep(self, dt: float) -> None:
        pass

    def fields(self) -> dict:
        return {}

    def alarms(self) -> list[tuple[str, str, int, bool]]:
        return []

    def get_state(self) -> dict:
        return {k: getattr(self, k) for k in self.STATE}

    def set_state(self, d: dict) -> None:
        for k in self.STATE:
            if k in d:
                setattr(self, k, d[k])


# ---------------------------------------------------------------------------
# Pumpen (mit Frequenzumrichter)
# ---------------------------------------------------------------------------

class Pump(Unit):
    measurement = "pump"
    STATE = ("hours", "starts", "clog", "repair_until")
    NOISE = {"flow": 0.006, "motor_current": 0.2, "speed": 0.3, "vibration": 0.1}

    def __init__(self, sim, area, name, cap: float, i_rated: float, clogs: bool = False):
        super().__init__(sim, area, name)
        self.cap, self.i_rated, self.clogs = cap, i_rated, clogs
        self.running = False
        self.flow = 0.0
        self.hours = self.rnd.uniform(3_000, 50_000)
        self.starts = self.rnd.randint(200, 20_000)
        self.clog = 0.0                # Verzopfung 0..1
        self.clog_rate = 0.0
        self.repair_until = 0.0
        self.vib_base = self.rnd.uniform(1.2, 2.4)

    @property
    def available(self) -> bool:
        return self.sim.ts >= self.repair_until

    @property
    def max_flow(self) -> float:
        return self.cap * (1 - 0.45 * self.clog)

    def set_running(self, on: bool) -> None:
        if on and not self.running:
            self.starts += 1
        self.running = on
        if not on:
            self.flow = 0.0

    def trip(self, reason: str, repair_h: float) -> None:
        self.set_running(False)
        self.repair_until = self.sim.ts + repair_h * HOUR
        log.info("%s Störung %s: %s", fmt_ts(self.sim.ts), self.name, reason)

    @property
    def speed(self) -> float:
        if not self.running:
            return 0.0
        return clamp(35 + 65 * self.flow / max(self.max_flow, 1e-6), 35, 100)

    def current(self) -> float:
        if not self.running:
            return 0.0
        s = self.speed / 100
        return self.i_rated * (0.12 + 0.88 * s ** 3) * (1 + 0.35 * self.clog)

    def power_kw(self) -> float:
        return math.sqrt(3) * 0.4 * self.current() * 0.85

    def substep(self, dt):
        if self.running:
            self.hours += dt / HOUR
            if self.clogs:
                self.clog = min(1.0, self.clog + self.clog_rate * dt)
                if self.clog >= 1.0:
                    self.clog_rate = 0.0
                    self.clog = 0.0
                    self.trip("Verzopfung - Reinigung", self.rnd.uniform(0.5, 2))

    def fields(self):
        return {"running": self.running, "flow": self.flow, "speed": self.speed,
                "motor_current": self.current(),
                "vibration": (self.vib_base * (0.6 + 0.4 * self.speed / 100) + 4 * self.clog) if self.running else 0.05,
                "operating_hours": round(self.hours, 3), "starts": self.starts}

    def alarms(self):
        return [("XA", "Pumpe gestört / in Reinigung", 2, not self.available),
                ("IAH", "Motorstrom hoch (Verzopfung)", 3, self.clog > 0.5 and self.running)]


# ---------------------------------------------------------------------------
# A100 Zulauf
# ---------------------------------------------------------------------------

class PumpStation(Unit):
    """Zulaufpumpwerk mit Pumpensumpf. Pumpen folgen dem Zulauf (Niveauregelung)."""
    measurement = "pumping_station"
    STATE = ("level",)
    NOISE = {"wet_well_level": 0.01, "inflow": 4.0, "overflow_flow": 2.0}
    AREA = 60.0                     # Grundfläche Pumpensumpf m²

    def __init__(self, sim, area, name, pumps: list[Pump]):
        super().__init__(sim, area, name)
        self.pumps = pumps
        self.level = 2.0
        self.inflow = self.pumped = self.overflow = 0.0

    def substep(self, dt):
        sim = self.sim
        self.inflow = sim.q_in
        # Niveauregelung: Sollniveau 2,0 m, Förderung = Zulauf + Korrektur
        demand = max(0.0, self.inflow + 400 * (self.level - 2.0))
        avail = [p for p in self.pumps if p.available]
        avail.sort(key=lambda p: (not p.running, p.hours))
        # höchstens 3 Pumpen gleichzeitig, die vierte ist Reserve
        n_need = min(len(avail), 3, max(1, math.ceil(demand / (0.9 * self.pumps[0].cap)))) if demand > 1 else 0
        for i, p in enumerate(avail):
            p.set_running(i < n_need)
        run = [p for p in avail if p.running]
        cap = sum(p.max_flow for p in run)
        q = min(demand, cap)
        for p in run:
            p.flow = q * p.max_flow / cap if cap else 0.0
        for p in self.pumps:
            p.substep(dt)
        self.pumped = q
        self.level += (self.inflow - q) * dt / HOUR / self.AREA
        # Überlauf ab 3,6 m: Mischwasserentlastung
        self.overflow = 0.0
        if self.level > 3.6:
            self.overflow = (self.level - 3.6) * self.AREA * HOUR / dt
            self.level = 3.6
        self.level = max(self.level, 0.4)

    def fields(self):
        return {"wet_well_level": self.level, "inflow": self.inflow, "pumped_flow": self.pumped,
                "overflow_flow": self.overflow, "overflow_active": self.overflow > 1,
                "pumps_running": sum(p.running for p in self.pumps)}

    def alarms(self):
        return [("LAH", "Pumpensumpf Niveau hoch", 2, self.level > 3.0),
                ("QA", "Mischwasserentlastung aktiv", 1, self.overflow > 1)]


class Screen(Unit):
    measurement = "screen"
    STATE = ("cycles",)
    NOISE = {"differential_level": 0.3}

    def __init__(self, sim, area, name):
        super().__init__(sim, area, name)
        self.dl = 4.0                       # Differenzwasserstand cm
        self.cycles = self.rnd.randint(10_000, 200_000)
        self.clean_left = 0.0
        self.jam_until = 0.0
        self.screenings = 0.0               # Rechengut m³ (Container)

    def substep(self, dt):
        sim = self.sim
        jam = sim.ts < self.jam_until
        if self.clean_left > 0 and not jam:
            self.clean_left -= dt
            self.dl = max(3.0, self.dl - 0.25 * dt)
        else:
            load = sim.q_plant / sim.q_mean * (1 + 2.5 * sim.flush)
            self.dl += 0.0018 * load * dt
            if self.dl > 14 and not jam:
                self.clean_left = 90.0
                self.cycles += 1
                self.screenings += 0.012 * (1 + sim.flush)
        self.dl = min(self.dl, 45.0)
        if self.screenings > 10:
            self.screenings = 0.0           # Container gewechselt

    @property
    def bypass(self) -> bool:
        return self.dl > 35

    def fields(self):
        return {"differential_level": self.dl, "running": self.clean_left > 0, "cycles": self.cycles,
                "bypass_active": self.bypass, "container_level": 10 * self.screenings}

    def alarms(self):
        return [("LDAH", "Rechen Differenzstand hoch", 2, self.dl > 25),
                ("XA", "Rechen gestört / Umlaufgerinne", 1, self.bypass)]


class Influent(Unit):
    """Zulaufmessung nach Rechen (Online-Analytik)."""
    measurement = "influent"
    NOISE = {"flow": 4.0, "cod": 8.0, "ammonium": 0.4, "phosphorus_total": 0.1, "tss": 6.0,
             "temperature": 0.05, "ph": 0.02, "conductivity": 8.0}

    def fields(self):
        s = self.sim
        return {"flow": s.q_plant, "cod": s.cod_in, "ammonium": s.nh4_in, "phosphorus_total": s.p_in,
                "tss": s.tss_in, "temperature": s.t_water, "ph": s.ph_in, "conductivity": s.cond_in}


class PrimaryClarifier(Unit):
    measurement = "primary_clarifier"
    STATE = ("next_pump",)
    NOISE = {"flow": 4.0}

    def __init__(self, sim, area, name):
        super().__init__(sim, area, name)
        self.next_pump = sim.ts + self.rnd.uniform(0, HOUR)
        self.pump_until = 0.0

    def substep(self, dt):
        sim = self.sim
        if sim.ts >= self.next_pump:
            self.pump_until = sim.ts + 12 * 60 * (sim.pe / 100_000) ** 0.3
            self.next_pump = sim.ts + HOUR
        sim.primary_sludge = 28.0 * sim.pe / 100_000 if sim.ts < self.pump_until else 0.0

    def fields(self):
        s = self.sim
        return {"flow": s.q_plant, "sludge_pump_running": s.primary_sludge > 0, "sludge_flow": s.primary_sludge,
                "surface_load": s.q_plant / (s.pe / 100_000 * 1800)}


# ---------------------------------------------------------------------------
# A300 Biologie
# ---------------------------------------------------------------------------

class AerationTank(Unit):
    measurement = "aeration_tank"
    STATE = ("nh4", "no3", "do", "x", "integ", "temp", "inhib", "probe_offset")
    NOISE = {"dissolved_oxygen": 0.03, "ammonium": 0.04, "nitrate": 0.08, "mlss": 0.02, "temperature": 0.03,
             "ph": 0.01, "redox": 2.0, "air_flow": 15.0, "recirculation_flow": 5.0}
    V = 3500.0          # m³ je Becken bei 100.000 EW
    DO_SP = 2.0
    KP, TI = 900.0, 600.0

    def __init__(self, sim, area, name):
        super().__init__(sim, area, name)
        self.v = self.V * sim.pe / 100_000 * 4 / sim.args.lanes
        self.air_max = 6500.0 * sim.pe / 100_000 * 4 / sim.args.lanes
        self.nh4, self.no3, self.do, self.x = 1.0, 8.0, 2.0, 3.5 + self.rnd.uniform(-0.2, 0.2)
        self.integ = 0.45 * self.air_max
        self.air = self.integ
        self.temp = sim.t_water
        self.inhib = 1.0               # 1 = keine Hemmung
        self.probe_offset = 0.0        # Drift der Sauerstoffsonde (mg/l)
        self.probe_drift = 0.0
        self.probe_clean_at = 0.0
        self.q = 0.0
        self.our = 0.0
        self.r_nit = 0.0

    @property
    def do_measured(self) -> float:
        return max(0.0, self.do + self.probe_offset)

    def demand_air(self, dt):
        e = self.DO_SP - self.do_measured
        u = self.KP * e + self.integ
        lo, hi = 0.12 * self.air_max, self.air_max
        if lo < u < hi or (u >= hi and e < 0) or (u <= lo and e > 0):
            self.integ = clamp(self.integ + self.KP * e * dt / self.TI, lo, hi)
        return clamp(u, lo, hi)

    def substep(self, dt):
        sim = self.sim
        h = dt / HOUR
        self.q = sim.q_plant / sim.args.lanes
        d = self.q / self.v                                   # Verdünnungsrate 1/h
        self.temp = lag(self.temp, sim.t_water, dt, 3 * HOUR)
        th = 1.1 ** (self.temp - 15)
        self.inhib = lag(self.inhib, 1.0, dt, sim.inhib_recovery)
        self.probe_offset = max(-1.6, self.probe_offset + self.probe_drift * dt)
        s_in = sim.cod_in * 0.68                              # CSB nach Vorklärung
        nh4_in = sim.nh4_in * 1.12 * 0.78                     # + Ammonifikation, - Einbau in den Schlamm
        self.r_nit = 10.0 * th * self.nh4 / (0.8 + self.nh4) * self.do / (0.6 + self.do) * self.inhib * self.x / 3.5
        # vorgeschaltete Denitrifikation: Anteil des nitrifizierten N, begrenzt durch das C-Angebot
        eta = clamp(0.75 + 0.008 * (self.temp - 12), 0.65, 0.85) * min(1.0, s_in / 300) * (0.4 if not sim.recirc_ok(self) else 1.0)
        r_dn = eta * self.r_nit * self.no3 / (0.3 + self.no3)
        self.nh4 = max(0.02, self.nh4 + (d * (nh4_in - self.nh4) - self.r_nit) * h)
        self.no3 = max(0.1, self.no3 + (-d * self.no3 + self.r_nit - r_dn) * h)
        our_c = 0.45 * d * s_in * 0.9 * (1 - 0.35 * min(1.0, r_dn / 3))
        self.our = our_c + 4.57 * self.r_nit + 5.0 * self.x / 3.5 * th
        kla = self.air / (650.0 * self.v / self.V)
        do_sat = 14.6 - 0.39 * self.temp + 0.007 * self.temp ** 2
        do_sat *= 0.82                                         # Alpha-/Beta-Faktor
        self.do = clamp(self.do + (kla * (do_sat - self.do) - self.our) * h, 0.0, do_sat)
        # Belebtschlamm: bei Regen Verlagerung in die Nachklärung
        x_t = 3.5 * (1 - 0.14 * sim.storm_frac)
        self.x = lag(self.x, x_t, dt, 2 * HOUR)

    def fields(self):
        sim = self.sim
        return {
            "dissolved_oxygen": self.do_measured,
            "do_setpoint": self.DO_SP,
            "air_flow": self.air,
            "air_valve": clamp(100 * self.air / self.air_max, 0, 100),
            "ammonium": self.nh4,
            "nitrate": self.no3,
            "mlss": self.x,
            "temperature": self.temp,
            "ph": 7.15 - 0.012 * self.r_nit - 0.25 * (1 - self.inhib) + 0.05 * math.sin(sim.ts / 9000),
            "redox": -110 + 11 * self.no3 + 25 * min(self.do, 2),
            "recirculation_flow": 3.0 * sim.q_mean / sim.args.lanes if sim.recirc_ok(self) else 0.0,
            "inflow": self.q,
        }

    def alarms(self):
        return [("OAL", "Sauerstoff niedrig", 2, self.do_measured < 0.8),
                ("QAH", "Ammonium im Becken hoch", 3, self.nh4 > 5)]


class Blower(Unit):
    measurement = "blower"
    STATE = ("hours", "starts", "repair_until")
    NOISE = {"air_flow": 20.0, "power": 0.8, "speed": 0.2, "discharge_pressure": 2.0, "outlet_temperature": 0.2}

    def __init__(self, sim, area, name, cap: float):
        super().__init__(sim, area, name)
        self.cap = cap
        self.running = False
        self.air = 0.0
        self.hours = self.rnd.uniform(5_000, 60_000)
        self.starts = self.rnd.randint(100, 5_000)
        self.repair_until = 0.0
        self.out_t = sim.ambient + 10

    @property
    def available(self):
        return self.sim.ts >= self.repair_until

    def substep(self, dt):
        if self.running:
            self.hours += dt / HOUR
        room = max(self.sim.ambient, 5) + 10
        self.out_t = lag(self.out_t, room + (55 + 25 * self.air / self.cap if self.running else 0), dt, 300)

    def power_kw(self):
        return 8 + self.air * 0.024 * (self.sim.air_pressure / 650) if self.running else 0.0

    def fields(self):
        return {"running": self.running, "air_flow": self.air,
                "speed": 40 + 60 * clamp((self.air - 0.4 * self.cap) / (0.6 * self.cap), 0, 1) if self.running else 0.0,
                "power": self.power_kw(), "discharge_pressure": self.sim.air_pressure if self.running else 0.0,
                "outlet_temperature": self.out_t, "operating_hours": round(self.hours, 3), "starts": self.starts}

    def alarms(self):
        return [("XA", "Gebläse gestört", 2, not self.available),
                ("TAH", "Gebläse Austrittstemperatur hoch", 2, self.out_t > 120)]


class AirSystem(Unit):
    """Luftverteilung: Gebläse nach Gesamtbedarf zu-/abschalten, Begrenzung bei Mangel."""
    measurement = "aeration_air"
    NOISE = {"header_pressure": 2.0, "total_air_flow": 30.0}

    def __init__(self, sim, area, name, blowers: list[Blower]):
        super().__init__(sim, area, name)
        self.blowers = blowers
        self.demand = self.supply = 0.0
        self.n_target = 2
        self.n_since = 0.0

    def substep(self, dt):
        sim = self.sim
        demands = [t.demand_air(dt) for t in sim.tanks]
        self.demand = sum(demands)
        avail = sorted([b for b in self.blowers if b.available], key=lambda b: (not b.running, b.hours))
        cap1 = self.blowers[0].cap
        need = max(1, math.ceil(self.demand / (0.92 * cap1)))
        # Hysterese gegen Takten: Gebläse frühestens nach 15 min wieder abschalten
        if need > self.n_target or (need < self.n_target and sim.ts - self.n_since > 900
                                    and self.demand < (self.n_target - 1) * 0.8 * cap1):
            self.n_target = need
            self.n_since = sim.ts
        for i, b in enumerate(avail):
            on = i < self.n_target
            if on and not b.running:
                b.starts += 1
            b.running = on
        for b in self.blowers:
            if not b.available:
                b.running = False
        run = [b for b in self.blowers if b.running]
        cap = sum(b.cap for b in run)
        lo = sum(0.4 * b.cap for b in run)
        self.supply = clamp(self.demand, lo, cap) if run else 0.0
        f = self.supply / self.demand if self.demand > 0 else 0.0
        for t, dmd in zip(sim.tanks, demands):
            t.air = dmd * f
        for b in self.blowers:
            b.air = self.supply / len(run) if b.running else 0.0
            b.substep(dt)
        sim.air_pressure = 610 + 80 * (self.supply / max(cap1 * len(self.blowers), 1)) ** 2 + 6 * math.sin(sim.ts / 700)

    def fields(self):
        return {"header_pressure": self.sim.air_pressure, "total_air_flow": self.supply,
                "air_demand": self.demand, "blowers_running": sum(b.running for b in self.blowers)}

    def alarms(self):
        return [("FAL", "Luftmangel (Bedarf > Gebläseleistung)", 1, self.demand > self.supply * 1.03 + 50)]


# ---------------------------------------------------------------------------
# A400 Nachklärung
# ---------------------------------------------------------------------------

class SecondaryClarifier(Unit):
    measurement = "clarifier"
    STATE = ("blanket",)
    NOISE = {"sludge_blanket": 0.03, "turbidity": 0.1, "ras_flow": 3.0}
    AREA = 1250.0       # m² je Becken bei 100.000 EW und 2 Becken

    def __init__(self, sim, area, name, ras: Pump):
        super().__init__(sim, area, name)
        self.ras = ras
        self.area_m2 = self.AREA * sim.pe / 100_000 * 2 / sim.n_clar
        self.blanket = 1.0
        self.q = 0.0
        self.tss = 6.0

    def substep(self, dt):
        sim = self.sim
        self.q = sim.q_plant / sim.n_clar
        qa = self.q / self.area_m2                              # Flächenbeschickung m/h
        x = sum(t.x for t in sim.tanks) / len(sim.tanks)
        sv = (sim.svi / 120) ** 1.3 * (x / 3.5)                  # Schlammvolumen relativ
        target = 0.2 + 0.45 * sv ** 1.3 + 2.7 * (qa / 1.6) ** 1.4 * sv
        if not self.ras.running:
            target += 1.6                                       # ohne Rücklaufschlamm steigt der Spiegel
        self.blanket = lag(self.blanket, clamp(target, 0.3, 4.5), dt, 2700)
        self.tss = 4.0 + 1.2 * qa + 30 * max(0.0, self.blanket - 2.3) ** 2
        # Rücklaufschlamm: 75 % des mittleren Trockenwetterzuflusses, bei Regen mehr
        ras_q = min(self.ras.cap, 0.75 * sim.q_mean / sim.n_clar + 0.25 * max(0, self.q - sim.q_mean / sim.n_clar))
        if self.ras.available:
            self.ras.set_running(True)
            self.ras.flow = ras_q
        self.ras.substep(dt)

    def fields(self):
        return {"sludge_blanket": self.blanket, "inflow": self.q, "surface_load": self.q / self.area_m2,
                "turbidity": 0.55 * self.tss, "ras_flow": self.ras.flow if self.ras.running else 0.0,
                "sludge_volume_index": self.sim.svi}

    def alarms(self):
        return [("LAH", "Schlammspiegel hoch", 2, self.blanket > 2.5),
                ("LAHH", "Schlammabtrieb", 1, self.blanket > 3.2)]


# ---------------------------------------------------------------------------
# A500 Ablauf
# ---------------------------------------------------------------------------

class Dosing(Unit):
    measurement = "dosing"
    STATE = ("tank", "hours", "integ")
    NOISE = {"dosing_flow": 0.3, "tank_level": 0.1}
    TANK = 30.0         # m³ Fällmittel

    def __init__(self, sim, area, name):
        super().__init__(sim, area, name)
        self.tank = self.rnd.uniform(35, 90)
        self.flow = 50.0
        self.integ = 0.07
        self.fail_until = 0.0
        self.hours = self.rnd.uniform(2_000, 30_000)
        self.delivery = False

    @property
    def ok(self):
        return self.sim.ts >= self.fail_until and self.tank > 1

    def substep(self, dt):
        sim = self.sim
        # Mengenproportional + PI auf Phosphat im Ablauf (Sollwert 0,4 mg/l)
        e = sim.po4 - 0.4
        if self.ok:                                             # kein Aufintegrieren bei Ausfall
            self.integ = clamp(self.integ + 0.002 * e * dt / 600, 0.01, 0.15)
        spec = clamp(self.integ + 0.03 * e, 0.0, 0.2)
        self.flow = spec * sim.q_plant if self.ok else 0.0
        if self.ok:
            self.hours += dt / HOUR
        self.tank = max(0.0, self.tank - self.flow / 1000 * dt / HOUR / self.TANK * 100)
        if self.tank < 18 and not self.delivery:
            self.delivery = True
        if self.delivery:
            self.tank = min(92.0, self.tank + 25 / self.TANK * 100 * dt / HOUR)   # Tankwagen 25 m³/h
            if self.tank >= 92:
                self.delivery = False
        sim.dose_spec = self.flow / max(sim.q_plant, 1)

    def fields(self):
        return {"dosing_flow": self.flow, "pump_running": self.flow > 0, "specific_dose": 1000 * self.sim.dose_spec,
                "tank_level": self.tank, "delivery_active": self.delivery, "operating_hours": round(self.hours, 3)}

    def alarms(self):
        return [("XA", "Fällmitteldosierung gestört", 2, not self.ok),
                ("LAL", "Fällmittelvorrat niedrig", 2, self.tank < 15)]


class Effluent(Unit):
    measurement = "effluent"
    NOISE = {"flow": 4.0, "cod": 0.6, "ammonium": 0.04, "nitrate": 0.08, "total_nitrogen": 0.1,
             "phosphate": 0.01, "phosphorus_total": 0.015, "tss": 0.3, "turbidity": 0.1, "temperature": 0.03,
             "ph": 0.01}

    def fields(self):
        sim = self.sim
        q = sum(t.q for t in sim.tanks) or 1.0
        nh4 = sum(t.nh4 * t.q for t in sim.tanks) / q
        no3 = sum(t.no3 * t.q for t in sim.tanks) / q
        tss = sum(c.tss * c.q for c in sim.clarifiers) / max(sum(c.q for c in sim.clarifiers), 1)
        inh = sum(t.inhib for t in sim.tanks) / len(sim.tanks)
        cod = 19 + 0.012 * sim.cod_in + 0.9 * tss + 8 * (1 - inh)
        return {"flow": sim.q_plant, "cod": cod, "ammonium": nh4, "nitrate": no3,
                "total_nitrogen": nh4 + no3 + 1.4 + 0.06 * tss, "phosphate": sim.po4,
                "phosphorus_total": sim.po4 + 0.022 * tss, "tss": tss, "turbidity": 0.55 * tss,
                "temperature": sum(t.temp for t in sim.tanks) / len(sim.tanks),
                "ph": 7.25 - 0.1 * (1 - inh)}

    def alarms(self):
        f = self.fields()
        out = []
        for k, txt in (("cod", "CSB"), ("ammonium", "NH4-N"), ("total_nitrogen", "Nges"), ("phosphorus_total", "Pges")):
            lim = LIMITS[k]
            code = {"cod": "CSB", "ammonium": "NH4", "total_nitrogen": "NGES", "phosphorus_total": "PGES"}[k]
            applies = not (k == "total_nitrogen" and f["temperature"] < 12)     # Nges gilt ab 12 °C
            out.append((code + "_GW", f"Überwachungswert {txt} überschritten", 1, applies and f[k] > lim))
            out.append((code + "_VW", f"{txt} über 80 % des Überwachungswerts", 3, applies and f[k] > 0.8 * lim))
        return out


# ---------------------------------------------------------------------------
# A600 Schlammbehandlung und Energie
# ---------------------------------------------------------------------------

class Digester(Unit):
    measurement = "digester"
    STATE = ("temp", "gas")
    NOISE = {"temperature": 0.05, "ph": 0.01, "biogas_flow": 2.0, "methane": 0.15, "level": 0.1, "sludge_feed": 0.2}

    def __init__(self, sim, area, name):
        super().__init__(sim, area, name)
        self.temp = 37.4
        self.nominal = 190.0 * sim.pe / 100_000           # Nm³/h Faulgas
        self.gas = self.nominal
        self.feed = 0.0

    def substep(self, dt):
        sim = self.sim
        # Beschickung alle 2 h für 20 min (Primär- und Überschussschlamm, eingedickt)
        cyc = (sim.ts % (2 * HOUR)) < 20 * 60
        self.feed = 36.0 * sim.pe / 100_000 if cyc else 0.0
        heat_ok = any(c.running for c in sim.chps) or sim.ambient > 12
        t_target = 37.5 if heat_ok else 37.5 - 2.5
        self.temp = lag(self.temp, t_target, dt, 10 * HOUR if not heat_ok else 3 * HOUR)
        temp_f = clamp(1 - 0.08 * (37.5 - self.temp), 0.5, 1.05)
        target = self.nominal * temp_f * (1.12 if cyc else 0.97) * (1 + 0.08 * math.sin(sim.ts / 40000))
        self.gas = lag(self.gas, target, dt, 1800)

    def fields(self):
        return {"temperature": self.temp, "ph": 7.25 - 0.02 * (37.5 - self.temp), "biogas_flow": self.gas,
                "methane": 63.5 - 0.6 * (37.5 - self.temp) + 0.4 * math.sin(self.sim.ts / 25000),
                "level": 86.0 + 1.5 * (self.feed > 0), "sludge_feed": self.feed}

    def alarms(self):
        return [("TAL", "Faulturm Temperatur niedrig", 2, self.temp < 35.5)]


class GasStorage(Unit):
    measurement = "gas_storage"
    STATE = ("fill",)
    NOISE = {"fill_level": 0.2}

    def __init__(self, sim, area, name):
        super().__init__(sim, area, name)
        self.cap = 1500.0 * sim.pe / 100_000
        self.fill = self.rnd.uniform(35, 65)
        self.flare = 0.0

    def substep(self, dt):
        sim = self.sim
        use = sum(c.gas for c in sim.chps)
        self.fill += (sim.digester.gas - use - self.flare) * dt / HOUR / self.cap * 100
        if self.fill > 96:
            self.flare = sim.digester.gas * 1.2
        elif self.fill < 90:
            self.flare = 0.0
        self.fill = clamp(self.fill, 0.0, 100.0)

    def fields(self):
        return {"fill_level": self.fill, "volume": self.fill / 100 * self.cap, "flare_active": self.flare > 0,
                "flare_flow": self.flare}

    def alarms(self):
        return [("LAH", "Gasspeicher fast voll", 3, self.fill > 92),
                ("QA", "Gasfackel in Betrieb", 3, self.flare > 0)]


class CHP(Unit):
    measurement = "chp"
    STATE = ("hours", "starts", "kwh", "repair_until")
    NOISE = {"electrical_power": 1.5, "thermal_power": 2.0, "gas_flow": 0.8, "exhaust_temperature": 1.0}

    def __init__(self, sim, area, name):
        super().__init__(sim, area, name)
        self.p_nom = 260.0 * sim.pe / 100_000           # kW elektrisch
        self.gas_nom = self.p_nom / 0.38 / 6.3           # Nm³/h bei 6,3 kWh/Nm³ (63 % CH4)
        self.running = False
        self.load = 0.0
        self.hours = self.rnd.uniform(10_000, 70_000)
        self.starts = self.rnd.randint(500, 4_000)
        self.kwh = self.rnd.uniform(1e6, 1e7)
        self.repair_until = 0.0
        self.gas = 0.0
        self.exhaust = sim.ambient

    @property
    def available(self):
        return self.sim.ts >= self.repair_until

    def substep(self, dt):
        if self.running:
            self.hours += dt / HOUR
            self.kwh += self.power() * dt / HOUR
        self.gas = self.gas_nom * self.load if self.running else 0.0
        self.exhaust = lag(self.exhaust, 120 + 330 * self.load if self.running else self.sim.ambient + 10, dt, 300)

    def power(self):
        return self.p_nom * self.load if self.running else 0.0

    def fields(self):
        return {"running": self.running, "load": 100 * self.load if self.running else 0.0,
                "electrical_power": self.power(), "thermal_power": self.power() * 1.25, "gas_flow": self.gas,
                "exhaust_temperature": self.exhaust, "operating_hours": round(self.hours, 3),
                "starts": self.starts, "energy": round(self.kwh, 2)}

    def alarms(self):
        return [("XA", "BHKW gestört", 2, not self.available)]


def chp_control(sim, dt):
    """Gasspeicher-geführte Fahrweise: Leistung folgt Gasanfall, Zu-/Abschalten mit Hysterese."""
    gs = sim.storage
    chps = sorted(sim.chps, key=lambda c: (not c.available, c.hours))
    avail = [c for c in chps if c.available]
    run = [c for c in avail if c.running]
    for c in sim.chps:
        if not c.available:
            c.running = False
    if len(run) < 2 and gs.fill > 65 and len(avail) > len(run):
        c = next(c for c in avail if not c.running)
        c.running, c.starts = True, c.starts + 1
    elif len(run) == 0 and gs.fill > 30 and avail:
        avail[0].running, avail[0].starts = True, avail[0].starts + 1
    elif len(run) == 2 and gs.fill < 30:
        max(run, key=lambda c: c.hours).running = False
    elif len(run) == 1 and gs.fill < 10:
        run[0].running = False
    run = [c for c in sim.chps if c.running]
    if run:
        want = sim.digester.gas + 6.0 * (gs.fill - 50) * gs.cap / 1500
        each = clamp(want / len(run) / run[0].gas_nom, 0.55, 1.0)
        for c in run:
            c.load = lag(c.load, each, dt, 120) if c.load else 0.6
    for c in sim.chps:
        if not c.running:
            c.load = 0.0
        c.substep(dt)


class EnergyMeter(Unit):
    measurement = "energy"
    STATE = ("kwh",)
    NOISE = {"power": 1.5}

    def __init__(self, sim, area, name, base_kw: float, parts):
        super().__init__(sim, area, name)
        self.base, self.parts = base_kw, parts
        self.kwh = self.rnd.uniform(1e6, 2e7)
        self.kw = base_kw

    def substep(self, dt):
        self.kw = self.base + sum(f() for f in self.parts)
        self.kwh += self.kw * dt / HOUR

    def fields(self):
        return {"power": self.kw, "energy": round(self.kwh, 2)}


class PlantSummary(Unit):
    measurement = "plant"
    STATE = ("rain_total", "overflow_total", "inflow_total")
    NOISE = {"rain_intensity": 0.02}

    def __init__(self, sim, area, name):
        super().__init__(sim, area, name)
        self.rain_total = self.rnd.uniform(200, 900)
        self.overflow_total = self.rnd.uniform(1e4, 2e5)
        self.inflow_total = self.rnd.uniform(5e7, 2e8)

    def substep(self, dt):
        s = self.sim
        self.rain_total += s.rain * dt / HOUR
        self.overflow_total += s.station.overflow * dt / HOUR
        self.inflow_total += s.q_plant * dt / HOUR

    def fields(self):
        s = self.sim
        cons = sum(m.kw for m in s.meters)
        gen = sum(c.power() for c in s.chps)
        return {"rain_intensity": s.rain, "rain_total": round(self.rain_total, 2),
                "ambient_temperature": s.ambient, "dry_weather": s.storm_frac < 0.05,
                "inflow_total": round(self.inflow_total, 1), "overflow_total": round(self.overflow_total, 1),
                "power_consumption": cons, "power_generation": gen, "grid_import": max(0.0, cons - gen),
                "self_sufficiency": 100 * min(1.0, gen / cons) if cons else 0.0,
                "alarms_active": s.alarm_count, "population_equivalent": s.pe}


# ---------------------------------------------------------------------------
# Anlage
# ---------------------------------------------------------------------------

class WWTP:
    DT = 2.0

    def __init__(self, args, start_ts: float):
        self.args = args
        self.rnd = random.Random(args.seed)
        rnd = self.rnd
        self.ts = start_ts
        self.pe = args.pe
        self.q_mean = 0.0095 * self.pe                       # m³/h Trockenwetter (inkl. Fremdwasser)
        self.weather = 0.0
        self.ambient = self._ambient()
        self.rain = 0.0
        self.rain_event: tuple[float, float, float] | None = None   # Beginn, Dauer, Spitze
        self.storm_q = 0.0
        self.storm_frac = 0.0
        self.flush = 0.0
        self._rising = False
        self._last_storm = 0.0
        self.rain_cool = 0.0
        self.t_water = self._t_dry()
        self.q_in = self.q_plant = self.q_mean
        self.cod_in = 520.0
        self.nh4_in = 40.0
        self.p_in = 7.5
        self.tss_in = 300.0
        self.ph_in = 7.6
        self.cond_in = 1100.0
        self.tox_until = 0.0
        self.inhib_recovery = 6 * HOUR
        self.svi = 115.0
        self.svi_target = 115.0
        self.svi_event_until = 0.0
        self.po4 = 0.4
        self.dose_spec = 0.05
        self.air_pressure = 640.0
        self.primary_sludge = 0.0
        self.alarm_count = 0
        self.faults: dict[tuple[str, str], tuple[float, str]] = {}
        self.freeze_values: dict[tuple[str, str], float] = {}
        f = self.pe / 100_000
        lanes = args.lanes
        self.n_clar = max(1, lanes // 2)
        # Tagesgang normieren
        self._dw_norm = 1.0
        self._dw_norm = sum(self._dw_shape(h / 4, False) for h in range(96)) / 96

        # A100
        qmax = 2.6 * self.q_mean
        self.inpumps = [Pump(self, "A100", f"P101{c}", qmax / 3, 95 * f, clogs=True) for c in "ABCD"]
        self.station = PumpStation(self, "A100", "PW101", self.inpumps)
        self.screen = Screen(self, "A100", "RE101")
        self.influent = Influent(self, "A100", "ZU101")
        # A200
        self.primary = PrimaryClarifier(self, "A200", "VK201")
        # A300
        self.tanks = [AerationTank(self, "A300", f"BB3{i:02d}") for i in range(1, lanes + 1)]
        self.recirc = [Pump(self, "A300", f"P3{i:02d}", 3.4 * self.q_mean / lanes, 38 * f * 4 / lanes)
                       for i in range(1, lanes + 1)]
        for p in self.recirc:
            p.set_running(True)
        bcap = 0.27 * sum(t.air_max for t in self.tanks)          # 2 Gebläse im Mittel, 3 in der Spitze
        self.blowers = [Blower(self, "A300", f"GB301{c}", bcap) for c in "ABC"]
        self.air = AirSystem(self, "A300", "LV301", self.blowers)
        # A400
        self.ras = [Pump(self, "A400", f"P4{i:02d}", 1.3 * self.q_mean / self.n_clar, 45 * f * 2 / self.n_clar)
                    for i in range(1, self.n_clar + 1)]
        self.clarifiers = [SecondaryClarifier(self, "A400", f"NK4{i:02d}", p) for i, p in enumerate(self.ras, 1)]
        self.was = Pump(self, "A400", "P490", 40 * f, 15 * f)
        # A500
        self.dosing = Dosing(self, "A500", "FD501")
        self.effluent = Effluent(self, "A500", "AB501")
        # A600
        self.digester = Digester(self, "A600", "FT601")
        self.storage = GasStorage(self, "A600", "GS601")
        self.chps = [CHP(self, "A600", f"BH60{i}") for i in (1, 2)]
        self.chps[0].running, self.chps[0].load = True, 0.9

        def pw(pumps):
            return lambda: sum(p.power_kw() for p in pumps)
        self.meters = [
            EnergyMeter(self, "A100", "EM-A100", 18 * f, [pw(self.inpumps), lambda: 4.0 * self.screen.fields()["running"]]),
            EnergyMeter(self, "A200", "EM-A200", 9 * f, [lambda: 7.5 * f * (self.primary_sludge > 0)]),
            EnergyMeter(self, "A300", "EM-A300", 25 * f, [lambda: sum(b.power_kw() for b in self.blowers),
                                                           pw(self.recirc), lambda: 3.2 * f * 4 * 4]),
            EnergyMeter(self, "A400", "EM-A400", 12 * f, [pw(self.ras), pw([self.was])]),
            EnergyMeter(self, "A500", "EM-A500", 6 * f, [lambda: 0.6 * (self.dosing.flow > 0)]),
            EnergyMeter(self, "A600", "EM-A600", 38 * f, [lambda: 11 * f * (self.digester.feed > 0)]),
        ]
        self.summary = PlantSummary(self, "A000", "WERK")
        self.units: list[Unit] = [self.station, self.screen, self.influent, self.primary, *self.tanks, self.air,
                                  *self.blowers, *self.clarifiers, self.effluent, self.dosing, self.digester,
                                  self.storage, *self.chps, *self.inpumps, *self.recirc, *self.ras, self.was,
                                  *self.meters, self.summary]

    # -- Umgebung ------------------------------------------------------------
    @property
    def lt(self):
        return time.localtime(self.ts)

    @property
    def hour(self) -> float:
        lt = self.lt
        return lt.tm_hour + lt.tm_min / 60

    def _season(self) -> float:
        return -math.cos(2 * math.pi * (self.lt.tm_yday - 15) / 365)      # -1 Winter .. +1 Sommer

    def _ambient(self) -> float:
        return 10 + 9 * self._season() + 5 * math.sin(2 * math.pi * (self.hour - 9) / 24) + self.weather

    def _t_dry(self) -> float:
        return 14.5 + 5 * self._season() + 0.6 * math.sin(2 * math.pi * (self.hour - 14) / 24)

    def _dw_shape(self, h: float, weekend: bool) -> float:
        if weekend:
            h -= 1.5
        f = (0.5 + 0.75 * math.exp(-((h - 10.5) / 2.6) ** 2) + 0.45 * math.exp(-((h - 19.5) / 2.4) ** 2)
             + 0.75 * math.exp(-((h - 34.5) / 2.6) ** 2) + 0.45 * math.exp(-((h + 4.5) / 2.4) ** 2))
        return f / self._dw_norm * (0.93 if weekend else 1.0)

    # -- Störfälle -----------------------------------------------------------
    def _chance(self, per_hour: float, dt: float, factor: float | None = None) -> bool:
        k = self.args.incident_rate if factor is None else factor
        return self.rnd.random() < per_hour * k * dt / HOUR

    def incidents(self, dt):
        rnd = self.rnd
        # Regen
        if self.rain_event is None and self._chance(0.012, dt, self.args.rain_factor):
            dur = rnd.uniform(1, 10) * HOUR
            peak = min(25.0, rnd.lognormvariate(0.6, 0.75))
            self.rain_event = (self.ts, dur, peak)
            log.info("%s Regenereignis: %.1f h, Spitze %.1f mm/h", fmt_ts(self.ts), dur / HOUR, peak)
        # Verzopfung Zulaufpumpe (bei Regen häufiger)
        if self._chance(0.02 * (1 + 3 * self.flush), dt):
            cand = [p for p in self.inpumps if p.running and not p.clog_rate]
            if cand:
                p = rnd.choice(cand)
                p.clog_rate = 1 / (rnd.uniform(1, 8) * HOUR)
                log.info("%s %s: Verzopfung beginnt", fmt_ts(self.ts), p.name)
        # Rechenstörung
        if self._chance(0.004, dt):
            self.screen.jam_until = self.ts + rnd.uniform(0.5, 2) * HOUR
            log.info("%s RE101: Rechenstörung", fmt_ts(self.ts))
        # Gebläse-Ausfall
        if self._chance(0.008, dt):
            cand = [b for b in self.blowers if b.running]
            if cand:
                b = rnd.choice(cand)
                b.repair_until = self.ts + rnd.uniform(2, 10) * HOUR
                b.running = False
                log.info("%s %s: Gebläsestörung", fmt_ts(self.ts), b.name)
        # Drift einer Sauerstoffsonde (Bewuchs) - wird nach 6-30 h gereinigt
        if self._chance(0.01, dt):
            t = rnd.choice(self.tanks)
            if not t.probe_drift:
                t.probe_drift = -rnd.uniform(0.6, 1.4) / (rnd.uniform(6, 30) * HOUR)
                t.probe_clean_at = self.ts + rnd.uniform(6, 30) * HOUR
                log.info("%s %s: Sauerstoffsonde driftet", fmt_ts(self.ts), t.name)
        for t in self.tanks:
            if t.probe_drift and self.ts >= t.probe_clean_at:
                t.probe_drift = 0.0
                t.probe_offset = 0.0
                log.info("%s %s: Sauerstoffsonde gereinigt", fmt_ts(self.ts), t.name)
        # Hemmung der Nitrifikation durch Industrieeinleitung
        if self._chance(0.004, dt):
            depth = rnd.uniform(0.3, 0.65)
            for t in self.tanks:
                t.inhib = min(t.inhib, depth)
            self.inhib_recovery = rnd.uniform(6, 20) * HOUR
            self.tox_until = self.ts + rnd.uniform(0.5, 2) * HOUR
            log.info("%s Industrieeinleitung: Nitrifikation gehemmt", fmt_ts(self.ts))
        # Blähschlamm
        if self.ts >= self.svi_event_until and self.svi_target > 130:
            self.svi_target = rnd.uniform(100, 125)
        if self._chance(0.002, dt) and self.svi_target < 130:
            self.svi_target = rnd.uniform(170, 230)
            self.svi_event_until = self.ts + rnd.uniform(2, 5) * DAY
            log.info("%s Blähschlamm: Schlammindex steigt", fmt_ts(self.ts))
        # Fällmitteldosierung
        if self._chance(0.005, dt) and self.dosing.ok:
            self.dosing.fail_until = self.ts + rnd.uniform(2, 8) * HOUR
            log.info("%s FD501: Dosierpumpe ausgefallen", fmt_ts(self.ts))
        # BHKW
        if self._chance(0.01, dt):
            cand = [c for c in self.chps if c.running]
            if cand:
                c = rnd.choice(cand)
                c.repair_until = self.ts + rnd.uniform(2, 24) * HOUR
                c.running = False
                log.info("%s %s: BHKW-Störung", fmt_ts(self.ts), c.name)
        # Motorschutz Rücklaufschlamm-/Rezirkulationspumpe
        if self._chance(0.006, dt):
            p = rnd.choice(self.ras + self.recirc)
            if p.available:
                p.trip("Motorschutz ausgelöst", rnd.uniform(0.5, 4))
        # Sensorfehler
        if self._chance(0.06, dt):
            u = rnd.choice([u for u in self.units if u.NOISE])
            k = rnd.choice(list(u.NOISE))
            if (u.name, k) not in self.faults:
                mode = rnd.choice(["frozen", "frozen", "dropout"])
                self.faults[(u.name, k)] = (self.ts + rnd.uniform(10, 180) * 60, mode)
                log.info("%s Sensorfehler %s.%s (%s)", fmt_ts(self.ts), u.name, k, mode)
        for k, (until, _) in list(self.faults.items()):
            if self.ts >= until:
                del self.faults[k]
                self.freeze_values.pop(k, None)

    def recirc_ok(self, tank) -> bool:
        i = self.tanks.index(tank)
        return self.recirc[i].running

    # -- Simulation ----------------------------------------------------------
    def substep(self, dt):
        rnd = self.rnd
        self.ts += dt
        self.weather = clamp(self.weather + rnd.gauss(0, 0.004) * dt ** 0.5 - 0.00002 * self.weather * dt, -6, 6)
        self.ambient = self._ambient()
        self.incidents(dt)

        # Regen: Intensität, Abfluss im Kanal (verzögert), Spülstoß, Abkühlung
        self.rain = 0.0
        if self.rain_event:
            t0, dur, peak = self.rain_event
            x = (self.ts - t0) / dur
            if x >= 1:
                self.rain_event = None
            else:
                self.rain = peak * math.sin(math.pi * x) ** 0.7 * (0.8 + 0.4 * math.sin(self.ts / 600))
        area_ha = 160 * self.pe / 100_000
        self.storm_q = lag(self.storm_q, self.rain * area_ha * 10 * 0.75, dt, 45 * 60)
        self.storm_frac = self.storm_q / (self.storm_q + self.q_mean)
        flush_t = 1.0 if self.storm_q > 0.3 * self.q_mean and self.flush < 0.99 and self._rising else 0.0
        self._rising = self.storm_q > self._last_storm + 0.01
        self._last_storm = self.storm_q
        self.flush = lag(self.flush, flush_t, dt, 1800 if flush_t else 3 * HOUR)
        self.rain_cool = lag(self.rain_cool, 2.5 * self.storm_frac, dt, 1.5 * HOUR)

        # Zulauf Trockenwetter + Regenwasser
        wk = self.lt.tm_wday >= 5
        f = self._dw_shape(self.hour, wk)
        fremd = 0.15 * self.q_mean * (1 + 0.4 * self._season() * -1)        # Fremdwasser im Frühjahr höher
        q_dw = self.q_mean * 0.85 * f + fremd
        self.q_in = q_dw * (1 + 0.03 * math.sin(self.ts / 1100)) + self.storm_q
        # Frachten (g/h) -> Konzentrationen
        lf = f ** 1.25
        cod_load = 120 * self.pe / 24 * lf * (1 + 0.6 * self.flush)
        nh4_load = 7.8 * self.pe / 24 * lf
        p_load = 1.6 * self.pe / 24 * lf
        tss_load = 70 * self.pe / 24 * lf * (1 + 1.2 * self.flush)
        self.cod_in = cod_load / self.q_in
        self.nh4_in = nh4_load / self.q_in
        self.p_in = p_load / self.q_in
        self.tss_in = tss_load / self.q_in
        tox = self.ts < self.tox_until
        self.ph_in = 7.6 - 0.25 * self.storm_frac - (0.9 if tox else 0.0)
        self.cond_in = 1150 * (1 - 0.6 * self.storm_frac) + (1800 if tox else 0)
        self.t_water = self._t_dry() - self.rain_cool

        # Mechanik
        self.station.substep(dt)
        self.q_plant = self.station.pumped
        self.screen.substep(dt)
        self.primary.substep(dt)

        # Biologie
        for t in self.tanks:
            t.substep(dt)
        self.air.substep(dt)
        for p, t in zip(self.recirc, self.tanks):
            if p.available and not p.running:
                p.set_running(True)
            p.flow = 3.0 * self.q_mean / self.args.lanes if p.running else 0.0
            p.substep(dt)
        self.svi = lag(self.svi, self.svi_target, dt, 1.5 * DAY)
        for c in self.clarifiers:
            c.substep(dt)
        # Überschussschlamm: 15 min je Stunde
        on = (self.ts % HOUR) < 15 * 60 and self.was.available
        self.was.set_running(on)
        self.was.flow = self.was.cap * 0.9 if on else 0.0
        self.was.substep(dt)

        # Phosphat im Ablauf: Biologische P-Aufnahme + Fällung, Verzögerung über das Beckenvolumen
        p_sol = 0.42 * self.p_in
        po4_t = p_sol * math.exp(-32 * self.dose_spec) + 0.08
        self.po4 = lag(self.po4, po4_t, dt, 2.5 * HOUR)
        self.dosing.substep(dt)

        # Schlamm und Energie
        self.digester.substep(dt)
        chp_control(self, dt)
        self.storage.substep(dt)
        for m in self.meters:
            m.substep(dt)
        self.summary.substep(dt)

    def step(self, ts: float, interval: int):
        while self.ts < ts:
            self.substep(min(self.DT, ts - self.ts))

    # -- Ausgabe -------------------------------------------------------------
    def points(self):
        a = self.args
        base = {"host": a.host, "plant": a.plant, **a.extra_tags}
        rnd = self.rnd
        alarm_count = 0
        quality = {"Quality": "OK (0x0)"} if a.string_fields else {}
        for u in self.units:
            tags = {**base, "area": u.area, "unit": u.name}
            for k, v in u.fields().items():
                key = (u.name, k)
                fault = self.faults.get(key)
                if isinstance(v, float):
                    sigma = u.NOISE.get(k)
                    if sigma and v != 0.0:
                        v0 = v
                        v += rnd.gauss(0, sigma)
                        if v0 >= 0 and v < 0 and "temperature" not in k:
                            v = 0.0
                    v = round(v, 4)
                if fault:
                    if fault[1] == "dropout":
                        continue
                    v = self.freeze_values.setdefault(key, v)
                yield u.measurement, {**tags, "id": f"ns={a.namespace};s={u.area}.{u.name}.{k}"}, {k: v, **quality}
            for code, text, prio, active in u.alarms():
                alarm_count += bool(active)
                yield "alarm", {**tags, "alarm": f"{u.name}.{code}", "text": text, "priority": str(prio),
                                "id": f"ns={a.namespace};s={u.area}.{u.name}.ALM.{code}"}, {"active": bool(active)}
        self.alarm_count = alarm_count

    # -- Statusdatei ---------------------------------------------------------
    def save_state(self, path: str, ts: float):
        data = {"ts": ts, "units": {u.name: u.get_state() for u in self.units},
                "svi": self.svi, "svi_target": self.svi_target, "po4": self.po4}
        tmp = path + ".tmp"
        try:
            with open(tmp, "w") as f:
                json.dump(data, f)
            os.replace(tmp, path)
        except OSError as e:
            log.warning("Statusdatei %s nicht schreibbar: %s", path, e)

    def load_state(self, path: str):
        try:
            with open(path) as f:
                data = json.load(f)
        except FileNotFoundError:
            return
        except (OSError, ValueError) as e:
            log.warning("Statusdatei %s nicht lesbar: %s", path, e)
            return
        units = data.get("units", {})
        for u in self.units:
            if u.name in units:
                u.set_state(units[u.name])
        for k in ("svi", "svi_target", "po4"):
            if k in data:
                setattr(self, k, data[k])
        log.info("Status aus %s geladen (Stand %s)", path, fmt_ts(data.get("ts", 0)))


# ---------------------------------------------------------------------------
# Influx Line Protocol + Versand (wie bei den anderen Metrik-Generatoren)
# ---------------------------------------------------------------------------

def _esc(s: str, chars=",= ") -> str:
    s = s.replace("\\", "\\\\")
    for c in chars:
        s = s.replace(c, "\\" + c)
    return s


def to_line(measurement, tags, fields, ts_ns):
    fs = []
    for k, v in fields.items():
        if v is None:
            continue
        if isinstance(v, bool):
            val = "true" if v else "false"
        elif isinstance(v, int):
            val = f"{v}i"
        elif isinstance(v, float):
            if math.isnan(v) or math.isinf(v):
                continue
            val = repr(v)
        else:
            val = '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'
        fs.append(f"{_esc(k)}={val}")
    if not fs:
        return None
    tag_str = "".join(f",{_esc(k)}={_esc(str(v))}" for k, v in sorted(tags.items()) if v != "")
    return f"{_esc(measurement, ', ')}{tag_str} {','.join(fs)} {ts_ns}"


class VMSender:
    def __init__(self, url, path, user, password, bearer, timeout, max_buffer):
        self.url = url.rstrip("/") + path
        self.timeout = timeout
        self.max_buffer = max_buffer
        self.headers = {"Content-Type": "text/plain; charset=utf-8", "Content-Encoding": "gzip"}
        if bearer:
            self.headers["Authorization"] = "Bearer " + bearer
        elif user:
            self.headers["Authorization"] = "Basic " + base64.b64encode(f"{user}:{password or ''}".encode()).decode()
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.buffer: list[str] = []
        self.sent = self.dropped = 0
        self.failed_since = None

    def send(self, lines):
        self.buffer.extend(lines)
        if len(self.buffer) > self.max_buffer:
            drop = len(self.buffer) - self.max_buffer
            del self.buffer[:drop]
            self.dropped += drop
        while self.buffer:
            chunk = self.buffer[:50_000]
            body = gzip.compress(("\n".join(chunk) + "\n").encode("utf-8"), compresslevel=5)
            req = urllib.request.Request(self.url, data=body, method="POST", headers=self.headers)
            try:
                with self.opener.open(req, timeout=self.timeout) as resp:
                    resp.read()
            except urllib.error.HTTPError as e:
                msg = e.read().decode("utf-8", "replace")[:300]
                if e.code in (400, 422):
                    log.error("VictoriaMetrics lehnt Daten ab (HTTP %d): %s - %d Zeilen verworfen",
                              e.code, msg, len(chunk))
                    del self.buffer[:len(chunk)]
                    continue
                return self._fail(f"HTTP {e.code}: {msg}")
            except (urllib.error.URLError, OSError) as e:
                return self._fail(str(e))
            del self.buffer[:len(chunk)]
            self.sent += len(chunk)
            if self.failed_since is not None:
                log.info("Verbindung zu VictoriaMetrics wieder hergestellt.")
                self.failed_since = None
        return True

    def _fail(self, reason):
        if self.failed_since is None:
            self.failed_since = time.time()
            log.warning("Senden fehlgeschlagen (%s) - puffere bis zu %d Zeilen.", reason, self.max_buffer)
        return False


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def env(name, default):
    return os.environ.get(name, default)


def env_bool(name):
    return env(name, "").strip().lower() in ("1", "true", "yes", "ja")


def parse_args():
    p = argparse.ArgumentParser(description="Metrik-Simulator Kläranlage (Telegraf OPC UA) für VictoriaMetrics",
                                formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    p.add_argument("--url", default=env("VM_URL", "http://localhost:8428"), help="VictoriaMetrics-URL (env VM_URL)")
    p.add_argument("--path", default=env("VM_WRITE_PATH", "/write"),
                   help="Schreibpfad; Cluster: /insert/<tenant>/influx/write (env VM_WRITE_PATH)")
    p.add_argument("--user", default=env("VM_USER", None), help="Basic-Auth-Benutzer (env VM_USER)")
    p.add_argument("--password", default=env("VM_PASSWORD", None), help="Basic-Auth-Passwort (env VM_PASSWORD)")
    p.add_argument("--bearer-token", default=env("VM_BEARER_TOKEN", None), help="Bearer-Token (env VM_BEARER_TOKEN)")
    p.add_argument("--interval", type=int, default=int(env("WWG_INTERVAL", 10)),
                   help="Erfassungsintervall in s wie Telegraf 'interval' (env WWG_INTERVAL)")
    p.add_argument("--pe", type=int, default=int(env("WWG_PE", 100_000)),
                   help="Ausbaugröße in Einwohnerwerten (env WWG_PE)")
    p.add_argument("--lanes", type=int, default=int(env("WWG_LANES", 4)),
                   help="Anzahl Belebungsbecken 1..12, Nachklärbecken = Hälfte (env WWG_LANES)")
    p.add_argument("--plant", default=env("WWG_PLANT", "klaerwerk-sued"), help="Tag 'plant' (env WWG_PLANT)")
    p.add_argument("--host", default=env("WWG_HOST", "opcua-gw-kw01"),
                   help="Tag 'host' = Telegraf-Rechner am OPC-UA-Server (env WWG_HOST)")
    p.add_argument("--namespace", type=int, default=int(env("WWG_NAMESPACE", 2)), help="OPC-UA-Namespace in der NodeId")
    p.add_argument("--tag", action="append", default=[t for t in env("WWG_TAGS", "").split(",") if "=" in t],
                   help="zusätzlicher Tag k=v wie Telegraf global_tags (mehrfach; env WWG_TAGS=k=v,k2=v2)")
    p.add_argument("--incident-rate", type=float, default=float(env("WWG_INCIDENT_RATE", 1.0)),
                   help="Faktor für die Häufigkeit von Störfällen, 0 = keine (env WWG_INCIDENT_RATE)")
    p.add_argument("--rain-factor", type=float, default=float(env("WWG_RAIN_FACTOR", 1.0)),
                   help="Faktor für die Häufigkeit von Regenereignissen, 0 = immer trocken (env WWG_RAIN_FACTOR)")
    p.add_argument("--string-fields", action="store_true", default=env_bool("WWG_STRING_FIELDS"),
                   help="Feld 'Quality' wie Telegraf mitsenden (erzeugt 0-Zeitreihen) (env WWG_STRING_FIELDS=1)")
    p.add_argument("--state-file", default=env("WWG_STATE_FILE", ""),
                   help="Datei, in der Zähler und Anlagenzustand Neustarts überleben (env WWG_STATE_FILE)")
    p.add_argument("--backfill", type=int, default=int(env("WWG_BACKFILL", 0)),
                   help="vor dem Live-Betrieb N Minuten Historie erzeugen (env WWG_BACKFILL)")
    p.add_argument("--duration", type=int, default=0, help="nach N Sekunden beenden (0 = endlos)")
    p.add_argument("--timeout", type=float, default=10.0, help="HTTP-Timeout in s")
    p.add_argument("--max-buffer", type=int, default=int(env("WWG_MAX_BUFFER", 500_000)),
                   help="max. gepufferte Zeilen bei Verbindungsfehlern")
    p.add_argument("--stdout", action="store_true", help="Line Protocol zusätzlich auf stdout ausgeben")
    p.add_argument("--no-send", action="store_true", help="nichts senden (Testmodus)")
    p.add_argument("--seed", type=int, default=None, help="Zufalls-Seed")
    p.add_argument("-v", "--verbose", action="store_true", help="Debug-Ausgaben")
    a = p.parse_args()
    if not 1 <= a.lanes <= 12 or a.interval < 1 or a.pe < 5_000:
        p.error("--lanes muss 1..12, --interval >= 1 und --pe >= 5000 sein")
    a.extra_tags = dict(t.split("=", 1) for t in a.tag)
    return a


def main():
    args = parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr)
    iv = args.interval
    now = time.time()
    start = math.floor(now / iv) * iv - args.backfill * 60
    plant = WWTP(args, start)
    if args.state_file:
        plant.load_state(args.state_file)
    sender = None if args.no_send else VMSender(args.url, args.path, args.user, args.password,
                                                args.bearer_token, args.timeout, args.max_buffer)
    running = True

    def stop(*_):
        nonlocal running
        running = False
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    def emit(lines):
        if args.stdout:
            try:
                sys.stdout.write("\n".join(lines) + "\n")
                sys.stdout.flush()
            except BrokenPipeError:
                stop()
                return
        if sender:
            sender.send(lines)

    def collect(ts):
        plant.step(ts, iv)
        ns = int(ts) * 1_000_000_000
        return [ln for m, t, f in plant.points() if (ln := to_line(m, t, f, ns))]

    log.info("Starte: Kläranlage %s, %d EW, %d Belebungsbecken, %d Nachklärbecken, %d Anlagenteile, "
             "Intervall %d s, Ziel %s", args.plant, args.pe, len(plant.tanks), len(plant.clarifiers),
             len(plant.units), iv, "(kein Versand)" if args.no_send else sender.url)

    ts = start
    if args.backfill > 0:
        log.info("Erzeuge Historie für %d Minuten ...", args.backfill)
        batch = []
        while ts + iv <= now and running:
            ts += iv
            batch += collect(ts)
            if len(batch) >= 20_000:
                emit(batch)
                batch = []
        if batch:
            emit(batch)
        log.info("Historie fertig (%d Zeilen gesendet).", sender.sent if sender else 0)
    else:
        ts = math.floor(now / iv) * iv
        plant.ts = ts

    t0 = last_save = stat_t = time.time()
    stat_lines = 0
    if args.state_file and args.backfill > 0:
        plant.save_state(args.state_file, ts)
    while running:
        ts += iv
        delay = ts - time.time()
        if delay > 0:
            time.sleep(delay)
        elif delay < -5 * iv:
            ts = math.floor(time.time() / iv) * iv
        lines = collect(ts)
        emit(lines)
        stat_lines += len(lines)
        if args.state_file and time.time() - last_save >= 60:
            plant.save_state(args.state_file, ts)
            last_save = time.time()
        if time.time() - stat_t >= 60:
            msg = "%d Zeilen in den letzten 60 s, %d Alarme aktiv" % (stat_lines, plant.alarm_count)
            if sender:
                msg += ", gesendet gesamt: %d, im Puffer: %d" % (sender.sent, len(sender.buffer))
                if sender.dropped:
                    msg += ", verworfen: %d" % sender.dropped
            log.info(msg)
            stat_lines, stat_t = 0, time.time()
        if args.duration and time.time() - t0 >= args.duration:
            break
    if sender and sender.buffer:
        sender.send([])
    if args.state_file:
        plant.save_state(args.state_file, ts)
    log.info("Beendet.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
