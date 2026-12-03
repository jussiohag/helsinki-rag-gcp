# Scaling evidence

Measured on 2026-12-03 against the deployed Cloud Run service. Raw output, the exact
commands and the Cloud Logging queries are in
[`loadtest/results-2026-12-03.md`](../loadtest/results-2026-12-03.md) and
[`loadtest/results-2026-12-03.json`](../loadtest/results-2026-12-03.json). Re-run with
`python3 loadtest/loadtest.py` (standard library only, hard cap of 600 requests in total).

## Request path

```text
 load script (Helsinki, urllib + 40 threads max)
        |  HTTPS POST /ask
        v
 +----------------------------------------------+
 | Cloud Run service hrag-api, europe-north1    |
 |  1 vCPU, 1 GiB, 80 concurrent requests per   |
 |  instance, 0 to 2 instances (scale to zero)  |
 |                                              |
 |   guard (heuristic, in process)              |
 |     -> retrieve (local index, in process,    |
 |        21,498 service points loaded from CSV)|
 |     -> generate (Gemini on Vertex AI)  ------+--> Vertex AI, managed
 |     -> log (JSONL on instance disk)          |
 +----------------------------------------------+
```

What is deployed differs from the cloud design in the README. The live revision runs with
`HRAG_RETRIEVER=local`, `HRAG_GUARD=heuristic`, `HRAG_TURNLOG=jsonl`, and only
`HRAG_GENERATOR=gemini` calls a managed service. The Vertex AI Search retriever, Model Armor
guard and BigQuery turn log exist in code and Terraform but are not what these numbers measure.

## Results

Each level sends a fixed number of requests with that many in flight at once. Questions are
the 30-question golden set, cycled. Latency is client side.

| Concurrency | Requests | OK | Errors | p50 | p95 | max | Throughput |
|---|---|---|---|---|---|---|---|
| 1 | 20 | 20 | 0 | 1846 ms | 3121 ms | 3799 ms | 0.52 req/s |
| 10 | 100 | 100 | 0 | 2161 ms | 4100 ms | 7677 ms | 4.02 req/s |
| 40 | 200 | 200 | 0 | 4855 ms | 10713 ms | 16862 ms | 6.42 req/s |

Plus a 3-request smoke run before it (also counted against the cap). 323 requests in total,
all HTTP 200.

Instances, from the Cloud Run request log (`labels.instanceId`):

| Concurrency | Instances serving | Notes |
|---|---|---|
| 1 | 1 | already running, started 15:04:07Z by an earlier request |
| 10 | 1 | same instance |
| 40 | 2 | second instance started 15:08:25Z, 14 s into the level |

Cold start: one was observed. The first request routed to the new instance took 16.5 s
(request log latency), its next three took 6.8 s, 8.5 s and 7.6 s. The instance log shows the
container running a package build and a download (`Building hrag`, `Downloading ruff`) while
starting.

Not captured:

- Cost per 1000 requests. No billing data or price list was read, and `docs/COST.md`
  contains estimates, not measurements.
- Cloud Monitoring `instance_count`. Instance counts above come from distinct instance ids in
  the request log instead.
- CPU utilisation and the per-stage split under load. The script records only total latency.

## Trade-off: requests per instance against latency

The service is set to 80 concurrent requests per instance with a maximum of 2 instances.
At 10 in flight, one instance kept p50 within 17 percent of the single-request p50
(1846 to 2161 ms). At 40 in flight p50 was 2.6 times the single-request p50 (4855 ms) and
Cloud Run added a second instance only after the level was under way. Throughput still rose
from 4.02 to 6.42 req/s, so a high concurrency setting buys throughput per instance and
costs tail latency: p95 reached 10.7 s and the slowest request 16.9 s, which includes the
cold-start request.

The server-reported total at concurrency 40 had a median of 4234 ms against 4855 ms measured
by the client, so most of the added latency is inside the service, not in the network.
The cause inside the service (CPU contention on 1 vCPU, Gemini latency, queueing) was not
measured.

Lever, not tested: lowering `containerConcurrency` makes Cloud Run add instances earlier
and flattens p95, at the price of more cold starts, each of which was 16.5 s here. Setting
`minScale` to 1 removes the cold start for the first instance at a continuous cost.

## Failure mode at the ceiling

The ceiling of the current configuration is 2 instances times 80 concurrent requests, so
160 requests in flight. That was not reached: the test stopped at 40 in flight to stay inside
the request cap, and no request failed. Behaviour above 160 in flight is therefore
unmeasured. What the configuration implies, from Cloud Run's documented behaviour and not
from this test, is that requests beyond capacity queue and then return 429 or time out
at 300 s (`timeoutSeconds: 300` on the revision). The tail latency seen at 40 in flight is the
earlier warning sign: p95 over 10 s with zero errors.
