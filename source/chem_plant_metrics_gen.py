#!/usr/bin/env python3
"""
chem_plant_metrics_gen.py - Metrik-Simulator für eine Chemie-/Prozessanlage, wie
                            Telegraf (inputs.opcua) die Werte aus dem Prozessleit-
                            system liest, mit Versand an VictoriaMetrics
                            (Influx Line Protocol).

Simuliert wird ein kontinuierlich betriebener Chemiebetrieb:

  A100 Tanklager       Rohstofftanks T101/T102, Zulaufpumpen P101A/B, P102A/B
  A200 Reaktion        N Rührkesselreaktoren R201.. (Standard 3) mit Temperatur-
                       regelung (Split-Range Kühlen/Heizen), Produktkühlern E201..
                       und Produktpumpen P201A/B..
  A300 Destillation    Kolonne K301 mit Rücklauf- und Sumpfpumpen P301A/B, P302A/B
  A400 Energie         Kühlwasser (Kühlturm CT401, Pumpen P401A/B/C), Instrumenten-
                       luft (Kompressoren C401A/B/C), Dampfnetz D401
  A500 Produktlager    Produkttanks T501/T502, Rückstandstank T503

Die Werte folgen einfachen physikalischen Modellen (Wärmebilanz, PI-Regler,
Pumpenkennlinien, Druckluftnetz) mit Tagesgang der Außentemperatur und
Störfällen:
  * Lagerschaden einer Pumpe     -> Schwingung/Lagertemperatur steigen über Stunden,
                                    Abschaltung, Reservepumpe übernimmt
  * Pumpen- und Kompressor-Trip  -> Umschaltung auf Reserve, Druckeinbruch
  * Kühlwasserstörung            -> Reaktortemperatur steigt, ggf. Schnellabschaltung
  * Fouling                      -> Kühlventile öffnen über Tage weiter, Reinigung
  * Fluten der Kolonne           -> Differenzdruck steigt, Reinheit fällt
  * Sensorfehler                 -> eingefrorene Werte oder Ausfall einzelner Knoten
  * Lastwechsel, Rohstoffanlieferung, Produktverladung

Format wie Telegraf inputs.opcua: ein Wert je OPC-UA-Knoten, Messgröße = Gruppen-
name (Anlagenklasse), Feld = Knotenname, Tags host, plant, area, unit und id
(NodeId). In VictoriaMetrics heißen die Metriken <klasse>_<feld>, z.B.
reactor_temperature{unit="R201"} oder pump_vibration{unit="P101A"}.

Nur Python-Standardbibliothek (Python >= 3.9).

Beispiele:
  ./chem_plant_metrics_gen.py --url http://victoriametrics:8428
  ./chem_plant_metrics_gen.py --backfill 240 --reactors 4
  ./chem_plant_metrics_gen.py --stdout --no-send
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
import socket
import sys
import time
import urllib.error
import urllib.request

log = logging.getLogger("chem-plant-metrics-gen")

HOUR = 3600.0
DAY = 86400.0


def clamp(x: float, lo: float, hi: float) -> float:
    return lo if x < lo else hi if x > hi else x


def lag(value: float, target: float, dt: float, tau: float) -> float:
    """Verzögerung 1. Ordnung (stabil auch bei dt > tau)."""
    return value + (target - value) * (1.0 - math.exp(-dt / tau))


def fmt_ts(ts: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))


# ---------------------------------------------------------------------------
# Basisklasse
# ---------------------------------------------------------------------------

class Unit:
    """Ein Anlagenteil. fields() liefert die Messwerte (ohne Rauschen)."""
    measurement = ""
    STATE: tuple[str, ...] = ()          # Attribute, die in der Statusdatei landen
    NOISE: dict[str, float] = {}         # Messrauschen (Standardabweichung) je Feld

    def __init__(self, sim: "Plant", area: str, name: str):
        self.sim, self.area, self.name = sim, area, name
        self.rnd = sim.rnd

    def substep(self, dt: float) -> None:
        pass

    def fields(self) -> dict:
        return {}

    def alarms(self) -> list[tuple[str, str, int, bool]]:
        """(Code, Text, Priorität 1-3, aktiv)"""
        return []

    def get_state(self) -> dict:
        return {k: getattr(self, k) for k in self.STATE}

    def set_state(self, d: dict) -> None:
        for k in self.STATE:
            if k in d:
                setattr(self, k, d[k])


# ---------------------------------------------------------------------------
# Pumpen
# ---------------------------------------------------------------------------

class Pump(Unit):
    measurement = "pump"
    STATE = ("hours", "deg", "deg_rate", "bearing_t", "repair_until", "starts")
    NOISE = {"flow": 0.006, "discharge_pressure": 0.04, "motor_current": 0.25, "vibration": 0.12,
             "bearing_temperature": 0.15, "speed": 1.5}

    def __init__(self, sim, area, name, qn: float, head: float, i_rated: float, suction: float = 1.0):
        super().__init__(sim, area, name)
        self.qn, self.head, self.i_rated, self.suction = qn, head, i_rated, suction
        self.running = False
        self.flow = 0.0
        self.hours = self.rnd.uniform(2_000, 40_000)
        self.starts = self.rnd.randint(50, 900)
        self.deg = 0.0                  # Lagerschaden 0..1
        self.deg_rate = 0.0
        self.bearing_t = sim.ambient + 5
        self.repair_until = 0.0
        self.vib_base = self.rnd.uniform(1.0, 2.1)
        self.t_rise = self.rnd.uniform(18, 28)

    @property
    def available(self) -> bool:
        return self.sim.ts >= self.repair_until

    def start(self) -> None:
        if not self.running:
            self.running = True
            self.starts += 1

    def trip(self, reason: str, repair_h: float = 0.0) -> None:
        self.running = False
        self.flow = 0.0
        if repair_h:
            self.repair_until = self.sim.ts + repair_h * HOUR
        log.info("%s Störung %s: %s", fmt_ts(self.sim.ts), self.name, reason)

    @property
    def load(self) -> float:
        return self.flow / self.qn if self.running else 0.0

    def vibration_true(self) -> float:
        if not self.running:
            return 0.08
        return self.vib_base * (0.75 + 0.35 * self.load) + 10.5 * self.deg ** 1.6

    def power_kw(self) -> float:
        return math.sqrt(3) * 0.4 * self.current() * 0.86

    def current(self) -> float:
        if not self.running:
            return 0.0
        return self.i_rated * (0.38 + 0.55 * self.load) * (1 + 0.06 * self.deg)

    def substep(self, dt):
        if self.running:
            self.hours += dt / HOUR
            self.deg = min(1.0, self.deg + self.deg_rate * dt)
            target = self.sim.ambient + self.t_rise + 8 * self.load + 45 * self.deg ** 2
        else:
            target = self.sim.ambient
        self.bearing_t = lag(self.bearing_t, target, dt, 1500)
        if self.deg_rate and not self.running:
            if not self.repair_until:                    # Lagerschaden an stehender Pumpe: Instandsetzung
                self.repair_until = self.sim.ts + self.rnd.uniform(3, 8) * HOUR
                log.info("%s %s: Instandsetzung Lager", fmt_ts(self.sim.ts), self.name)
            elif self.available:
                self.deg = self.deg_rate = 0.0
                self.repair_until = 0.0
                self.vib_base = self.rnd.uniform(1.0, 1.8)
                log.info("%s %s repariert, wieder verfügbar", fmt_ts(self.sim.ts), self.name)
        if self.running and self.vibration_true() > 11.0:
            self.trip("Schwingungsabschaltung (Lagerschaden)", self.rnd.uniform(4, 14))

    def fields(self):
        r = self.running
        dp = self.suction + (self.head * (1 - 0.32 * self.load ** 2) if r else 0.0)
        return {
            "running": r,
            "flow": self.flow if r else 0.0,
            "discharge_pressure": dp,
            "motor_current": self.current(),
            "speed": 2965.0 + 15 * (1 - self.load) if r else 0.0,
            "vibration": self.vibration_true(),
            "bearing_temperature": self.bearing_t,
            "operating_hours": round(self.hours, 3),
            "starts": self.starts,
        }

    def alarms(self):
        v = self.vibration_true()
        return [("VAH", "Schwingung hoch", 2, v > 7.1),
                ("TAH", "Lagertemperatur hoch", 2, self.bearing_t > 80),
                ("XA", "Pumpe gestört / in Reparatur", 3, not self.available)]


class PumpSet:
    """Gruppe gleichartiger Pumpen mit Betrieb/Reserve und automatischer Umschaltung."""

    def __init__(self, sim, pumps: list[Pump], duty: int = 1, switch_days: float = 7.0, auto: bool = True):
        self.sim, self.pumps, self.duty, self.auto = sim, pumps, duty, auto
        self.demand = 0.0
        self.pending: dict[str, float] = {}       # Name -> Startzeitpunkt (Reserve-Anlauf)
        self.blackout_until = 0.0
        self.switch_days = switch_days
        self.next_switch = sim.ts + sim.rnd.uniform(0.5, switch_days) * DAY
        for p in pumps[:duty] if auto else []:
            p.running = True

    def delivered(self) -> float:
        """Anteil der geforderten Leistung, den die Gruppe gerade liefert (0..1)."""
        n = sum(p.running for p in self.pumps)
        return min(1.0, n / self.duty)

    def substep(self, dt, demand: float):
        sim = self.sim
        self.demand = demand
        if sim.ts < self.blackout_until:
            for p in self.pumps:
                p.running, p.flow = False, 0.0
        elif self.auto:
            running = [p for p in self.pumps if p.running]
            missing = self.duty - len(running) - len(self.pending)
            if missing > 0:
                spare = [p for p in self.pumps if not p.running and p.available and p.name not in self.pending]
                spare.sort(key=lambda p: p.hours)
                for p in spare[:missing]:
                    self.pending[p.name] = sim.ts + sim.rnd.uniform(4, 25)
            for p in self.pumps:
                t = self.pending.get(p.name)
                if t is not None and sim.ts >= t:
                    del self.pending[p.name]
                    if p.available:
                        p.start()
            # planmäßige Umschaltung Betrieb -> Reserve
            if self.duty < len(self.pumps) and sim.ts >= self.next_switch:
                self.next_switch = sim.ts + self.switch_days * DAY
                run = [p for p in self.pumps if p.running]
                idle = [p for p in self.pumps if not p.running and p.available and p.deg < 0.2]
                if run and idle:
                    old = max(run, key=lambda p: p.hours)
                    new = min(idle, key=lambda p: p.hours)
                    new.start()
                    old.running, old.flow = False, 0.0
        running = [p for p in self.pumps if p.running]
        for p in self.pumps:
            p.flow = demand * self.delivered() / len(running) if p.running and running else 0.0
            p.substep(dt)


# ---------------------------------------------------------------------------
# Tanks
# ---------------------------------------------------------------------------

class Tank(Unit):
    measurement = "tank"
    STATE = ("volume", "temp", "transfer")
    NOISE = {"level": 0.05, "temperature": 0.1}

    def __init__(self, sim, area, name, capacity: float, level: float, product_temp: float | None = None):
        super().__init__(sim, area, name)
        self.capacity = capacity
        self.volume = capacity * level / 100
        self.product_temp = product_temp
        self.temp = product_temp if product_temp is not None else sim.ambient
        self.inflow = self.outflow = 0.0
        self.transfer = 0                 # 1 = Anlieferung/Verladung läuft

    @property
    def level(self) -> float:
        return 100.0 * self.volume / self.capacity

    def substep(self, dt):
        self.volume = clamp(self.volume + (self.inflow - self.outflow) * dt / HOUR, 0.0, self.capacity)
        target = self.sim.ambient + 4 if self.product_temp is None else self.product_temp
        if self.product_temp is not None and self.inflow < 0.1:
            target = self.sim.ambient + 0.5 * (self.product_temp - self.sim.ambient)
        self.temp = lag(self.temp, target, dt, 6 * HOUR)

    def fields(self):
        return {"level": self.level, "volume": self.volume, "temperature": self.temp,
                "transfer_active": bool(self.transfer)}

    def alarms(self):
        return [("LAH", "Füllstand hoch", 2, self.level > 92),
                ("LAL", "Füllstand niedrig", 2, self.level < 8)]


# ---------------------------------------------------------------------------
# Reaktor
# ---------------------------------------------------------------------------

STATE_TEXT = {0: "Stillstand", 1: "Anfahren", 2: "Betrieb", 3: "Störung", 4: "Reinigung"}


class Reactor(Unit):
    measurement = "reactor"
    STATE = ("state", "state_until", "ua", "temp", "integ", "level", "feed", "load_f", "batch_hours")
    NOISE = {"temperature": 0.06, "pressure": 0.01, "level": 0.15, "feed_flow": 0.05,
             "agitator_current": 0.3, "jacket_temperature_out": 0.08, "conversion": 0.05,
             "cooling_water_flow": 0.3, "agitator_speed": 0.3, "cooling_valve": 0.15}

    C = 165.0          # Wärmekapazität (normiert)
    KP, TI = 6.0, 150.0
    NOM_FEED = 12.0    # m³/h je Reaktor (8 Rohstoff A + 4 Rohstoff B)

    def __init__(self, sim, area, name, sp: float):
        super().__init__(sim, area, name)
        self.sp = sp
        self.state = 2
        self.state_until = 0.0
        self.ua = self.rnd.uniform(0.88, 1.0)          # Fouling: sinkt langsam
        self.foul_rate = self.rnd.uniform(1.4e-7, 2.4e-7)
        self.feed = self.NOM_FEED * sim.load
        self.load_f = 1.0                                # Anfahrrampe 0..1
        self.temp = sp
        self.level = 65.0
        self.u = 0.0
        self.q_c = 0.0
        self.batch_hours = self.rnd.uniform(0, 300)
        self.conversion = 94.5
        self.disturb = 0.0             # Zulaufqualität/-temperatur (Ornstein-Uhlenbeck)
        # Integralanteil so setzen, dass der Regler im Gleichgewicht startet
        q_rx = 2.75 * self.feed
        tcw = sim.cw_supply
        self.integ = clamp(100 * q_rx / (self.ua * (sp - tcw)), 0, 100)

    @property
    def cooling_valve(self) -> float:
        return max(0.0, self.u)

    @property
    def heating_valve(self) -> float:
        return max(0.0, -self.u)

    def go(self, state: int, hours: float = 0.0, why: str = "") -> None:
        self.state = state
        self.state_until = self.sim.ts + hours * HOUR if hours else 0.0
        log.info("%s %s -> %s%s", fmt_ts(self.sim.ts), self.name, STATE_TEXT[state], f" ({why})" if why else "")

    def substep(self, dt):
        sim = self.sim
        st = self.state
        if st in (3, 4) and sim.ts >= self.state_until:
            if st == 4:
                self.ua = self.rnd.uniform(0.97, 1.0)
            self.load_f = 0.0
            self.go(1, why="Wiederanfahren")
            st = 1
        if st == 1:
            if abs(self.temp - self.sp) < 3 and self.level > 55:
                self.load_f = min(1.0, self.load_f + dt / 900)
                if self.load_f >= 1.0:
                    self.go(2)
                    st = 2
        producing = st in (1, 2) and (st == 2 or abs(self.temp - self.sp) < 3)
        feed_sp = self.NOM_FEED * sim.load * self.load_f * sim.feed_avail if producing else 0.0
        self.feed = lag(self.feed, feed_sp, dt, 30)

        # Füllstand: im Betrieb geregelt, bei Reinigung/Stillstand leer, beim Anfahren füllen
        lvl_t = 65.0 if st in (1, 2) else (4.0 if st == 4 else self.level)
        if st == 3:
            lvl_t = 65.0
        self.level = lag(self.level, lvl_t, dt, 900 if st == 1 else 400)

        # Wärmebilanz mit Split-Range-Temperaturregelung
        sp = self.sp if st in (1, 2, 3) else sim.ambient + 5
        if st == 3:
            sp = self.sp - 25          # Notkühlung nach Schnellabschaltung
        kin = math.exp(0.03 * (self.temp - self.sp))
        self.disturb += -self.disturb * dt / 1200 + self.rnd.gauss(0, 0.0018) * math.sqrt(dt)
        q_rx = 2.75 * self.feed * kin * (1 + self.disturb)
        cw = sim.cw_avail
        e = self.temp - sp
        u = self.KP * e + self.integ
        if st == 4:
            u = 0.0
        elif -100 < u < 100 or (u >= 100 and e < 0) or (u <= -100 and e > 0):
            self.integ = clamp(self.integ + self.KP * e * dt / self.TI, -100, 100)
        self.u = clamp(u, -100, 100)
        self.q_c = self.ua * (self.cooling_valve / 100) * max(self.temp - sim.cw_supply, 0) * cw
        q_h = 0.25 * self.heating_valve * sim.steam_avail
        q_loss = 0.05 * (self.temp - sim.ambient)
        mass = max(self.level, 10) / 65
        self.temp += (q_rx + q_h - self.q_c - q_loss) / (self.C * mass) * dt
        self.conversion = 0.0
        if self.feed > 0.5:
            self.conversion = clamp(94.5 + 0.35 * (self.temp - self.sp) - 15 * max(0, sim.load - 1)
                                    - 6 * (1 - self.load_f), 40, 99.2)
        if st == 2:
            self.ua = max(0.6, self.ua - self.foul_rate * dt)
            self.batch_hours += dt / HOUR

        # Schnellabschaltung
        if st in (1, 2) and self.temp > self.sp + 12:
            self.go(3, self.rnd.uniform(0.3, 0.8), "Temperatur HH - Schnellabschaltung")

    def pressure(self) -> float:
        if self.state in (0, 4):
            return 1.02
        return 1.4 + 0.045 * max(self.temp - 50, 0) + 0.25 * self.feed / self.NOM_FEED

    def fields(self):
        sim = self.sim
        cw_flow = self.cooling_valve / 100 * 90 * sim.cw_avail
        jacket_out = sim.cw_supply + (self.q_c * 30 / (max(cw_flow, 1.0) * 1.163) if cw_flow > 0.5 else 0.0)
        jacket_out = min(jacket_out, self.temp)
        agit = self.state != 0
        return {
            "state": self.state,
            "temperature": self.temp,
            "temperature_sp": float(self.sp),
            "cooling_valve": self.cooling_valve,
            "heating_valve": self.heating_valve,
            "pressure": self.pressure(),
            "level": self.level,
            "feed_flow": self.feed,
            "cooling_water_flow": cw_flow,
            "jacket_temperature_in": sim.cw_supply,
            "jacket_temperature_out": jacket_out,
            "cooling_duty": self.q_c * 30,
            "agitator_running": agit,
            "agitator_speed": (112.0 if self.level > 20 else 60.0) if agit else 0.0,
            "agitator_current": (34 + 9 * self.feed / self.NOM_FEED + 0.04 * self.level) if agit else 0.0,
            "conversion": self.conversion,
            "operating_hours": round(self.batch_hours, 3),
        }

    def alarms(self):
        return [("TAH", "Reaktortemperatur hoch", 2, self.state in (1, 2) and self.temp > self.sp + 6),
                ("TAHH", "Reaktortemperatur sehr hoch", 1, self.temp > self.sp + 12),
                ("PAH", "Reaktordruck hoch", 2, self.pressure() > 5.2),
                ("ZA", "Kühlventil am Anschlag", 3, self.cooling_valve > 98 and self.state == 2),
                ("XA", "Reaktor ausgelöst", 1, self.state == 3)]


class Cooler(Unit):
    """Produktkühler hinter dem Reaktor (Rohrbündel-Wärmetauscher)."""
    measurement = "heat_exchanger"
    STATE = ("ntu",)
    NOISE = {"hot_out_temperature": 0.08, "cold_out_temperature": 0.06, "cold_flow": 0.2}

    def __init__(self, sim, area, name, reactor: Reactor):
        super().__init__(sim, area, name)
        self.reactor = reactor
        self.ntu = self.rnd.uniform(1.8, 2.2)
        self.foul = self.rnd.uniform(4e-7, 7e-7)
        self.duty = 0.0

    def substep(self, dt):
        r = self.reactor
        if r.state == 4:
            self.ntu = 2.25                         # wird mit dem Reaktor gereinigt
        elif r.feed > 0.5:
            self.ntu = max(0.9, self.ntu - self.foul * dt)

    def fields(self):
        sim, r = self.sim, self.reactor
        flow = r.feed
        tcw = sim.cw_supply
        cold_flow = 40.0 * sim.cw_avail if flow > 0.5 else 3.0
        t_in = r.temp if flow > 0.5 else sim.ambient + 0.4 * (r.temp - sim.ambient)
        t_out = tcw + (t_in - tcw) * math.exp(-self.ntu * (0.6 + 0.4 * sim.cw_avail))
        duty = flow * 1.9 / 3.6 * (t_in - t_out) * 0.95        # kW (cp ~ 1,9 kJ/kgK, rho ~ 950)
        cold_out = tcw + duty / (max(cold_flow, 1) * 1.163)
        self.duty = duty
        return {"hot_flow": flow, "hot_in_temperature": t_in, "hot_out_temperature": t_out,
                "cold_in_temperature": tcw, "cold_out_temperature": min(cold_out, t_in),
                "cold_flow": cold_flow, "duty": max(duty, 0.0)}

    def alarms(self):
        f = self.fields()
        return [("TAH", "Produkt nach Kühler zu warm", 3, self.reactor.feed > 0.5 and f["hot_out_temperature"] > 48)]


# ---------------------------------------------------------------------------
# Destillation
# ---------------------------------------------------------------------------

class Column(Unit):
    measurement = "column"
    STATE = ("sump", "purity", "steam")
    NOISE = {"top_temperature": 0.05, "bottom_temperature": 0.08, "top_pressure": 0.002,
             "differential_pressure": 0.4, "reflux_flow": 0.2, "steam_flow": 0.03, "sump_level": 0.3,
             "purity": 0.01, "feed_flow": 0.1, "distillate_flow": 0.1, "bottoms_flow": 0.08}

    def __init__(self, sim, area, name, nom_feed: float):
        super().__init__(sim, area, name)
        self.nom = nom_feed
        self.feed = nom_feed * sim.load
        self.steam = 0.12 * self.feed
        self.sump = 50.0
        self.purity = 99.6
        self.flood = 0.0            # 0..1
        self.flood_phase = 0        # 0 aus, 1 steigt, 2 Operator reduziert Dampf
        self.steam_cut = 1.0
        self.dist = self.bottoms = self.reflux = 0.0
        self.conv = 94.5

    def start_flooding(self):
        if self.flood_phase == 0 and self.feed > 0.3 * self.nom:
            self.flood_phase = 1
            log.info("%s %s: Kolonne beginnt zu fluten", fmt_ts(self.sim.ts), self.name)

    def substep(self, dt):
        sim = self.sim
        reactors = sim.reactors
        feed = sum(r.feed for r in reactors) * sim.product_pumps_avail
        self.feed = lag(self.feed, feed, dt, 120)
        rfeed = sum(r.feed for r in reactors)
        conv = sum(r.conversion * r.feed for r in reactors) / rfeed if rfeed > 0.5 else self.conv
        self.conv = conv
        steam_sp = (0.12 * self.feed + 0.4) * self.steam_cut * sim.steam_avail
        self.steam = lag(self.steam, steam_sp, dt, 90)
        # Fluten
        if self.flood_phase == 1:
            self.flood = min(1.0, self.flood + dt / 720)
            if self.flood >= 1.0 or (self.flood > 0.6 and self.rnd.random() < dt / 300):
                self.flood_phase = 2
                self.steam_cut = 0.82
                log.info("%s %s: Dampf reduziert gegen Fluten", fmt_ts(sim.ts), self.name)
        elif self.flood_phase == 2:
            self.flood = max(0.0, self.flood - dt / 1200)
            if self.flood == 0.0:
                self.flood_phase = 0
                self.steam_cut = 1.0
        steam_ratio = self.steam / max(0.12 * self.feed + 0.4, 0.1)
        target_purity = 99.6 - 4.0 * self.flood - 3.0 * max(0, 0.95 - steam_ratio) - 0.08 * max(0, 94.5 - conv)
        if self.feed < 1:
            target_purity = self.purity
        self.purity = lag(self.purity, clamp(target_purity, 90, 99.8), dt, 600)
        self.dist = 0.68 * self.feed * conv / 94.5 if self.feed > 0.5 else 0.0
        self.bottoms = max(self.feed - self.dist, 0.0)
        self.reflux = (1.8 + 0.6 * self.flood) * max(self.dist, 0.25 * self.nom * 0.68 * (self.steam > 0.5))
        sump_t = 50 + 8 * self.flood + 3 * math.sin(sim.ts / 5400)
        self.sump = lag(self.sump, sump_t, dt, 600)

    def fields(self):
        load = self.steam / (0.12 * self.nom + 0.4)
        dp = 10 + 24 * load ** 2 + 55 * self.flood ** 1.5
        impurity = 99.8 - self.purity
        return {
            "feed_flow": self.feed,
            "distillate_flow": self.dist,
            "bottoms_flow": self.bottoms,
            "reflux_flow": self.reflux,
            "steam_flow": self.steam,
            "top_temperature": 64.6 + 1.3 * impurity + 0.5 * self.flood,
            "bottom_temperature": 108 + 6 * load - 2 * self.flood if self.steam > 0.3 else self.sim.ambient + 30,
            "top_pressure": 1.050 + 0.012 * self.flood,
            "differential_pressure": dp,
            "sump_level": self.sump,
            "purity": self.purity,
        }

    def alarms(self):
        f = self.fields()
        return [("PDAH", "Differenzdruck hoch (Fluten)", 1, f["differential_pressure"] > 55),
                ("QAL", "Reinheit Destillat niedrig", 2, self.purity < 99.0 and self.dist > 1),
                ("LAH", "Sumpfstand hoch", 2, self.sump > 70)]


# ---------------------------------------------------------------------------
# Energie / Hilfssysteme
# ---------------------------------------------------------------------------

class CoolingTower(Unit):
    measurement = "cooling_tower"
    SP = 20.0
    STATE = ("supply",)
    NOISE = {"supply_temperature": 0.05, "return_temperature": 0.06, "flow": 3.0, "basin_level": 0.2}

    def __init__(self, sim, area, name, pumps: PumpSet, nom_flow: float):
        super().__init__(sim, area, name)
        self.pumps = pumps
        self.nom_flow = nom_flow
        self.supply = 21.0
        self.heat_kw = 0.0
        self.fans = 2

    def substep(self, dt):
        sim = self.sim
        load = self.heat_kw / max(self.nom_flow * 1.163 * 10, 1)
        wet_bulb = sim.ambient * 0.6 + 3.0 + 6.0 * (sim.humidity - 0.6)
        no_fans = wet_bulb + 10.0 + 3.5 * load
        # Lüfter (0..4 Stufen) halten den Vorlauf auf 20 °C; im Winter hält der Bypass die Mindesttemperatur
        self.fans = int(clamp(math.ceil((no_fans - self.SP) / 1.5), 0, 4))
        target = max(self.SP, no_fans - 1.5 * self.fans)
        self.supply = lag(self.supply, target + 0.4 * math.sin(sim.ts / 1300), dt, 900)
        self.pumps.substep(dt, self.nom_flow)

    def fields(self):
        flow = self.nom_flow * self.pumps.delivered()
        ret = self.supply + self.heat_kw / (max(flow, 30) * 1.163)
        return {"supply_temperature": self.supply, "return_temperature": ret, "flow": flow,
                "fans_running": self.fans, "heat_load": self.heat_kw,
                "basin_level": 72 + 3 * math.sin(self.sim.ts / 7200)}

    def alarms(self):
        return [("TAH", "Kühlwasser-Vorlauf zu warm", 2, self.supply > 29),
                ("FAL", "Kühlwassermenge niedrig", 1, self.pumps.delivered() < 0.99)]


class Compressor(Unit):
    measurement = "compressor"
    STATE = ("hours", "loaded_hours", "repair_until")
    NOISE = {"power": 1.2, "outlet_temperature": 0.2, "discharge_pressure": 0.01, "flow": 8.0}
    CAP = 1500.0                  # Nm³/h

    def __init__(self, sim, area, name):
        super().__init__(sim, area, name)
        self.mode = 0              # 0 aus, 1 Leerlauf, 2 Last
        self.hours = self.rnd.uniform(5_000, 45_000)
        self.loaded_hours = self.hours * 0.7
        self.repair_until = 0.0
        self.out_t = max(sim.ambient, 8.0) + 8.0
        self.idle_since = 0.0

    @property
    def available(self):
        return self.sim.ts >= self.repair_until

    def substep(self, dt):
        if self.mode:
            self.hours += dt / HOUR
        if self.mode == 2:
            self.loaded_hours += dt / HOUR
        room = max(self.sim.ambient, 8.0) + 8.0
        target = {0: room, 1: room + 30, 2: room + 55}[self.mode]
        self.out_t = lag(self.out_t, target, dt, 240)

    def fields(self):
        return {"state": self.mode, "running": self.mode > 0,
                "flow": self.CAP if self.mode == 2 else 0.0,
                "power": {0: 0.0, 1: 52.0, 2: 178.0}[self.mode] * (1 + 0.002 * (self.sim.ambient - 15)),
                "outlet_temperature": self.out_t,
                "discharge_pressure": self.sim.air.pressure + (0.25 if self.mode == 2 else 0.0),
                "operating_hours": round(self.hours, 3), "loaded_hours": round(self.loaded_hours, 3)}

    def alarms(self):
        return [("XA", "Kompressor gestört", 2, not self.available),
                ("TAH", "Verdichtungsendtemperatur hoch", 2, self.out_t > 95)]


class AirSystem(Unit):
    measurement = "instrument_air"
    STATE = ("pressure",)
    NOISE = {"pressure": 0.005, "consumption": 10.0, "dew_point": 0.3}

    def __init__(self, sim, area, name, compressors: list[Compressor]):
        super().__init__(sim, area, name)
        self.comps = compressors
        self.pressure = 7.0
        self.demand = 2600.0
        for c in compressors[:2]:
            c.mode = 2
        compressors[2].mode = 1

    def substep(self, dt):
        sim = self.sim
        # Bedarf so, dass zwei Kompressoren (3000 Nm³/h) gerade noch reichen; der dritte fährt im Last-/Leerlaufwechsel
        self.demand = (2150 + 450 * sim.load + 220 * math.sin(2 * math.pi * (sim.hour - 8) / 24)
                       + 100 * math.sin(sim.ts / 1700))
        supply = sum(c.CAP for c in self.comps if c.mode == 2)
        self.pressure = clamp(self.pressure + (supply - self.demand) / 3600 / 70 * dt, 3.0, 8.5)
        # Lastregelung: Last bei < 6,8 bar zuschalten, bei > 7,3 bar Grundlast ausgenommen entlasten
        avail = [c for c in self.comps if c.available]
        if self.pressure < 6.8:
            cand = sorted([c for c in avail if c.mode < 2], key=lambda c: (-c.mode, c.hours))
            if cand:
                cand[0].mode = 2
        elif self.pressure > 7.3:
            loaded = sorted([c for c in avail if c.mode == 2], key=lambda c: -c.hours)
            if len(loaded) > 1:
                loaded[0].mode = 1
                loaded[0].idle_since = sim.ts
        for c in self.comps:
            if not c.available:
                c.mode = 0
            elif c.mode == 0:
                c.mode = 1                            # nach Reparatur in Bereitschaft
            c.substep(dt)

    def fields(self):
        return {"pressure": self.pressure, "consumption": self.demand,
                "dew_point": -40 + 0.3 * (self.sim.ambient - 15)}

    def alarms(self):
        return [("PAL", "Instrumentenluft Druck niedrig", 1, self.pressure < 6.2)]


class SteamHeader(Unit):
    measurement = "steam"
    STATE = ("pressure",)
    NOISE = {"pressure": 0.03, "flow": 0.05, "temperature": 0.3}

    def __init__(self, sim, area, name):
        super().__init__(sim, area, name)
        self.pressure = 12.0
        self.flow = 6.0
        self.dip_until = 0.0

    def substep(self, dt):
        sim = self.sim
        heating = sum(r.heating_valve for r in sim.reactors) * 0.012
        tracing = 1.2 + 0.05 * max(0, 10 - sim.ambient)
        self.flow = sim.column.steam + heating + tracing
        target = 12.0 - 0.05 * (self.flow - 6)
        if sim.ts < self.dip_until:
            target = 8.2
        self.pressure = lag(self.pressure, target, dt, 120)
        sim.steam_avail = clamp((self.pressure - 6) / 5.5, 0.3, 1.0)

    def fields(self):
        t_sat = 100 * (self.pressure + 1) ** 0.25 + 1.5
        return {"pressure": self.pressure, "flow": self.flow, "temperature": t_sat + 18}

    def alarms(self):
        return [("PAL", "Dampfdruck niedrig", 1, self.pressure < 10)]


class EnergyMeter(Unit):
    measurement = "energy"
    STATE = ("kwh",)
    NOISE = {"power": 2.0}

    def __init__(self, sim, area, name, base_kw: float, parts):
        super().__init__(sim, area, name)
        self.base, self.parts = base_kw, parts
        self.kwh = self.rnd.uniform(1e6, 8e6)
        self.kw = base_kw

    def substep(self, dt):
        self.kw = self.base + sum(f() for f in self.parts)
        self.kwh += self.kw * dt / HOUR

    def fields(self):
        return {"power": self.kw, "energy": round(self.kwh, 2)}


class PlantSummary(Unit):
    measurement = "plant"
    STATE = ("total_t",)
    NOISE = {"production_rate": 0.05}

    def __init__(self, sim, area, name):
        super().__init__(sim, area, name)
        self.total_t = self.rnd.uniform(2e5, 9e5)

    def substep(self, dt):
        self.total_t += self.rate() * dt / HOUR

    def rate(self):
        c = self.sim.column
        return c.dist * 0.81 if c.purity >= 98.5 else 0.0     # off-spec geht in den Rückstand

    def fields(self):
        sim = self.sim
        return {"production_rate": self.rate(), "production_total": round(self.total_t, 3),
                "load_setpoint": 100 * sim.load_target, "ambient_temperature": sim.ambient,
                "humidity": 100 * sim.humidity,
                "reactors_running": sum(r.state == 2 for r in sim.reactors),
                "alarms_active": sim.alarm_count}


# ---------------------------------------------------------------------------
# Anlage
# ---------------------------------------------------------------------------

class Plant:
    DT = 2.0           # Rechenschrittweite in s
    def __init__(self, args, start_ts: float):
        self.args = args
        self.rnd = random.Random(args.seed)
        self.ts = start_ts
        self.weather = 0.0
        self.humidity = 0.6
        self.ambient = self._ambient()
        self.cw_supply = 21.0
        self.cw_avail = 1.0
        self.steam_avail = 1.0
        self.feed_avail = 1.0
        self.product_pumps_avail = 1.0
        self.load_target = self.load = 0.95
        self.next_load_change = start_ts + self.rnd.uniform(2, 10) * HOUR
        self.alarm_count = 0
        self.faults: dict[tuple[str, str], tuple[float, str, float | None]] = {}
        self.freeze_values: dict[tuple[str, str], float] = {}
        self.incident_rate = args.incident_rate
        n = args.reactors
        rnd = self.rnd
        mk = Pump

        # A100 Tanklager
        self.t101 = Tank(self, "A100", "T101", 2000, rnd.uniform(35, 80))
        self.t102 = Tank(self, "A100", "T102", 1200, rnd.uniform(35, 80))
        self.p101 = PumpSet(self, [mk(self, "A100", "P101A", 8 * n * 1.25, 5.5, 22), mk(self, "A100", "P101B", 8 * n * 1.25, 5.5, 22)])
        self.p102 = PumpSet(self, [mk(self, "A100", "P102A", 4 * n * 1.25, 5.5, 14), mk(self, "A100", "P102B", 4 * n * 1.25, 5.5, 14)])

        # A200 Reaktion
        self.reactors: list[Reactor] = []
        self.coolers: list[Cooler] = []
        self.product_sets: list[PumpSet] = []
        for i in range(1, n + 1):
            r = Reactor(self, "A200", f"R20{i}" if i < 10 else f"R2{i}", sp=85.0 + rnd.choice([0, 0, 2, -2, 3]))
            self.reactors.append(r)
            self.coolers.append(Cooler(self, "A200", f"E20{i}" if i < 10 else f"E2{i}", r))
            base = f"P20{i}" if i < 10 else f"P2{i}"
            self.product_sets.append(PumpSet(self, [mk(self, "A200", base + "A", 16, 4.5, 11, 1.8),
                                                    mk(self, "A200", base + "B", 16, 4.5, 11, 1.8)]))

        # A300 Destillation
        self.column = Column(self, "A300", "K301", Reactor.NOM_FEED * n)
        self.p301 = PumpSet(self, [mk(self, "A300", "P301A", 30 * n, 4.0, 18), mk(self, "A300", "P301B", 30 * n, 4.0, 18)])
        self.p302 = PumpSet(self, [mk(self, "A300", "P302A", 8 * n, 3.5, 9, 1.2), mk(self, "A300", "P302B", 8 * n, 3.5, 9, 1.2)])

        # A400 Energie / Hilfssysteme
        cw_flow = 220.0 * n + 300
        self.p401 = PumpSet(self, [mk(self, "A400", f"P401{c}", cw_flow / 2, 3.8, 95) for c in "ABC"], duty=2)
        self.tower = CoolingTower(self, "A400", "CT401", self.p401, cw_flow)
        self.compressors = [Compressor(self, "A400", f"C401{c}") for c in "ABC"]
        self.air = AirSystem(self, "A400", "PA401", self.compressors)
        self.steam = SteamHeader(self, "A400", "D401")

        # A500 Produktlager
        self.t501 = Tank(self, "A500", "T501", 1500, rnd.uniform(20, 70), 32.0)
        self.t502 = Tank(self, "A500", "T502", 1500, rnd.uniform(10, 40), 32.0)
        self.t503 = Tank(self, "A500", "T503", 600, rnd.uniform(15, 60), 55.0)
        self.p501 = PumpSet(self, [mk(self, "A500", "P501", 150, 4.0, 45)], auto=False)
        self.active_product = self.t501 if self.t501.level < self.t502.level else self.t502

        sets = [self.p101, self.p102, *self.product_sets, self.p301, self.p302, self.p401, self.p501]
        self.pumpsets = sets
        self.pumps = [p for s in sets for p in s.pumps]
        tanks = [self.t101, self.t102, self.t501, self.t502, self.t503]
        self.tanks = tanks

        def pw(s):
            return lambda: sum(p.power_kw() for p in s.pumps)
        agit = lambda: sum((22 + 9 * r.feed / Reactor.NOM_FEED) for r in self.reactors if r.state)
        self.meters = [
            EnergyMeter(self, "A100", "EM-A100", 12, [pw(self.p101), pw(self.p102)]),
            EnergyMeter(self, "A200", "EM-A200", 35, [agit, *[pw(s) for s in self.product_sets]]),
            EnergyMeter(self, "A300", "EM-A300", 25, [pw(self.p301), pw(self.p302)]),
            EnergyMeter(self, "A400", "EM-A400", 30, [pw(self.p401), lambda: 22 * self.tower.fans,
                                                     lambda: sum(c.fields()["power"] for c in self.compressors)]),
            EnergyMeter(self, "A500", "EM-A500", 10, [pw(self.p501)]),
        ]
        self.summary = PlantSummary(self, "A000", "WERK")
        self.units: list[Unit] = [self.t101, self.t102, *self.reactors, *self.coolers, self.column,
                                  self.tower, *self.compressors, self.air, self.steam,
                                  self.t501, self.t502, self.t503, *self.pumps, *self.meters, self.summary]

    # -- Umgebung ------------------------------------------------------------
    @property
    def hour(self) -> float:
        lt = time.localtime(self.ts)
        return lt.tm_hour + lt.tm_min / 60

    def _ambient(self) -> float:
        doy = time.localtime(self.ts).tm_yday
        season = 10 - 9 * math.cos(2 * math.pi * (doy - 15) / 365)
        return season + 5 * math.sin(2 * math.pi * (self.hour - 9) / 24) + self.weather

    # -- Störfälle -----------------------------------------------------------
    def _chance(self, per_hour: float, dt: float) -> bool:
        return self.rnd.random() < per_hour * self.incident_rate * dt / HOUR

    def incidents(self, dt):
        rnd = self.rnd
        # Lagerschaden (immer nur einer gleichzeitig)
        if self._chance(0.04, dt) and not any(p.deg_rate for p in self.pumps):
            cand = [p for p in self.pumps if p.running and p.name != "P501"]
            if cand:
                p = rnd.choice(cand)
                p.deg_rate = 1.0 / (rnd.uniform(5, 36) * HOUR)
                log.info("%s %s: beginnender Lagerschaden", fmt_ts(self.ts), p.name)
        # elektrischer Pumpen-Trip
        if self._chance(0.03, dt):
            cand = [p for p in self.pumps if p.running]
            if cand:
                rnd.choice(cand).trip("Motorschutz ausgelöst", rnd.uniform(0.5, 3))
        # Kompressor-Trip
        if self._chance(0.02, dt):
            cand = [c for c in self.compressors if c.mode == 2]
            if cand:
                c = rnd.choice(cand)
                c.repair_until = self.ts + rnd.uniform(1, 5) * HOUR
                c.mode = 0
                log.info("%s %s: Störabschaltung", fmt_ts(self.ts), c.name)
        # Kühlwasserstörung (Spannungseinbruch, alle Kühlwasserpumpen fallen aus)
        if self._chance(0.004, dt):
            self.p401.blackout_until = self.ts + rnd.uniform(90, 420)
            log.info("%s Kühlwasserausfall (Spannungseinbruch)", fmt_ts(self.ts))
        # Dampfdruckeinbruch (Kesselstörung)
        if self._chance(0.006, dt):
            self.steam.dip_until = self.ts + rnd.uniform(600, 2400)
            log.info("%s Dampfdruckeinbruch (Kesselstörung)", fmt_ts(self.ts))
        # Fluten der Kolonne
        if self._chance(0.02, dt):
            self.column.start_flooding()
        # Sensorfehler
        if self._chance(0.08, dt):
            u = rnd.choice([u for u in self.units if u.NOISE])
            f = rnd.choice(list(u.NOISE))
            if (u.name, f) not in self.faults:
                mode = rnd.choice(["frozen", "frozen", "dropout"])
                self.faults[(u.name, f)] = (self.ts + rnd.uniform(10, 120) * 60, mode, None)
                log.info("%s Sensorfehler %s.%s (%s)", fmt_ts(self.ts), u.name, f, mode)
        for k, (until, mode, _) in list(self.faults.items()):
            if self.ts >= until:
                del self.faults[k]
                self.freeze_values.pop(k, None)
        # Reinigung bei starkem Fouling (immer nur ein Reaktor)
        if not any(r.state == 4 for r in self.reactors):
            for r in self.reactors:
                if r.state == 2 and r.ua < 0.72:
                    r.go(4, rnd.uniform(4, 8), "Reinigung wegen Fouling")
                    break
        # Lastwechsel
        if self.ts >= self.next_load_change:
            self.load_target = rnd.choice([0.8, 0.85, 0.9, 0.95, 0.95, 1.0, 1.0, 1.05])
            self.next_load_change = self.ts + rnd.uniform(4, 18) * HOUR
            log.info("%s Lastvorgabe %.0f %%", fmt_ts(self.ts), 100 * self.load_target)

    # -- Simulation ----------------------------------------------------------
    def substep(self, dt):
        rnd = self.rnd
        self.ts += dt
        self.weather = clamp(self.weather + rnd.gauss(0, 0.004) * dt ** 0.5 - 0.00002 * self.weather * dt, -6, 6)
        self.humidity = clamp(self.humidity + rnd.gauss(0, 0.0004) * dt ** 0.5 + 0.00002 * (0.65 - self.humidity) * dt,
                              0.3, 0.95)
        self.ambient = self._ambient()
        self.incidents(dt)
        step = 0.0002 * dt
        self.load = clamp(self.load_target, self.load - step, self.load + step)

        # Kühlwasser
        self.tower.heat_kw = (sum(r.q_c * 30 for r in self.reactors) + sum(c.duty for c in self.coolers)
                              + 520 * self.column.steam + 150)
        self.tower.substep(dt)
        self.cw_supply = self.tower.supply
        self.cw_avail = self.p401.delivered()
        self.air.substep(dt)
        self.steam.substep(dt)

        # Rohstoffe
        feed_a = sum(r.feed for r in self.reactors) * 8 / 12
        feed_b = sum(r.feed for r in self.reactors) * 4 / 12
        self.p101.substep(dt, feed_a)
        self.p102.substep(dt, feed_b)
        for t, out in ((self.t101, feed_a), (self.t102, feed_b)):
            t.outflow = out
            if t.level < 22 and not t.transfer:
                t.transfer = 1
                log.info("%s %s: Anlieferung Rohstoff", fmt_ts(self.ts), t.name)
            elif t.level > 86 and t.transfer:
                t.transfer = 0
            t.inflow = 140.0 if t.transfer else 0.0
        lvl_ok = min(1.0, self.t101.level / 3, self.t102.level / 3)
        self.feed_avail = min(self.p101.delivered(), self.p102.delivered(), lvl_ok,
                              1.0 if self.air.pressure > 5.0 else 0.0)

        for r, c, ps in zip(self.reactors, self.coolers, self.product_sets):
            r.substep(dt)
            c.substep(dt)
            ps.substep(dt, r.feed)
        self.product_pumps_avail = (sum(ps.delivered() * r.feed for r, ps in zip(self.reactors, self.product_sets))
                                    / max(sum(r.feed for r in self.reactors), 1e-6))
        col = self.column
        col.substep(dt)
        self.p301.substep(dt, col.reflux)
        self.p302.substep(dt, col.bottoms)

        # Produkttanks: abwechselnd befüllen, volle Tanks verladen
        on_spec = col.purity >= 98.5
        other = self.t502 if self.active_product is self.t501 else self.t501
        if self.active_product.level > 88 and other.level < 60:
            self.active_product, other = other, self.active_product
            other.transfer = 1
            log.info("%s Umschaltung Produkttank auf %s, Verladung %s", fmt_ts(self.ts),
                     self.active_product.name, other.name)
        self.active_product.inflow = col.dist if on_spec else 0.0
        other.inflow = 0.0
        shipping = [t for t in (self.t501, self.t502) if t.transfer]
        for t in (self.t501, self.t502):
            if t.transfer and t.level < 12:
                t.transfer = 0
            t.outflow = 150.0 if t.transfer and t is not self.active_product else 0.0
        self.t503.inflow = col.bottoms + (0.0 if on_spec else col.dist)
        if self.t503.level > 80 and not self.t503.transfer:
            self.t503.transfer = 1
        elif self.t503.level < 15:
            self.t503.transfer = 0
        self.t503.outflow = 60.0 if self.t503.transfer else 0.0
        p501 = self.p501.pumps[0]
        if shipping and not p501.running and p501.available:
            p501.start()
        elif not shipping:
            p501.running = False
        self.p501.substep(dt, 150.0 if shipping else 0.0)
        for t in self.tanks:
            t.substep(dt)

        for u in (*self.meters, self.summary):
            u.substep(dt)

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
                node = {**tags, "id": f"ns={a.namespace};s={u.area}.{u.name}.{k}"}
                yield u.measurement, node, {k: v, **quality}
            for code, text, prio, active in u.alarms():
                alarm_count += bool(active)
                yield "alarm", {**tags, "alarm": f"{u.name}.{code}", "text": text, "priority": str(prio),
                                "id": f"ns={a.namespace};s={u.area}.{u.name}.ALM.{code}"}, {"active": bool(active)}
        self.alarm_count = alarm_count

    # -- Statusdatei ---------------------------------------------------------
    def save_state(self, path: str, ts: float):
        data = {"ts": ts, "units": {u.name: u.get_state() for u in self.units},
                "load_target": self.load_target, "load": self.load}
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
        self.load_target = data.get("load_target", self.load_target)
        self.load = data.get("load", self.load)
        for r in self.reactors:
            if r.state in (3, 4) and r.state_until < self.ts:
                r.state_until = self.ts + 60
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
    p = argparse.ArgumentParser(description="Metrik-Simulator Chemieanlage (Telegraf OPC UA) für VictoriaMetrics",
                                formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    p.add_argument("--url", default=env("VM_URL", "http://localhost:8428"), help="VictoriaMetrics-URL (env VM_URL)")
    p.add_argument("--path", default=env("VM_WRITE_PATH", "/write"),
                   help="Schreibpfad; Cluster: /insert/<tenant>/influx/write (env VM_WRITE_PATH)")
    p.add_argument("--user", default=env("VM_USER", None), help="Basic-Auth-Benutzer (env VM_USER)")
    p.add_argument("--password", default=env("VM_PASSWORD", None), help="Basic-Auth-Passwort (env VM_PASSWORD)")
    p.add_argument("--bearer-token", default=env("VM_BEARER_TOKEN", None), help="Bearer-Token (env VM_BEARER_TOKEN)")
    p.add_argument("--interval", type=int, default=int(env("CPG_INTERVAL", 10)),
                   help="Erfassungsintervall in s wie Telegraf 'interval' (env CPG_INTERVAL)")
    p.add_argument("--reactors", type=int, default=int(env("CPG_REACTORS", 3)),
                   help="Anzahl Reaktorstränge 1..9 (env CPG_REACTORS)")
    p.add_argument("--plant", default=env("CPG_PLANT", "werk-nord"), help="Tag 'plant' (env CPG_PLANT)")
    p.add_argument("--host", default=env("CPG_HOST", "opcua-gw-01"),
                   help="Tag 'host' = Telegraf-Rechner am OPC-UA-Server (env CPG_HOST)")
    p.add_argument("--namespace", type=int, default=int(env("CPG_NAMESPACE", 2)), help="OPC-UA-Namespace in der NodeId")
    p.add_argument("--tag", action="append", default=[t for t in env("CPG_TAGS", "").split(",") if "=" in t],
                   help="zusätzlicher Tag k=v wie Telegraf global_tags (mehrfach; env CPG_TAGS=k=v,k2=v2)")
    p.add_argument("--incident-rate", type=float, default=float(env("CPG_INCIDENT_RATE", 1.0)),
                   help="Faktor für die Häufigkeit von Störfällen, 0 = keine (env CPG_INCIDENT_RATE)")
    p.add_argument("--string-fields", action="store_true", default=env_bool("CPG_STRING_FIELDS"),
                   help="Feld 'Quality' wie Telegraf mitsenden (erzeugt 0-Zeitreihen) (env CPG_STRING_FIELDS=1)")
    p.add_argument("--state-file", default=env("CPG_STATE_FILE", ""),
                   help="Datei, in der Zähler und Anlagenzustand Neustarts überleben (env CPG_STATE_FILE)")
    p.add_argument("--backfill", type=int, default=int(env("CPG_BACKFILL", 0)),
                   help="vor dem Live-Betrieb N Minuten Historie erzeugen (env CPG_BACKFILL)")
    p.add_argument("--duration", type=int, default=0, help="nach N Sekunden beenden (0 = endlos)")
    p.add_argument("--timeout", type=float, default=10.0, help="HTTP-Timeout in s")
    p.add_argument("--max-buffer", type=int, default=int(env("CPG_MAX_BUFFER", 500_000)),
                   help="max. gepufferte Zeilen bei Verbindungsfehlern")
    p.add_argument("--stdout", action="store_true", help="Line Protocol zusätzlich auf stdout ausgeben")
    p.add_argument("--no-send", action="store_true", help="nichts senden (Testmodus)")
    p.add_argument("--seed", type=int, default=None, help="Zufalls-Seed")
    p.add_argument("-v", "--verbose", action="store_true", help="Debug-Ausgaben")
    a = p.parse_args()
    if not 1 <= a.reactors <= 9 or a.interval < 1:
        p.error("--reactors muss 1..9 und --interval >= 1 sein")
    a.extra_tags = dict(t.split("=", 1) for t in a.tag)
    if not a.host:
        a.host = socket.gethostname()
    return a


def main():
    args = parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr)
    iv = args.interval
    now = time.time()
    start = math.floor(now / iv) * iv - args.backfill * 60
    plant = Plant(args, start)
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

    log.info("Starte: Anlage %s, %d Reaktoren, %d Pumpen, %d Anlagenteile, Intervall %d s, Ziel %s",
             args.plant, len(plant.reactors), len(plant.pumps), len(plant.units), iv,
             "(kein Versand)" if args.no_send else sender.url)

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
