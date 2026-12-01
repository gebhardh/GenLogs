# Kafka – Metrik-Referenz

Vollständige Liste der Metriken von `source/kafka_metrics_gen.py`, wie sie in VictoriaMetrics ankommen. Überblick und Konfiguration stehen in der [README](../README.md#kafka-metrik-generator-telegraf-format).

Der Generator bildet nach, was Telegraf liefert:

- **`inputs.jolokia2_agent`** mit den offiziellen Vorlagen `kafka.conf` (Messgrößen `kafka_*`) und `java.conf` (Messgrößen `java_*`)
- **`inputs.burrow`** für den Consumer-Lag (Messgrößen `burrow_*`)

VictoriaMetrics speichert jedes Feld als `<messgröße>_<feld>`. Die Punkte aus den JMX-Attributen bleiben im Namen erhalten, z.B. `kafka_topics_BytesInPerSec.Count`. MetricsQL kann solche Namen direkt abfragen.

## Tags

| Messgrößen | Tags |
|---|---|
| `kafka_*`, `java_*` | `host` (Broker, Standard `kafka-1` … `kafka-3`), `jolokia_agent_url` (`http://<host>:8778/jolokia`) |
| `kafka_request` | zusätzlich `request` |
| `kafka_topic` | zusätzlich `topic` |
| `kafka_partition` | zusätzlich `topic`, `partition` |
| `java_garbage_collector`, `java_memory_pool` | zusätzlich `name` |
| `burrow_*` | `host` (Standard `burrow`), `cluster` (Standard `kafka-prod`), je nach Messgröße `group`, `topic`, `partition`, `owner` |

Dazu kommen die zusätzlichen Tags aus `--tag`.

**Werte der Tags (Standard):**

- `topic`: `orders`, `payments`, `user-events`, `clickstream`, `inventory`, `audit-log`, `__consumer_offsets` (eigene mit `--topics`)
- `group`: `order-service`, `payment-service`, `fraud-detection`, `analytics`, `notification-service`, `inventory-sync`, `recommendation-engine`, `audit-archiver`
- `request`: `Produce`, `FetchConsumer`, `FetchFollower`, `Metadata`, `OffsetCommit`, `OffsetFetch`, `JoinGroup`, `SyncGroup`, `Heartbeat`, `FindCoordinator`, `ListOffsets`, `ApiVersions`
- `name` (Garbage Collector): `G1 Young Generation`, `G1 Old Generation`, `G1 Concurrent GC`
- `name` (Speicherbereich): `G1 Eden Space`, `G1 Survivor Space`, `G1 Old Gen`, `Metaspace`, `Compressed Class Space`, `CodeHeap 'non-nmethods'`, `CodeHeap 'profiled nmethods'`, `CodeHeap 'non-profiled nmethods'`

## Feldmuster

Viele Kafka-Metriken sind Yammer-Meter oder -Histogramme und liefern eine feste Gruppe von Feldern:

| Muster | Felder | Bedeutung |
|---|---|---|
| **Meter** (`…PerSec`) | `.Count` | Zähler seit Broker-Start, für `rate()`/`increase()` |
| | `.MeanRate` | Mittelwert je Sekunde seit Start |
| | `.OneMinuteRate`, `.FiveMinuteRate`, `.FifteenMinuteRate` | gleitende Raten je Sekunde (EWMA) |
| **Histogramm/Timer** (`…Ms`) | `.Count` | Anzahl der Messungen (Zähler) |
| | `.Min`, `.Max`, `.Mean`, `.StdDev` | Statistik in ms |
| | `.50thPercentile`, `.75thPercentile`, `.95thPercentile`, `.98thPercentile`, `.99thPercentile`, `.999thPercentile` | Perzentile in ms |
| **Gauge** | `.Value` | aktueller Wert |

Bei einem Broker-Neustart fallen alle Zähler auf 0 zurück; `rate()` und `increase()` gleichen das aus.

## `kafka_controller`

| Metrik | Typ | Bedeutung |
|---|---|---|
| `kafka_controller_ActiveControllerCount.Value` | Gauge | 1 beim aktiven Controller, sonst 0; Summe über den Cluster muss 1 sein |
| `kafka_controller_OfflinePartitionsCount.Value` | Gauge | Partitionen ohne Leader (in der Simulation immer 0) |
| `kafka_controller_PreferredReplicaImbalanceCount.Value` | Gauge | Partitionen, deren Leader nicht der bevorzugte Broker ist |
| `kafka_controller_GlobalTopicCount.Value` | Gauge | Anzahl Topics (am aktiven Controller, sonst 0) |
| `kafka_controller_GlobalPartitionCount.Value` | Gauge | Anzahl Partitionen (am aktiven Controller, sonst 0) |
| `kafka_controller_ActiveBrokerCount.Value` | Gauge | aktive Broker (am aktiven Controller, sonst 0) |
| `kafka_controller_FencedBrokerCount.Value` | Gauge | abgeschottete Broker, z.B. während eines Neustarts (am aktiven Controller) |
| `kafka_controller_TopicsToDeleteCount.Value` | Gauge | Topics in Löschung (immer 0) |
| `kafka_controller_ReplicasToDeleteCount.Value` | Gauge | Replikate in Löschung (immer 0) |
| `kafka_controller_LeaderElectionRateAndTimeMs.*` | Timer | Leader-Wahlen (Anzahl und Dauer in ms) |
| `kafka_controller_UncleanLeaderElectionsPerSec.*` | Meter | unsaubere Leader-Wahlen (Datenverlust möglich) |

## `kafka_replica_manager`

| Metrik | Typ | Bedeutung |
|---|---|---|
| `kafka_replica_manager_LeaderCount.Value` | Gauge | Partitionen, für die der Broker Leader ist |
| `kafka_replica_manager_PartitionCount.Value` | Gauge | Partitionen auf dem Broker |
| `kafka_replica_manager_UnderReplicatedPartitions.Value` | Gauge | Partitionen mit weniger ISR als Replikaten (gezählt am Leader) |
| `kafka_replica_manager_UnderMinIsrPartitionCount.Value` | Gauge | Partitionen unter `min.insync.replicas` (Produce mit `acks=all` schlägt fehl) |
| `kafka_replica_manager_AtMinIsrPartitionCount.Value` | Gauge | Partitionen genau auf `min.insync.replicas` |
| `kafka_replica_manager_OfflineReplicaCount.Value` | Gauge | Replikate offline (immer 0) |
| `kafka_replica_manager_ReassigningPartitions.Value` | Gauge | Partitionen in Neuverteilung (immer 0) |
| `kafka_replica_manager_IsrExpandsPerSec.*` | Meter | ISR-Erweiterungen (Follower holt auf) |
| `kafka_replica_manager_IsrShrinksPerSec.*` | Meter | ISR-Verkleinerungen (Follower fällt zurück) |
| `kafka_replica_manager_FailedIsrUpdatesPerSec.*` | Meter | fehlgeschlagene ISR-Änderungen |

## `kafka_purgatory`

Wartende verzögerte Operationen je Typ: `Produce`, `Fetch`, `DeleteRecords`, `ElectLeader`, `Heartbeat`, `Rebalance`, `topic`.

| Metrik | Bedeutung |
|---|---|
| `kafka_purgatory_<Typ>.PurgatorySize` | Einträge im Purgatory |
| `kafka_purgatory_<Typ>.NumDelayedOperations` | verzögerte Operationen |

## `kafka_request` (Tag `request`)

Timer für jede Phase der Anfragebearbeitung, alle in ms:

| Metrik | Bedeutung |
|---|---|
| `kafka_request_TotalTimeMs.*` | Gesamtzeit |
| `kafka_request_RequestQueueTimeMs.*` | Wartezeit in der Request-Queue |
| `kafka_request_LocalTimeMs.*` | Bearbeitung auf dem Leader |
| `kafka_request_RemoteTimeMs.*` | Warten auf Follower (`acks=all`) bzw. Fetch-Wartezeit |
| `kafka_request_ResponseQueueTimeMs.*` | Wartezeit in der Response-Queue |
| `kafka_request_ResponseSendTimeMs.*` | Senden der Antwort |

## `kafka_topics` (Broker gesamt) und `kafka_topic` (Tag `topic`)

Alle Felder sind Meter (`.Count`, `.MeanRate`, `.OneMinuteRate`, `.FiveMinuteRate`, `.FifteenMinuteRate`).

| Feld | in `kafka_topics` | in `kafka_topic` | Bedeutung |
|---|---|---|---|
| `MessagesInPerSec` | ✓ | ✓ | eingehende Nachrichten |
| `BytesInPerSec` | ✓ | ✓ | eingehende Bytes von Producern |
| `BytesOutPerSec` | ✓ | ✓ | ausgehende Bytes an Consumer |
| `TotalProduceRequestsPerSec` | ✓ | ✓ | Produce-Anfragen |
| `TotalFetchRequestsPerSec` | ✓ | ✓ | Fetch-Anfragen |
| `FailedProduceRequestsPerSec` | ✓ | ✓ | fehlgeschlagene Produce-Anfragen |
| `FailedFetchRequestsPerSec` | ✓ | ✓ | fehlgeschlagene Fetch-Anfragen |
| `BytesRejectedPerSec` | ✓ | ✓ | abgewiesene Bytes (zu große Nachrichten) |
| `ProduceMessageConversionsPerSec` | ✓ | ✓ | Formatkonvertierungen beim Produce |
| `FetchMessageConversionsPerSec` | ✓ | ✓ | Formatkonvertierungen beim Fetch |
| `ReplicationBytesInPerSec` | ✓ | | Replikation eingehend |
| `ReplicationBytesOutPerSec` | ✓ | | Replikation ausgehend |
| `ReassignmentBytesInPerSec` | ✓ | | Neuverteilung eingehend |
| `ReassignmentBytesOutPerSec` | ✓ | | Neuverteilung ausgehend |
| `NoKeyCompactedTopicRecordsPerSec` | ✓ | | Nachrichten ohne Schlüssel in kompaktierten Topics |
| `InvalidMessageCrcRecordsPerSec` | ✓ | | Nachrichten mit fehlerhafter CRC |
| `InvalidMagicNumberRecordsPerSec` | ✓ | | Nachrichten mit ungültiger Magic Number |

Beispiel: `kafka_topic_BytesInPerSec.Count{topic="orders"}`.

## `kafka_partition` (Tags `topic`, `partition`)

| Metrik | Einheit | Bedeutung |
|---|---|---|
| `kafka_partition_LogEndOffset` | Offset | nächster zu schreibender Offset |
| `kafka_partition_LogStartOffset` | Offset | ältester noch vorhandener Offset |
| `kafka_partition_Size` | Byte | Größe des Logs |
| `kafka_partition_NumLogSegments` | Anzahl | Log-Segmente |
| `kafka_partition_UnderReplicatedPartitions` | 0/1 | Partition unterrepliziert |

## `kafka_zookeeper` (nur mit `--zookeeper`)

Meter für die ZooKeeper-Sitzung des Brokers: `ZooKeeperAuthFailuresPerSec`, `ZooKeeperDisconnectsPerSec`, `ZooKeeperExpiresPerSec`, `ZooKeeperReadOnlyConnectsPerSec`, `ZooKeeperSaslAuthenticationsPerSec`, `ZooKeeperSyncConnectsPerSec`.

## JVM (`java_*`)

| Metrik | Einheit | Bedeutung |
|---|---|---|
| `java_runtime_Uptime` | ms | Laufzeit der JVM, fällt bei Neustart auf 0 |
| `java_memory_HeapMemoryUsage.init` / `.used` / `.committed` / `.max` | Byte | Heap (Standard 6 GiB, `--heap-gb`) |
| `java_memory_NonHeapMemoryUsage.init` / `.used` / `.committed` / `.max` | Byte | Nicht-Heap-Speicher |
| `java_memory_ObjectPendingFinalizationCount` | Anzahl | Objekte vor der Finalisierung |
| `java_garbage_collector_CollectionCount` | Anzahl | GC-Läufe (Zähler, Tag `name`) |
| `java_garbage_collector_CollectionTime` | ms | Zeit in GC (Zähler, Tag `name`) |
| `java_last_garbage_collection_LastGcInfo.duration` | ms | Dauer der letzten GC |
| `java_last_garbage_collection_LastGcInfo.GcThreadCount` | Anzahl | GC-Threads (`--gc-threads`) |
| `java_threading_ThreadCount` | Anzahl | Threads |
| `java_threading_DaemonThreadCount` | Anzahl | Daemon-Threads |
| `java_threading_PeakThreadCount` | Anzahl | Höchststand Threads |
| `java_threading_TotalStartedThreadCount` | Anzahl | gestartete Threads (Zähler) |
| `java_class_loading_LoadedClassCount` | Anzahl | geladene Klassen |
| `java_class_loading_UnloadedClassCount` | Anzahl | entladene Klassen |
| `java_class_loading_TotalLoadedClassCount` | Anzahl | insgesamt geladene Klassen |
| `java_memory_pool_Usage.*` | Byte | aktuelle Belegung je Speicherbereich (Tag `name`) |
| `java_memory_pool_PeakUsage.*` | Byte | Höchststand |
| `java_memory_pool_CollectionUsage.*` | Byte | Belegung nach der letzten GC |

Die `java_memory_pool_*`-Felder haben jeweils `.init`, `.used`, `.committed` und `.max`.

## Burrow (`burrow_*`)

| Metrik | Tags | Bedeutung |
|---|---|---|
| `burrow_group_status_code` | `group` | Status der Consumer-Gruppe (Codes unten) |
| `burrow_group_partition_count` | `group` | Partitionen der Gruppe |
| `burrow_group_total_lag` | `group` | Lag über alle Partitionen (Nachrichten) |
| `burrow_group_lag` | `group` | Lag der Partition mit dem größten Rückstand |
| `burrow_group_offset` | `group` | Offset dieser Partition |
| `burrow_group_timestamp` | `group` | Zeitstempel des Commits (ms) |
| `burrow_partition_lag` | `group`, `topic`, `partition`, `owner` | Lag je Partition (`owner` fehlt, solange die Gruppe steht) |
| `burrow_partition_offset` | dto. | committeter Offset |
| `burrow_partition_timestamp` | dto. | Zeitstempel des Commits (ms) |
| `burrow_partition_status_code` | dto. | Status der Partition |
| `burrow_topic_offset` | `topic`, `partition` | aktueller Log-End-Offset |

**Statuscodes wie bei Telegraf:** 1 OK, 2 NOT_FOUND, 3 WARN, 4 ERR, 5 STOP, 6 STALL. Eine Partition ist WARN, wenn ihr Lag fünf Messungen in Folge wächst, und STOP, wenn die Gruppe steht. Eine Gruppe wird ERR, wenn eine Partition STOP ist. NOT_FOUND und STALL kommen in der Simulation nicht vor.

## Text-Felder (nur mit `--string-fields`)

Telegraf liefert auch Text-Felder, die VictoriaMetrics nicht speichern kann und als nutzlose 0-Zeitreihen anlegt. Der Generator sendet sie daher nur auf Wunsch: `<Meter>.EventType`, `<Meter>.RateUnit` (`SECONDS`) und bei Burrow `status` (`OK`, `WARN`, `ERR` …).

## Störfälle

Alle 10–40 Minuten beginnt einer dieser Störfälle:

| Störfall | Dauer | Auswirkung |
|---|---|---|
| Consumer-Gruppe langsam | 5–15 min | Gruppe verarbeitet nur 25–60 %, Lag steigt, Burrow WARN; danach holt sie auf |
| Consumer-Gruppe steht | 2–7 min | Gruppe verarbeitet nichts, Burrow STOP/ERR |
| Follower hängt hinterher | 2–10 min | ISR-Shrinks, `UnderReplicatedPartitions` > 0; danach ISR-Expands |
| Broker-Neustart | 1–3 min | Lücke in den Daten, Zähler und `Uptime` auf 0, Leader-Wechsel, Controller-Wahl, danach `PreferredReplicaImbalanceCount` für 5 min |
| Lastspitze | 3–10 min | ein Topic mit 2- bis 4-facher Last |

## Beispiel-Abfragen (MetricsQL)

```promql
# Nachrichten/s je Topic
sum by (topic) (rate(kafka_topic_MessagesInPerSec.Count[5m]))

# Eingehende Bytes/s je Broker
sum by (host) (rate(kafka_topics_BytesInPerSec.Count[5m]))

# Genau ein aktiver Controller? (Ergebnis muss 1 sein)
sum(kafka_controller_ActiveControllerCount.Value)

# Unterreplizierte Partitionen im Cluster
sum(kafka_replica_manager_UnderReplicatedPartitions.Value)

# p99 der Produce-Latenz je Broker
max by (host) (kafka_request_TotalTimeMs.99thPercentile{request="Produce"})

# Consumer-Gruppen, die nicht OK sind
burrow_group_status_code != 1

# Lag je Consumer-Gruppe
sum by (group) (burrow_group_total_lag)

# Heap-Auslastung in %
java_memory_HeapMemoryUsage.used / java_memory_HeapMemoryUsage.max * 100

# Anteil der Zeit in GC (in %)
sum by (host) (rate(java_garbage_collector_CollectionTime[5m])) / 10
```
