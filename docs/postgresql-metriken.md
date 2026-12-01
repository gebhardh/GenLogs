# PostgreSQL – Metrik-Referenz

Vollständige Liste der Metriken von `source/pg_metrics_gen.py`, wie sie in VictoriaMetrics ankommen. Überblick und Konfiguration stehen in der [README](../README.md#postgresql-metrik-generator-telegraf-format).

Der Generator bildet das Telegraf-Plugin **`inputs.postgresql`** nach. Telegraf liest je Server zwei Sichten:

- `SELECT * FROM pg_stat_database`: eine Zeile je Datenbank
- `SELECT * FROM pg_stat_bgwriter`: eine Zeile je Server

Alles landet in der Messgröße `postgresql`. VictoriaMetrics speichert jede Spalte als `postgresql_<spalte>`, z.B. `postgresql_xact_commit`. Spalten mit Zeitstempeln (`stats_reset` u.a.) verwirft Telegraf.

## Tags

| Tag | Wert |
|---|---|
| `host` | Servername, Standard `pg-1` … `pg-4` (`--hosts`, `--host-prefix`) |
| `server` | bereinigte Verbindungsadresse aus der Telegraf-Konfiguration, Standard `host=localhost user=telegraf dbname=postgres` (`--server-tag`) |
| `db` | Datenbankname; bei den `pg_stat_bgwriter`-Werten die Verbindungs-DB (`--connection-db`, Standard `postgres`) |

Dazu kommen die zusätzlichen Tags aus `--tag`.

## Datenbanken

| Host | Anwendungsdatenbanken (Profil) |
|---|---|
| `pg-1` | `shop`, `orders`, `payments`, `inventory` (OLTP); `customers`, `catalog` (Web); `sessions`, `jobs` (Queue) |
| `pg-2` | `keycloak`, `nextcloud`, `mattermost` (Web); `grafana`, `gitea`, `wiki`, `cms` (klein); `zabbix` (Queue) |
| `pg-3` | `analytics`, `reporting`, `dwh_staging`, `ml_features` (Analyse); `events`, `metrics` (Queue); `audit` (Web); `archive` (klein) |
| `pg-4` | `billing`, `erp` (OLTP); `crm`, `documents` (Web); `hr` (klein); `notifications`, `scheduler` (Queue); `search_index` (Analyse) |

Auf jedem Host zusätzlich wie bei Telegrafs Standardkonfiguration:

- `postgres`, `template0`, `template1`: Systemdatenbanken; in `postgres` laufen nur Telegrafs eigene Abfragen
- `postgres_global` (ab PostgreSQL 12): die Zeile mit `datid = 0` für gemeinsame Kataloge. Sie hat keinen Datenbanknamen, Telegraf vergibt diesen. Sie liefert nur die befüllten Spalten (kein `numbackends`, keine `xact_*`, keine Sitzungswerte). Mit `--ignored-databases` fällt sie weg, wie bei Telegraf.

Bei anderen Werten für `--hosts` oder `--dbs-per-host` werden die Namen der Reihe nach verteilt; Wiederholungen bekommen den Zusatz `_<hostnummer>`.

**Profile:**

| Profil | Commits/s in der Spitze | Cache-Trefferquote | Verbindungen | Tagesgang |
|---|---|---|---|---|
| OLTP | ca. 220 | 99,8 % | 20–60 | Abendspitze (Shop) |
| Web | ca. 90 | 99,7 % | 10–30 | Bürozeiten |
| Queue | ca. 150 | 99,9 % | 8–20 | gleichmäßig, viele Inserts und Deletes |
| klein | ca. 8 | 99,5 % | 3–10 | Bürozeiten |
| Analyse | ca. 12, aber sehr viele gelesene Zeilen | 93 % | 4–16 | nachts (Batch), viele Temp-Dateien |

## `pg_stat_database` – je Datenbank

Bis auf `datid` und `numbackends` sind alle Werte Zähler seit dem letzten Statistik-Reset; für Raten `rate()` bzw. `increase()` verwenden.

| Metrik | Einheit | ab Version | Bedeutung |
|---|---|---|---|
| `postgresql_datid` | – | | OID der Datenbank |
| `postgresql_numbackends` | Anzahl | | aktuelle Verbindungen (Gauge) |
| `postgresql_xact_commit` | Anzahl | | bestätigte Transaktionen |
| `postgresql_xact_rollback` | Anzahl | | zurückgerollte Transaktionen |
| `postgresql_blks_read` | Blöcke | | von der Platte gelesene Blöcke (8 KiB) |
| `postgresql_blks_hit` | Blöcke | | im Shared Buffer gefundene Blöcke |
| `postgresql_tup_returned` | Zeilen | | von Scans gelieferte Zeilen |
| `postgresql_tup_fetched` | Zeilen | | per Index abgerufene Zeilen |
| `postgresql_tup_inserted` | Zeilen | | eingefügte Zeilen |
| `postgresql_tup_updated` | Zeilen | | geänderte Zeilen |
| `postgresql_tup_deleted` | Zeilen | | gelöschte Zeilen |
| `postgresql_conflicts` | Anzahl | | wegen Recovery-Konflikten abgebrochene Abfragen (Standby) |
| `postgresql_temp_files` | Anzahl | | angelegte Temp-Dateien |
| `postgresql_temp_bytes` | Byte | | in Temp-Dateien geschriebene Daten |
| `postgresql_deadlocks` | Anzahl | | erkannte Deadlocks |
| `postgresql_checksum_failures` | Anzahl | 12 | Prüfsummenfehler |
| `postgresql_blk_read_time` | ms | | Zeit für Blocklesen (bei `track_io_timing`) |
| `postgresql_blk_write_time` | ms | | Zeit für Blockschreiben |
| `postgresql_session_time` | ms | 14 | Dauer aller Sitzungen |
| `postgresql_active_time` | ms | 14 | Zeit mit laufenden Abfragen |
| `postgresql_idle_in_transaction_time` | ms | 14 | Zeit „idle in transaction“ |
| `postgresql_sessions` | Anzahl | 14 | aufgebaute Sitzungen |
| `postgresql_sessions_abandoned` | Anzahl | 14 | vom Client abgebrochene Sitzungen |
| `postgresql_sessions_fatal` | Anzahl | 14 | durch Fehler beendete Sitzungen (z.B. `max_connections` erreicht) |
| `postgresql_sessions_killed` | Anzahl | 14 | vom Administrator beendete Sitzungen |
| `postgresql_parallel_workers_to_launch` | Anzahl | 18 | geplante Parallel-Worker |
| `postgresql_parallel_workers_launched` | Anzahl | 18 | gestartete Parallel-Worker |

Mit `--string-fields` kommt das Text-Feld `datname` hinzu. VictoriaMetrics kann es nicht speichern und legt dafür eine nutzlose 0-Zeitreihe an.

## `pg_stat_bgwriter` – je Server (Tag `db` = Verbindungs-DB)

| Metrik | Einheit | bis Version | Bedeutung |
|---|---|---|---|
| `postgresql_checkpoints_timed` | Anzahl | 16 | Checkpoints nach `checkpoint_timeout` (5 min) |
| `postgresql_checkpoints_req` | Anzahl | 16 | angeforderte Checkpoints (z.B. `max_wal_size` erreicht) |
| `postgresql_checkpoint_write_time` | ms | 16 | Zeit zum Schreiben der Checkpoints |
| `postgresql_checkpoint_sync_time` | ms | 16 | Zeit für fsync der Checkpoints |
| `postgresql_buffers_checkpoint` | Blöcke | 16 | vom Checkpointer geschriebene Puffer |
| `postgresql_buffers_clean` | Blöcke | | vom Background Writer geschriebene Puffer |
| `postgresql_maxwritten_clean` | Anzahl | | Stopps des Background Writers wegen `bgwriter_lru_maxpages` |
| `postgresql_buffers_backend` | Blöcke | 16 | direkt von Backends geschriebene Puffer |
| `postgresql_buffers_backend_fsync` | Anzahl | 16 | fsync durch Backends |
| `postgresql_buffers_alloc` | Blöcke | | belegte Puffer |

Ab PostgreSQL 17 liegen die Checkpoint-Werte in `pg_stat_checkpointer`. Telegraf liest diese Sicht nicht, deshalb liefert der Generator dann nur `buffers_clean`, `maxwritten_clean` und `buffers_alloc`.

## Spalten je PostgreSQL-Version (`--pg-version`)

| Version | Änderung |
|---|---|
| bis 11 | keine Zeile `postgres_global`, kein `checksum_failures` |
| 12 | `checksum_failures`, Zeile `postgres_global` |
| 14 | Sitzungswerte (`session_time`, `active_time`, `idle_in_transaction_time`, `sessions*`) |
| 17 | `pg_stat_bgwriter` ohne Checkpoint-Werte |
| 18 | `parallel_workers_to_launch`, `parallel_workers_launched` |

## Störfälle

Alle 10–40 Minuten beginnt einer dieser Störfälle auf einem zufälligen Host:

| Störfall | Dauer | Auswirkung |
|---|---|---|
| Lock-Konflikte | 3–10 min | in einer OLTP- oder Web-Datenbank 4- bis 10-mal mehr Rollbacks, mehr Verbindungen, 3–15 Deadlocks |
| Cache-Misses | 5–15 min | Trefferquote sinkt, mehr `blks_read` und Lesezeit, mehr Temp-Dateien |
| Verbindungssturm | 2–7 min | eine Datenbank belegt alle freien Verbindungen; über `max_connections` steigt `sessions_fatal` |
| Batch-Ladevorgang | 5–20 min | 15- bis 40-mal mehr Inserts, Temp-Dateien, angeforderte Checkpoints |
| Server-Absturz | 0,5–2 min | Lücke in den Daten, danach beginnen alle Zähler des Hosts bei 0 (Crash-Recovery verwirft die Statistik) |

Bei einem sauberen Neustart des Generators bleiben die Zähler erhalten, wenn `--state-file` gesetzt ist (wie PostgreSQL seine Statistik beim sauberen Neustart behält).

## Beispiel-Abfragen (MetricsQL)

```promql
# Transaktionen/s je Datenbank
sum by (host, db) (rate(postgresql_xact_commit[5m]) + rate(postgresql_xact_rollback[5m]))

# Cache-Trefferquote in % je Host
sum by (host) (rate(postgresql_blks_hit[5m]))
  / (sum by (host) (rate(postgresql_blks_hit[5m])) + sum by (host) (rate(postgresql_blks_read[5m]))) * 100

# Rollback-Anteil in % je Datenbank
rate(postgresql_xact_rollback[5m]) / (rate(postgresql_xact_commit[5m]) + rate(postgresql_xact_rollback[5m])) * 100

# Verbindungen je Host
sum by (host) (postgresql_numbackends)

# Deadlocks und abgewiesene Sitzungen in der letzten Stunde
sum by (host, db) (increase(postgresql_deadlocks[1h])) > 0
sum by (host, db) (increase(postgresql_sessions_fatal[1h])) > 0

# Temp-Dateien in Byte/s (zu kleines work_mem)
sum by (host, db) (rate(postgresql_temp_bytes[5m]))

# Anteil angeforderter Checkpoints (hoch = max_wal_size zu klein), bis PG 16
increase(postgresql_checkpoints_req[1h])
  / (increase(postgresql_checkpoints_req[1h]) + increase(postgresql_checkpoints_timed[1h])) * 100

# Statistik-Reset nach einem Absturz erkennen
resets(postgresql_xact_commit{db!~"template.*|postgres_global"}[1h]) > 0
```
