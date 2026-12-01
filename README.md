# GenLogs – Test- und Demodaten für Logging und Monitoring

Generatoren für realistische Logs und Metriken, die direkt an **VictoriaLogs**, **VictoriaMetrics** oder **OpenSearch** gesendet werden, dazu passende Dashboards und Installationsscripts für systemd-Services auf **Debian 13 (Trixie)**.

Alle Generatoren brauchen nur **Python 3 (≥ 3.9) ohne Zusatzpakete**.

## Inhalt

1. [Überblick](#überblick)
2. [Apache-Log-Generator für VictoriaLogs](#apache-log-generator-für-victorialogs)
3. [Apache-Log-Generator für OpenSearch](#apache-log-generator-für-opensearch)
4. [Kafka-Metrik-Generator](#kafka-metrik-generator-telegraf-format)
5. [PostgreSQL-Metrik-Generator](#postgresql-metrik-generator-telegraf-format)
6. [Metrik-Simulator Chemieanlage](#metrik-simulator-chemieanlage-telegraf-opc-ua)
7. [Metrik-Simulator Kläranlage](#metrik-simulator-kläranlage-telegraf-opc-ua)
8. [Python-Logging-Handler für VictoriaLogs](#python-logging-handler-für-victorialogs-vl_loggingpy)
9. [Dashboards](#dashboards)
10. [Tests](#tests)

---

## Überblick

```
GenLogs/
├── source/
│   ├── apache_loggen_victorialogs.py   Apache-JSON-Logs  -> VictoriaLogs
│   ├── apache_loggen_opensearch.py     Apache-JSON-Logs  -> OpenSearch
│   ├── kafka_metrics_gen.py            Kafka/JVM/Burrow-Metriken (Telegraf) -> VictoriaMetrics
│   ├── pg_metrics_gen.py               PostgreSQL-Metriken (Telegraf)       -> VictoriaMetrics
│   ├── chem_plant_metrics_gen.py       Chemieanlage (Telegraf OPC UA)       -> VictoriaMetrics
│   ├── wwtp_metrics_gen.py             Kläranlage (Telegraf OPC UA)         -> VictoriaMetrics
│   └── vl_logging.py                   logging.Handler für VictoriaLogs
├── install-loggen-apache.sh            Service apache-loggen
├── install-loggen-opensearch.sh        Service apache-loggen-opensearch
├── install-kafka-metrics-gen.sh        Service kafka-metrics-gen
├── install-pg-metrics-gen.sh           Service pg-metrics-gen
├── install-chem-plant-metrics-gen.sh   Service chem-plant-metrics-gen
├── install-wwtp-metrics-gen.sh         Service wwtp-metrics-gen
├── Dashboards/                         Grafana- und OpenSearch-Dashboards
├── docs/                               Metrik-Referenzen (Kafka, PostgreSQL, Chemieanlage, Kläranlage)
└── tests/                              Unit-Tests für vl_logging
```

| Generator | Ziel | Format | Installer | Service | Einstellungen |
|---|---|---|---|---|---|
| `apache_loggen_victorialogs.py` | VictoriaLogs | JSON Lines | `install-loggen-apache.sh` | `apache-loggen` | `/etc/default/apache-loggen` |
| `apache_loggen_opensearch.py` | OpenSearch | Bulk-API | `install-loggen-opensearch.sh` | `apache-loggen-opensearch` | `/etc/default/apache-loggen-opensearch` |
| `kafka_metrics_gen.py` | VictoriaMetrics | Influx Line Protocol | `install-kafka-metrics-gen.sh` | `kafka-metrics-gen` | `/etc/default/kafka-metrics-gen` |
| `pg_metrics_gen.py` | VictoriaMetrics | Influx Line Protocol | `install-pg-metrics-gen.sh` | `pg-metrics-gen` | `/etc/default/pg-metrics-gen` |
| `chem_plant_metrics_gen.py` | VictoriaMetrics | Influx Line Protocol | `install-chem-plant-metrics-gen.sh` | `chem-plant-metrics-gen` | `/etc/default/chem-plant-metrics-gen` |
| `wwtp_metrics_gen.py` | VictoriaMetrics | Influx Line Protocol | `install-wwtp-metrics-gen.sh` | `wwtp-metrics-gen` | `/etc/default/wwtp-metrics-gen` |

### Gemeinsame Eigenschaften

- Alle Optionen gehen als Kommandozeilenparameter oder Umgebungsvariable (`--help` zeigt beide).
- `--stdout` gibt die Daten zusätzlich aus, `--no-send` sendet nichts (Testmodus).
- `--backfill N` erzeugt vor dem Live-Betrieb N Minuten Historie, `--duration N` beendet nach N Sekunden, `--seed N` macht die Daten reproduzierbar.
- Ist das Ziel nicht erreichbar, werden die Daten gepuffert und nachgesendet (`--max-buffer`).
- Jede Minute wird eine Statuszeile nach stderr bzw. ins Journal geschrieben.

### Installation als Service

Die Installer liegen im Hauptverzeichnis und holen das Script aus `source/`. Sie können aus jedem Verzeichnis aufgerufen werden:

```bash
sudo bash install-loggen-apache.sh     http://<victorialogs-host>:9428
sudo bash install-loggen-opensearch.sh https://<opensearch-host>:9200 admin   # Passwort wird abgefragt
sudo bash install-kafka-metrics-gen.sh http://<victoriametrics-host>:8428
sudo bash install-pg-metrics-gen.sh    http://<victoriametrics-host>:8428
sudo bash install-chem-plant-metrics-gen.sh http://<victoriametrics-host>:8428
sudo bash install-wwtp-metrics-gen.sh  http://<victoriametrics-host>:8428
```

Jeder Installer

- installiert `python3`,
- legt einen System-User an (`loggen` für die Log-Generatoren, `metricsgen` für die Metrik-Generatoren),
- kopiert das Script nach `/opt/<service>/`,
- legt die Einstellungen in `/etc/default/<service>` an (eine bestehende Datei bleibt unverändert; Dateien mit Zugangsdaten bekommen die Rechte `0600`),
- richtet einen gehärteten systemd-Service ein und startet ihn.

Die Scripts können gefahrlos mehrfach laufen, z. B. um eine neue Version des Generators einzuspielen.

Betrieb:

```bash
systemctl status <service>
journalctl -u <service> -f
sudo nano /etc/default/<service> && sudo systemctl restart <service>
```

> `*_BACKFILL` wirkt bei **jedem** Neustart des Service. Für den Dauerbetrieb auf `0` lassen.

---

## Apache-Log-Generator für VictoriaLogs

`source/apache_loggen_victorialogs.py` erzeugt Apache-Access-Logs im JSON-Format (siehe [LogFormat](#logformat)), **2 bis 20 Logs pro Sekunde** (zufällig), und sendet sie an VictoriaLogs. Das passende Grafana-Dashboard ist `Dashboards/grafana-dashboard-apache-victorialogs.json`.

Bei der Installation wird das Script als `/opt/apache-loggen/apache_loggen.py` abgelegt (Name kompatibel zu älteren Installationen).

### LogFormat

Der Generator erzeugt Einträge exakt in diesem Apache-Format:

```apache
LogFormat "{ \
 \"@timestamp\":\"%{%FT%T%z}t\", \
 \"client_ip\":\"%a\", \
 \"client_port\":\"%{remote}p\", \
 \"server_ip\":\"%A\", \
 \"X-Forwarded-For\":\"%{X-Forwarded-For}i\", \
 \"user\":\"%u\", \
 \"REMOTE_USER\":\"%{REMOTE_USER}i\", \
 \"JSESSIONID\":\"%{JSESSIONID}C\", \
 \"pid\":\"%p\", \
 \"protocol\":\"%H\", \
 \"http_method\":\"%m\", \
 \"vhost\":\"%{Host}i\", \
 \"service_port\":\"%p\", \
 \"path\":\"%U\", \
 \"query_string\":\"%q\", \
 \"referer\":\"%{Referer}i\", \
 \"user_agent\":\"%{User-agent}i\", \
 \"response_code\":\"%>s\", \
 \"response_location\":\"%{Location}o\", \
 \"Content-Type\":\"%{Content-Type}o\", \
 \"bytes_in\":\"%I\", \
 \"bytes_out\":\"%O\", \
 \"keepalive\":\"%X\", \
 \"duration_micros\":\"%D\", \
 }" logstash_json
```

> **Hinweise zum Original-LogFormat**
> - `pid` verwendet `%p`, das ist der **Server-Port**. Die Prozess-ID wäre **`%P`**. Der Generator schreibt realistische Worker-PIDs; in der echten Apache-Konfiguration sollte `%P` stehen.
> - Hinter `duration_micros` steht ein **Komma vor `}`**. Damit ist die Ausgabe des echten Apache kein gültiges JSON. Das Komma sollte entfernt werden.

### Beispiel-Eintrag

```json
{"@timestamp":"2026-10-26T20:20:34+0100","client_ip":"84.136.211.22","client_port":"33456","server_ip":"10.0.1.12","X-Forwarded-For":"-","user":"-","REMOTE_USER":"-","JSESSIONID":"-","pid":"15668","protocol":"HTTP/2.0","http_method":"GET","vhost":"shop.example.de","service_port":"443","path":"/suche","query_string":"?q=webcam","referer":"-","user_agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:144.0) Gecko/20100101 Firefox/144.0","response_code":"200","response_location":"-","Content-Type":"text/html; charset=UTF-8","bytes_in":"766","bytes_out":"101720","keepalive":"+","duration_micros":"200394","_msg":"84.136.211.22 \"GET /suche?q=webcam HTTP/2.0\" 200 101720 200394us"}
```

### Simulierte Daten

- **Drei vhosts:** `www.<domain>` (Website), `shop.<domain>` (Shop mit Sessions/`JSESSIONID`), `api.<domain>` (REST-API mit Basic-Auth-Usern)
- **Clients:** ca. 400 Clients mit ungleicher Verteilung (wenige Clients erzeugen viel Traffic): Browser, Suchmaschinen-Bots, API-Clients, Scanner; ein Teil der Browser hinter Firmen-Proxys mit `X-Forwarded-For`
- **Statuscodes:** realistisch gemischt (200, 201, 204, 301 bei Port 80, 302 bei Login/Formularen, 304 bei Static-Assets, 4xx bei Scannern und fehlerhaften Requests, 5xx als Grundrauschen)
- **Antwortzeiten:** lognormal verteilt je Ressourcentyp (statisch, Seite, API, Checkout)
- **Störfälle:** alle 10 bis 40 Minuten auf einem zufälligen vhost für 1 bis 4 Minuten mit vielen 5xx-Fehlern und erhöhten Antwortzeiten, damit im Dashboard auch Auffälligkeiten sichtbar werden

### Konfiguration

| Parameter | Umgebungsvariable | Standard | Bedeutung |
|---|---|---|---|
| `--url` | `VL_URL` | `http://localhost:9428` | Basis-URL von VictoriaLogs |
| `--min-rate` | `LOGGEN_MIN_RATE` | `2` | min. Logs pro Sekunde |
| `--max-rate` | `LOGGEN_MAX_RATE` | `20` | max. Logs pro Sekunde |
| `--domain` | `LOGGEN_DOMAIN` | `example.de` | Domain für `www.`, `shop.`, `api.` |
| `--stream-fields` | `LOGGEN_STREAM_FIELDS` | `vhost` | Felder, die in VictoriaLogs den Log-Stream bilden |
| `--backfill N` | `LOGGEN_BACKFILL` | `0` | vor dem Live-Betrieb N Minuten Historie erzeugen |
| `--no-msg` | `LOGGEN_NO_MSG=1` | aus | kein zusätzliches `_msg`-Feld |
| `--account-id` | `VL_ACCOUNT_ID` | – | Tenant AccountID (optional) |
| `--project-id` | `VL_PROJECT_ID` | – | Tenant ProjectID (optional) |
| `--timeout` | `LOGGEN_TIMEOUT` | `5` | HTTP-Timeout in Sekunden |
| `--max-buffer` | `LOGGEN_MAX_BUFFER` | `50000` | max. gepufferte Einträge bei Verbindungsfehlern |
| `--duration N` | – | `0` | nach N Sekunden beenden (0 = endlos) |
| `--stdout` | – | aus | Einträge zusätzlich auf stdout ausgeben |
| `--no-send` | – | aus | nichts senden (Testmodus) |
| `--seed N` | – | – | Zufalls-Seed für reproduzierbare Daten |
| `-v` | – | aus | Debug-Ausgaben |

### Manuelle Nutzung

```bash
# nur auf der Konsole ausgeben, nichts senden
./source/apache_loggen_victorialogs.py --stdout --no-send

# an VictoriaLogs senden
./source/apache_loggen_victorialogs.py --url http://192.168.1.50:9428

# erst eine Stunde Historie erzeugen, dann live weiter
./source/apache_loggen_victorialogs.py --url http://192.168.1.50:9428 --backfill 60
```

### Versand an VictoriaLogs

Gesendet wird gebündelt an den JSON-Lines-Endpunkt:

```
POST /insert/jsonline?_time_field=@timestamp&_stream_fields=vhost
Content-Type: application/stream+json
```

Wichtig zu wissen:

- **Content-Type ist Pflicht.** Ohne `Content-Type: application/stream+json` verwirft VictoriaLogs den Body stillschweigend und antwortet trotzdem mit HTTP 200. Bei eigenen Tests mit `curl` den Header unbedingt angeben:
  ```bash
  echo '{"_msg":"test"}' | curl -X POST -H 'Content-Type: application/stream+json' \
       --data-binary @- 'http://localhost:9428/insert/jsonline'
  ```
- **`@timestamp`** im Apache-Format (`2026-10-26T20:16:21+0100`, Zeitzone ohne Doppelpunkt) wird korrekt gelesen. VictoriaLogs übernimmt das Feld als `_time` und speichert es nicht zusätzlich unter dem alten Namen.
- **`_msg`:** Das Apache-Format hat kein Nachrichtenfeld. Der Generator fügt daher eine kurze Zeile hinzu (`IP "METHODE PFAD PROTOKOLL" STATUS BYTES DAUERus`), die in den Logansichten als Nachricht erscheint.
- **Leere Felder** (z. B. `query_string: ""`) speichert VictoriaLogs nicht.

Getestet mit VictoriaLogs **v1.53.0**.

---

## Apache-Log-Generator für OpenSearch

`source/apache_loggen_opensearch.py` erzeugt dieselben Daten wie der VictoriaLogs-Generator, schreibt sie aber über die **Bulk-API** in Tagesindizes (Standard `apache-logs-%Y.%m.%d`). Beim Start wird ein Index-Template mit passenden Feldtypen angelegt. Das Nachrichtenfeld heißt hier `message` statt `_msg`.

Wichtige Optionen (vollständig: `--help`):

| Parameter | Umgebungsvariable | Standard | Bedeutung |
|---|---|---|---|
| `--url` | `OS_URL` | `https://localhost:9200` | OpenSearch-URL |
| `--user` / `--password` | `OS_USER` / `OS_PASSWORD` | – | Basic Auth; Passwort besser per Umgebungsvariable (erscheint nicht in `ps`) |
| `--insecure` | `OS_INSECURE=1` | aus | TLS-Zertifikat nicht prüfen (z. B. Demo-Zertifikate) |
| `--ca-cert` | `OS_CA_CERT` | – | CA-Zertifikat (PEM) zum Prüfen des Servers |
| `--index` | `OS_INDEX` | `apache-logs-%Y.%m.%d` | Indexname, strftime-Platzhalter erlaubt |
| `--template-name` | `OS_TEMPLATE_NAME` | `apache-logs` | Name des Index-Templates |
| `--no-template` | `OS_NO_TEMPLATE=1` | aus | kein Index-Template anlegen |
| `--shards` / `--replicas` | `OS_SHARDS` / `OS_REPLICAS` | `1` / `0` | Shards und Replikate je Index |
| `--flush-interval` | `LOGGEN_FLUSH_INTERVAL` | `1` | Sekunden zwischen zwei Bulk-Anfragen |

Dazu `--min-rate`, `--max-rate`, `--domain`, `--backfill`, `--no-msg` wie beim VictoriaLogs-Generator.

```bash
OS_PASSWORD='...' ./source/apache_loggen_opensearch.py --url https://opensearch:9200 --user admin
./source/apache_loggen_opensearch.py --url https://localhost:9200 --insecure
```

Der Installer `install-loggen-opensearch.sh` fragt das Passwort interaktiv ab (oder liest `OS_PASSWORD`) und schreibt es in `/etc/default/apache-loggen-opensearch` mit Rechten `0600`. Das passende Dashboard ist `Dashboards/opensearch-dashboards-apache-logs.ndjson`.

---

## Kafka-Metrik-Generator (Telegraf-Format)

`source/kafka_metrics_gen.py` erzeugt Kafka-Metriken so, wie Telegraf sie liefert, und sendet sie im **Influx Line Protocol** an VictoriaMetrics.

Nachgebildet werden:

- **`inputs.jolokia2_agent`** mit der offiziellen Vorlage `kafka.conf` (Präfix `kafka_`): `kafka_controller`, `kafka_replica_manager`, `kafka_purgatory`, `kafka_request`, `kafka_topics`, `kafka_topic`, `kafka_partition` (mit `--zookeeper` zusätzlich `kafka_zookeeper`)
- **JVM** nach `java.conf`: `java_runtime`, `java_memory`, `java_garbage_collector`, `java_last_garbage_collection`, `java_threading`, `java_class_loading`, `java_memory_pool`
- **`inputs.burrow`** (Consumer-Lag): `burrow_group`, `burrow_partition`, `burrow_topic`

In VictoriaMetrics heißen die Metriken `<messgröße>_<feld>`, z. B. `kafka_topics_BytesInPerSec.Count` oder `burrow_group_total_lag`.

Alle Metriken mit Bedeutung, Tags, Burrow-Statuscodes, Störfälle und Beispiel-Abfragen: [docs/kafka-metriken.md](docs/kafka-metriken.md).

Simuliert wird ein KRaft-Cluster (Standard 3 Broker, 7 Topics) mit Tagesgang und Störfällen: langsame oder stehende Consumer-Gruppe (Lag, Burrow WARN/ERR), hinterherhängender Follower (UnderReplicatedPartitions, ISR-Shrinks), Broker-Neustart (Datenlücke, Zähler-Reset, Leader-Wechsel) und Lastspitzen.

Wichtige Optionen (vollständig: `--help`):

| Parameter | Umgebungsvariable | Standard | Bedeutung |
|---|---|---|---|
| `--url` | `VM_URL` | `http://localhost:8428` | VictoriaMetrics-URL |
| `--path` | `VM_WRITE_PATH` | `/write` | Schreibpfad; Cluster: `/insert/<tenant>/influx/write` |
| `--user` / `--password` / `--bearer-token` | `VM_USER` / `VM_PASSWORD` / `VM_BEARER_TOKEN` | – | Authentifizierung |
| `--interval` | `KMG_INTERVAL` | `10` | Erfassungsintervall in Sekunden |
| `--brokers` | `KMG_BROKERS` | `3` | Anzahl Broker |
| `--cluster` | `KMG_CLUSTER` | `kafka-prod` | Clustername für Burrow |
| `--topics` | `KMG_TOPICS` | – | eigene Topics `name:partitionen,...` |
| `--tag k=v` | `KMG_TAGS=k=v,k2=v2` | – | zusätzliche Tags wie Telegraf `global_tags` |
| `--no-burrow` / `--no-java` / `--no-kafka` | – | aus | Metrikgruppen abschalten |
| `--state-file` | `KMG_STATE_FILE` | – | Offsets überleben Neustarts |
| `--backfill` | `KMG_BACKFILL` | `0` | Minuten Historie vor dem Live-Betrieb |

Der Service speichert seinen Zustand in `/var/lib/kafka-metrics-gen/state.json`. Dashboard: `Dashboards/grafana-dashboard-kafka-victoriametrics.json`.

---

## PostgreSQL-Metrik-Generator (Telegraf-Format)

`source/pg_metrics_gen.py` bildet das Telegraf-Plugin **`inputs.postgresql`** nach und sendet im Influx Line Protocol an VictoriaMetrics:

- `pg_stat_database`: eine Zeile je Datenbank
- `pg_stat_bgwriter`: eine Zeile je Server (Tag `db` = Verbindungs-DB)
- Messgröße `postgresql`, Tags `host`, `server`, `db`; in VictoriaMetrics z. B. `postgresql_xact_commit`, `postgresql_blks_hit`

Alle Metriken mit Einheit und Versionsabhängigkeit, Datenbanken, Störfälle und Beispiel-Abfragen: [docs/postgresql-metriken.md](docs/postgresql-metriken.md).

Die Spalten hängen von `--pg-version` ab (Standard 16): ab 12 `checksum_failures`, ab 14 Session-Statistiken, ab 17 `pg_stat_bgwriter` ohne Checkpoint-Spalten, ab 18 `parallel_workers_*`.

Simuliert werden 4 Hosts mit je 8 Anwendungsdatenbanken (plus `postgres`, `template0`, `template1` und `postgres_global`) mit Tagesgang und Störfällen: Lock-Konflikte/Deadlocks, Cache-Misses, Verbindungssturm, Batch-Ladevorgang, Server-Absturz mit Statistik-Reset.

Wichtige Optionen (vollständig: `--help`):

| Parameter | Umgebungsvariable | Standard | Bedeutung |
|---|---|---|---|
| `--url`, `--path`, Auth | wie beim Kafka-Generator | | |
| `--interval` | `PMG_INTERVAL` | `10` | Erfassungsintervall in Sekunden |
| `--hosts` | `PMG_HOSTS` | `4` | Anzahl Hosts |
| `--dbs-per-host` | `PMG_DBS_PER_HOST` | `8` | Anwendungsdatenbanken je Host |
| `--pg-version` | `PMG_PG_VERSION` | `16` | PostgreSQL-Hauptversion |
| `--ignored-databases` | `PMG_IGNORED_DATABASES` | – | wie Telegraf `ignored_databases` |
| `--tag k=v` | `PMG_TAGS=k=v,k2=v2` | – | zusätzliche Tags |
| `--state-file` | `PMG_STATE_FILE` | – | Zähler überleben Neustarts |
| `--backfill` | `PMG_BACKFILL` | `0` | Minuten Historie vor dem Live-Betrieb |

Der Service speichert seinen Zustand in `/var/lib/pg-metrics-gen/state.json`. Dashboard: `Dashboards/grafana-dashboard-postgresql-victoriametrics.json`.

---

## Metrik-Simulator Chemieanlage (Telegraf OPC UA)

`source/chem_plant_metrics_gen.py` simuliert die Prozesswerte eines kontinuierlich betriebenen Chemiebetriebs, so wie Telegraf (`inputs.opcua`) sie aus dem Prozessleitsystem liest, und sendet sie im Influx Line Protocol an VictoriaMetrics. Dashboard: `Dashboards/grafana-dashboard-chemieanlage-victoriametrics.json`.

### Anlage

| Bereich | Anlagenteile | Messgrößen (Auswahl) |
|---|---|---|
| **A100 Tanklager** | Rohstofftanks T101/T102, Zulaufpumpen P101A/B, P102A/B | Füllstand, Volumen, Temperatur; Rohstoffanlieferung bei < 22 % |
| **A200 Reaktion** | Rührkesselreaktoren R201…R20N (Standard 3), Produktkühler E201…, Produktpumpen P201A/B… | Temperatur Ist/Soll, Kühl-/Heizventil (Split-Range-PI-Regler), Druck, Füllstand, Zulauf, Umsatz, Kühlmantel, Rührwerk, Zustand |
| **A300 Destillation** | Kolonne K301, Rücklaufpumpen P301A/B, Sumpfpumpen P302A/B | Mengenströme, Kopf-/Sumpftemperatur, Differenzdruck, Heizdampf, Reinheit |
| **A400 Energie** | Kühlturm CT401 mit Pumpen P401A/B/C, Instrumentenluft PA401 mit Kompressoren C401A/B/C, Dampfnetz D401, Energiezähler EM-A100…A500 | Vor-/Rücklauf, Lüfterstufen, Netzdruck, Kompressor-Last/Leerlauf, Dampfdruck, Leistung, Energiezähler |
| **A500 Produktlager** | Produkttanks T501/T502 (abwechselnd befüllt und verladen), Rückstand T503, Verladepumpe P501 | Füllstand, Verladung aktiv |

Alle Pumpen liefern `running`, `flow`, `discharge_pressure`, `motor_current`, `speed`, `vibration`, `bearing_temperature`, `operating_hours` und `starts`. Pumpengruppen laufen im Betrieb/Reserve-Wechsel mit automatischem Anlauf der Reserve und wöchentlicher Umschaltung.

Die Werte folgen einfachen physikalischen Modellen (Wärmebilanz der Reaktoren mit exothermer Reaktion, Pumpenkennlinien, Druckluftnetz mit Last-/Leerlaufregelung, Kühlturm mit Lüftern und Bypass) und einem Tagesgang der Außentemperatur.

### Störfälle

| Störfall | Auswirkung im Dashboard |
|---|---|
| Lagerschaden einer Pumpe | Schwingung und Lagertemperatur steigen über 5–36 h, Abschaltung bei 11 mm/s, Reserve übernimmt, Reparatur einige Stunden |
| Motorschutz-Auslösung (Pumpe) | kurzer Mengeneinbruch, Reserve läuft an |
| Kompressor-Störung | Kompressor stundenweise aus, die anderen fahren durchgehend Last |
| Kühlwasserausfall (Spannungseinbruch) | Reaktortemperatur steigt schnell, Schnellabschaltung (TAHH), Wiederanfahren nach 20–50 min |
| Dampfdruckeinbruch | weniger Heizdampf an der Kolonne, Reinheit sinkt |
| Fluten der Kolonne | Differenzdruck steigt, Reinheit fällt, Operator reduziert Dampf |
| Fouling | Kühlventile der Reaktoren öffnen über Tage weiter, Produktkühler werden wärmer; Reinigung (Zustand „Reinigung“, 4–8 h) bei starkem Fouling |
| Sensorfehler | einzelne Werte frieren ein oder fehlen 10–120 min |
| Lastwechsel | Lastvorgabe 80–105 % alle 4–18 h |

`--incident-rate` skaliert die Häufigkeit (0 = keine Störfälle, 3 = dreimal so oft).

Alle Metriken mit Einheiten, alle Alarme mit Grenzwerten und Beispiel-Abfragen: [docs/chemieanlage-metriken.md](docs/chemieanlage-metriken.md).

### Datenformat

Wie bei Telegraf `inputs.opcua` ist jeder OPC-UA-Knoten eine eigene Zeile. Messgröße = Anlagenklasse (wie ein `[[inputs.opcua.group]]` mit `name`), Feld = Knotenname, Tags `host`, `plant`, `area`, `unit` und `id` (NodeId):

```
reactor,area=A200,host=opcua-gw-01,id=ns\=2;s\=A200.R201.temperature,plant=werk-nord,unit=R201 temperature=85.04 1796139860000000000
```

In VictoriaMetrics heißen die Metriken `<klasse>_<feld>`:

| Klasse | Metriken (Beispiele) |
|---|---|
| `reactor` | `reactor_temperature`, `reactor_temperature_sp`, `reactor_cooling_valve`, `reactor_state` (0 Stillstand, 1 Anfahren, 2 Betrieb, 3 Störung, 4 Reinigung) |
| `pump` | `pump_running`, `pump_vibration`, `pump_bearing_temperature`, `pump_operating_hours` |
| `column` | `column_purity`, `column_differential_pressure`, `column_steam_flow` |
| `heat_exchanger` | `heat_exchanger_hot_out_temperature`, `heat_exchanger_duty` |
| `tank` | `tank_level`, `tank_volume`, `tank_transfer_active` |
| `cooling_tower`, `instrument_air`, `compressor`, `steam` | Hilfssysteme |
| `energy` | `energy_power` (kW), `energy_energy` (kWh-Zähler) je Bereich |
| `plant` | `plant_production_rate`, `plant_production_total`, `plant_load_setpoint`, `plant_alarms_active` |
| `alarm` | `alarm_active` mit Tags `alarm`, `text`, `priority` (1 hoch … 3 niedrig) |

Boolesche Knoten (`running`, `active`, …) kommen wie bei Telegraf als `true`/`false` und werden in VictoriaMetrics zu 1/0. Das Text-Feld `Quality` sendet der Simulator nur mit `--string-fields`, weil VictoriaMetrics daraus nutzlose 0-Zeitreihen macht.

### Konfiguration

| Parameter | Umgebungsvariable | Standard | Bedeutung |
|---|---|---|---|
| `--url`, `--path`, Auth | wie beim Kafka-Generator | | |
| `--interval` | `CPG_INTERVAL` | `10` | Erfassungsintervall in Sekunden |
| `--reactors` | `CPG_REACTORS` | `3` | Anzahl Reaktorstränge (1–9) |
| `--plant` | `CPG_PLANT` | `werk-nord` | Tag `plant` |
| `--host` | `CPG_HOST` | `opcua-gw-01` | Tag `host` |
| `--namespace` | `CPG_NAMESPACE` | `2` | OPC-UA-Namespace in der NodeId |
| `--incident-rate` | `CPG_INCIDENT_RATE` | `1` | Faktor für die Störfallhäufigkeit |
| `--tag k=v` | `CPG_TAGS=k=v,k2=v2` | – | zusätzliche Tags |
| `--string-fields` | `CPG_STRING_FIELDS=1` | aus | Feld `Quality` mitsenden |
| `--state-file` | `CPG_STATE_FILE` | – | Zähler und Anlagenzustand überleben Neustarts |
| `--backfill` | `CPG_BACKFILL` | `0` | Minuten Historie vor dem Live-Betrieb (Rechenzeit ca. 1 min je simuliertem Tag) |

```bash
./source/chem_plant_metrics_gen.py --url http://192.168.1.50:8428 --backfill 1440
./source/chem_plant_metrics_gen.py --stdout --no-send --reactors 5
```

Mehrere Anlagen: den Simulator mehrfach mit verschiedenen `--plant`-Werten starten; das Dashboard hat eine Variable `plant`.

Der Service speichert seinen Zustand in `/var/lib/chem-plant-metrics-gen/state.json`.

---

## Metrik-Simulator Kläranlage (Telegraf OPC UA)

`source/wwtp_metrics_gen.py` simuliert eine kommunale Belebungsanlage mit Stickstoff- und Phosphorelimination und Schlammfaulung (Standard 100.000 Einwohnerwerte). Datenformat, Tags und Versand sind wie beim [Chemieanlagen-Simulator](#datenformat). Dashboard: `Dashboards/grafana-dashboard-klaeranlage-victoriametrics.json`.

Alle Metriken mit Einheiten, alle Alarme mit Grenzwerten und Beispiel-Abfragen: [docs/klaeranlage-metriken.md](docs/klaeranlage-metriken.md).

### Anlage

| Bereich | Anlagenteile | Messgrößen (Auswahl) |
|---|---|---|
| **A100 Zulauf** | Zulaufpumpwerk PW101 mit Pumpen P101A–D (Frequenzumrichter, eine Reserve), Rechen RE101, Zulaufmessung ZU101 | Zufluss, Pumpensumpf, Mischwasserentlastung, Rechen-Differenzstand, CSB, NH4-N, Pges, AFS, Temperatur, pH, Leitfähigkeit |
| **A200 Vorklärung** | VK201 | Durchfluss, Primärschlammabzug |
| **A300 Biologie** | Belebungsbecken BB301… (Standard 4) mit Rezirkulationspumpen, Gebläse GB301A/B/C, Luftverteilung LV301 | Sauerstoff mit PI-Regelung, NH4-N, NO3-N, Trockensubstanz, Redox, Luftmenge, Gebläseleistung |
| **A400 Nachklärung** | Nachklärbecken NK401… mit Rücklaufschlammpumpen, Überschussschlammpumpe P490 | Schlammspiegel, Flächenbeschickung, Schlammindex, Trübung |
| **A500 Ablauf** | Ablaufmessung AB501, Fällmitteldosierung FD501 | CSB, NH4-N, NO3-N, Nges, PO4-P, Pges, AFS; Dosiermenge, Vorrat |
| **A600 Schlamm/Energie** | Faulturm FT601, Gasspeicher GS601 mit Fackel, BHKW BH601/BH602, Stromzähler je Bereich | Faulgas, Methan, Gasspeicher, BHKW-Leistung, Eigenversorgung, Netzbezug |

Die Werte folgen vereinfachten Modellen:

- **Zulauf:** Trockenwetter-Tagesgang mit Morgen- und Abendspitze, am Wochenende später und niedriger; Fremdwasser; Frachten je Einwohnerwert
- **Regen:** verzögerter Abfluss im Kanal, Verdünnung, Spülstoß (mehr AFS und CSB), Abkühlung des Abwassers; über der Förderleistung des Pumpwerks Mischwasserentlastung
- **Biologie:** Nitrifikation nach Monod-Kinetik abhängig von Ammonium, Sauerstoff und Temperatur; vorgeschaltete Denitrifikation; Sauerstoffeintrag über die Luftmenge; Sauerstoffregler je Becken; Gebläse werden nach Gesamtbedarf zu- und abgeschaltet
- **Nachklärung:** Schlammspiegel abhängig von Flächenbeschickung, Schlammindex und Trockensubstanz; über 2,3 m Schlammabtrieb in den Ablauf
- **Phosphor:** Fällung mit mengenproportionaler Dosierung und Regelung auf 0,4 mg/l PO4-P
- **Faulung und Energie:** Faulgas aus der Schlammbeschickung, BHKW folgen dem Gasspeicher, Fackel ab 96 %

Typische Werte bei 100.000 EW: Zulauf 450–1.650 m³/h bei Trockenwetter, Ablauf NH4-N 0,1–2 mg/l, Nges 9–12 mg/l, Pges 0,4–0,6 mg/l, CSB 25–35 mg/l, Stromverbrauch 0,4–0,5 kWh/m³, Eigenversorgung 60–100 %.

### Störfälle

| Störfall | Auswirkung im Dashboard |
|---|---|
| Regen / Starkregen | Zulauf steigt bis zum 2,6-fachen, darüber Mischwasserentlastung; Konzentrationen sinken, Spülstoß am Rechen, Schlammspiegel steigt |
| Verzopfung einer Zulaufpumpe | Motorstrom steigt bei gleicher Drehzahl, Förderleistung sinkt, Reinigung nach 1–8 h |
| Rechenstörung | Differenzstand steigt, ab 35 cm Umlaufgerinne |
| Gebläse-Ausfall | übrige Gebläse fahren hoch; in der Tagesspitze Luftmangel, Sauerstoff fällt, Ammonium steigt |
| Drift einer Sauerstoffsonde | Sonde misst zu wenig, der Regler bläst mehr Luft ein (mehr Strom), bis die Sonde nach 6–30 h gereinigt wird |
| Industrieeinleitung | Leitfähigkeit springt, pH fällt, Nitrifikation ist für Stunden gehemmt, NH4-N im Ablauf steigt |
| Blähschlamm | Schlammindex steigt über Tage auf 170–230 ml/g, Schlammspiegel steigt; zusammen mit Regen Schlammabtrieb mit hohem CSB und Pges |
| Ausfall der Fällmitteldosierung | PO4-P und Pges steigen nach 1–2 h über den Überwachungswert |
| BHKW-Störung | Gasspeicher füllt sich, Fackel brennt, Netzbezug steigt |
| Motorschutz Rücklaufschlamm-/Rezirkulationspumpe | Schlammspiegel steigt bzw. weniger Denitrifikation |
| Sensorfehler | einzelne Werte frieren ein oder fehlen 10–180 min |

`--incident-rate` skaliert die Häufigkeit der Störfälle, `--rain-factor` die der Regenereignisse (Standard: etwa alle 3–4 Tage).

### Konfiguration

| Parameter | Umgebungsvariable | Standard | Bedeutung |
|---|---|---|---|
| `--url`, `--path`, Auth | wie beim Kafka-Generator | | |
| `--interval` | `WWG_INTERVAL` | `10` | Erfassungsintervall in Sekunden |
| `--pe` | `WWG_PE` | `100000` | Ausbaugröße in Einwohnerwerten (skaliert Zulauf, Becken, Gebläse, BHKW) |
| `--lanes` | `WWG_LANES` | `4` | Anzahl Belebungsbecken (1–12), Nachklärbecken = Hälfte |
| `--plant` | `WWG_PLANT` | `klaerwerk-sued` | Tag `plant` |
| `--host` | `WWG_HOST` | `opcua-gw-kw01` | Tag `host` |
| `--namespace` | `WWG_NAMESPACE` | `2` | OPC-UA-Namespace in der NodeId |
| `--incident-rate` | `WWG_INCIDENT_RATE` | `1` | Faktor für die Störfallhäufigkeit |
| `--rain-factor` | `WWG_RAIN_FACTOR` | `1` | Faktor für die Regenhäufigkeit (0 = immer trocken) |
| `--tag k=v` | `WWG_TAGS=k=v,k2=v2` | – | zusätzliche Tags |
| `--string-fields` | `WWG_STRING_FIELDS=1` | aus | Feld `Quality` mitsenden |
| `--state-file` | `WWG_STATE_FILE` | – | Zähler und Anlagenzustand überleben Neustarts |
| `--backfill` | `WWG_BACKFILL` | `0` | Minuten Historie vor dem Live-Betrieb (Rechenzeit ca. 40 s je simuliertem Tag) |

```bash
./source/wwtp_metrics_gen.py --url http://192.168.1.50:8428 --backfill 2880
./source/wwtp_metrics_gen.py --stdout --no-send --pe 250000 --lanes 8
```

Der Service speichert seinen Zustand in `/var/lib/wwtp-metrics-gen/state.json`.

---

## Python-Logging-Handler für VictoriaLogs (`vl_logging.py`)

`source/vl_logging.py` enthält `VictoriaLogsHandler`, einen `logging.Handler`, der Logs eigener Python-Anwendungen gebündelt an VictoriaLogs sendet. Er sendet in einem Hintergrund-Thread, blockiert die Anwendung also nicht, und puffert, wenn VictoriaLogs nicht erreichbar ist.

```python
import logging
from vl_logging import VictoriaLogsHandler

handler = VictoriaLogsHandler("http://localhost:9428",
                              stream_fields=("app", "host"),
                              extra_fields={"app": "meine-app"})
logging.getLogger().addHandler(handler)
logging.getLogger().setLevel(logging.INFO)

logging.info("Bestellung angelegt", extra={"order_id": 4711, "kunde": "K-17"})
```

Jeder Eintrag enthält `_time`, `_msg`, `level`, `logger`, `module`, `func`, `line`, `pid`, `thread`, `host`, die `extra_fields` und alle Felder aus `extra={...}`; bei Exceptions zusätzlich `exception` mit dem Traceback.

| Parameter | Standard | Bedeutung |
|---|---|---|
| `stream_fields` | `("app", "host")` | Felder, die den Log-Stream bilden |
| `extra_fields` | – | feste Felder für jeden Eintrag |
| `flush_interval` | `1.0` | Sekunden zwischen zwei Sendungen |
| `batch_size` | `500` | ab so vielen Einträgen sofort senden |
| `max_buffer` | `50000` | max. gepufferte Einträge, älteste werden verworfen |
| `timeout` | `5.0` | HTTP-Timeout in Sekunden |
| `headers` | – | zusätzliche HTTP-Header, z. B. für Authentifizierung |

Schnelltest: `python3 source/vl_logging.py http://localhost:9428`

---

## Dashboards

| Datei | Werkzeug | Datenquelle | Passender Generator |
|---|---|---|---|
| `grafana-dashboard-apache-victorialogs.json` | Grafana | VictoriaLogs | `apache_loggen_victorialogs.py` |
| `grafana-dashboard-kafka-victoriametrics.json` | Grafana | VictoriaMetrics | `kafka_metrics_gen.py` |
| `grafana-dashboard-postgresql-victoriametrics.json` | Grafana | VictoriaMetrics | `pg_metrics_gen.py` |
| `grafana-dashboard-chemieanlage-victoriametrics.json` | Grafana | VictoriaMetrics | `chem_plant_metrics_gen.py` |
| `grafana-dashboard-klaeranlage-victoriametrics.json` | Grafana | VictoriaMetrics | `wwtp_metrics_gen.py` |
| `netflow-dashboard.json` | Grafana | – | – |
| `telegraf-linux-dashboard v6.json` | Grafana | – | – |
| `opensearch-dashboards-apache-logs.ndjson` | OpenSearch Dashboards | OpenSearch | `apache_loggen_opensearch.py` |
| `opensearch-dashboards-grafana-alerts.ndjson` | OpenSearch Dashboards | OpenSearch | – |
| `opensearch-dashboards-journal.ndjson` | OpenSearch Dashboards | OpenSearch | – |

**Import in Grafana:** *Dashboards → New → Import*, JSON-Datei hochladen, oben im Dashboard die Datenquelle wählen.
**Import in OpenSearch Dashboards:** *Dashboards Management → Saved objects → Import*, `.ndjson`-Datei hochladen.

### Apache-Dashboard für VictoriaLogs

Voraussetzungen: Grafana mit dem Plugin **`victoriametrics-logs-datasource`** und einer eingerichteten VictoriaLogs-Datenquelle.

| Variable | Typ | Zweck |
|---|---|---|
| `datasource` | Datenquelle | Auswahl der VictoriaLogs-Instanz |
| `vhost` | Feldwerte von `vhost` | Mehrfachauswahl, inkl. "All" |
| `filter` | Ad-hoc-Filter | beliebige zusätzliche Feldfilter |

Alle Abfragen verwenden den Basisfilter `vhost:$vhost response_code:*`.

**Panels**

- **Überblick:** Requests, Ø Requests/s, 5xx-Quote, 4xx-Quote, p95-Antwortzeit, ausgehender Traffic, Anzahl Client-IPs
- **Traffic & Fehler:** Requests/s nach Statusklasse (gestapelt), Requests/s nach vhost, Fehlerquote 4xx/5xx in %, 5xx-Fehler/s nach vhost
- **Performance:** Antwortzeit p50/p95/p99, p95 nach vhost, Datendurchsatz ein-/ausgehend, langsamste Endpunkte (p95, mind. 30 Requests; numerische Pfadsegmente werden zu `{id}` zusammengefasst)
- **Verteilungen:** Statuscodes, HTTP-Methoden, Protokolle
- **Top 10:** Pfade, Client-IPs, 404-Pfade, User-Agents, Clients mit 5xx
- **Logs:** Fehler (Status ≥ 400), alle Requests

**Beispiel-Abfragen (LogsQL)**

```logsql
# Requests/s nach Statusklasse
vhost:$vhost response_code:* | math floor(response_code/100) as cls | stats by (cls) rate() rps

# Fehlerquote in %
vhost:$vhost response_code:*
  | stats count() total, count() if (response_code:>=500) e
  | math e*100/total as pct | fields pct

# Antwortzeit-Perzentile in ms
vhost:$vhost response_code:*
  | stats quantile(0.5, duration_micros) p50, quantile(0.95, duration_micros) p95, quantile(0.99, duration_micros) p99
  | math p50/1000 as p50, p95/1000 as p95, p99/1000 as p99

# Top 10 Pfade
vhost:$vhost response_code:* | stats by (path) count() hits | first 10 by (hits desc)
```

> Bei Zeitreihen mit `math … | fields …` muss `_time` in der Feldliste stehen (`| fields _time, pct_4xx, pct_5xx`), sonst gehen die Zeitbuckets verloren.

Alle Abfragen dieses Dashboards wurden direkt gegen VictoriaLogs v1.53.0 mit generierten Daten geprüft, sowohl mit "All" als auch mit einzelnen vhosts. Die Darstellung in Grafana selbst wurde nicht getestet.

### Dashboard Chemieanlage

Datenquelle vom Typ Prometheus, die auf VictoriaMetrics zeigt. Variablen: `datasource`, `plant`, `reactor`, `pump`.

- **Anlagenübersicht:** Produktion, Produktion im Zeitraum, Lastvorgabe, Reaktoren in Betrieb, aktive Alarme, Reinheit, elektrische Leistung, Außentemperatur; Tabelle der aktiven Alarme, Alarme je Bereich, Zustandsverlauf der Reaktoren
- **A200 Reaktion:** Temperatur Ist/Soll, Kühl-/Heizventil (Fouling-Trend), Druck, Zulauf, Umsatz, Kühlmantel, abgeführte Wärme, Produktkühler
- **A300 Destillation:** Mengenströme, Differenzdruck (Fluten), Reinheit, Temperaturen, Heizdampf, Sumpfstand
- **Pumpen:** Übersichtstabelle mit Schwingungsampel nach ISO 10816-3, Schwingung und Lagertemperatur laufender Pumpen, Betriebszustand
- **A400 Energie und Hilfssysteme:** Leistung je Bereich, Energieverbrauch im Zeitraum, Kühlwasser, Instrumentenluft, Dampfnetz, Kompressor- und Kühlwasserpumpen-Zustände
- **Tanklager:** Füllstände aktuell und im Verlauf

Alle Abfragen wurden gegen VictoriaMetrics v1.110.0 mit 6 Stunden generierter Daten geprüft. Die Darstellung in Grafana selbst wurde nicht getestet.

### Dashboard Kläranlage

Datenquelle vom Typ Prometheus, die auf VictoriaMetrics zeigt. Variablen: `datasource`, `plant`, `lane` (Belebungsbecken). Standardzeitraum 24 h, damit der Tagesgang sichtbar ist.

- **Übersicht:** Zulauf, Regen, Entlastung im Zeitraum, Ablaufwerte NH4-N/Nges/Pges/CSB mit Ampel gegen die Überwachungswerte, Eigenversorgung, Netzbezug, spezifischer Stromverbrauch (kWh/m³), aktive Alarme; Alarmtabelle; Zulauf, Entlastung und Regen im Verlauf
- **A500 Ablaufwerte:** NH4-N, Nges, Pges und CSB mit Überwachungswert und Vorwarnung, Stickstoff-Bilanz, AFS/Trübung, Temperatur/pH
- **A100 Zulauf und Mechanik:** Zulaufkonzentrationen, Pumpensumpf, Motorströme (Verzopfung), Pumpenbetrieb, Rechen, Leitfähigkeit/pH (Industrieeinleitung)
- **A300 Biologie:** Sauerstoff je Becken mit Sollwert, Ammonium, Nitrat, Luftmenge je Becken, Gebläse und Luftbedarf, Belebtschlamm, Temperatur, Redox/pH
- **A400 Nachklärung:** Schlammspiegel, Flächenbeschickung und Schlammindex, Rücklaufschlamm
- **Phosphatfällung:** PO4-P/Pges mit Dosiermenge, Fällmittelvorrat
- **A600 Schlammbehandlung und Energie:** Faulgas/BHKW/Fackel, Gasspeicher, Faulturm, Stromverbrauch je Bereich gegen BHKW-Erzeugung, BHKW-Betrieb, Energieverbrauch im Zeitraum

Alle Abfragen wurden gegen VictoriaMetrics v1.110.0 mit 24 Stunden generierter Daten geprüft. Die Darstellung in Grafana selbst wurde nicht getestet.

---

## Tests

Für `vl_logging.py` gibt es Unit-Tests (nur Standardbibliothek, ein lokaler HTTP-Server dient als Fake-VictoriaLogs):

```bash
python3 -m unittest discover -s tests -v
```

Die Generatoren lassen sich ohne Ziel-System prüfen:

```bash
python3 source/kafka_metrics_gen.py --stdout --no-send --duration 5 --seed 1
```
