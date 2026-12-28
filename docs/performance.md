# Performance

How Verve behaves under load on one laptop, measured with k6 against the compose stack. The
figures are a local baseline, not a capacity promise: one API process, one database, one machine,
shared with other work while it ran.

## The setup

- **Machine:** Apple M1 Pro (8 cores), 16 GB of memory, macOS 27.3.
- **Docker:** Docker Desktop 29.7, with 8 CPUs and 13.6 GiB of memory for its virtual machine.
- **Images:** the API and web images built from this tree, `pgvector/pgvector:0.8.7-pg18`,
  `redis:8-alpine`, and k6 from `grafana/k6:2.4.0`, pinned by digest in `infra/compose.load.yml`.
- **Data:** the demo company of 150 people, on the frozen clock every test uses.
- **Models:** the fake provider (`LLM_MODE=fake`), so model latency never enters a figure and no
  free quota is spent.
- **Telemetry:** off. `infra/compose.load.yml` blanks the Langfuse settings and switches metrics
  and trace files off, and `make load` refuses to run unless the API reports both off.
- **The API:** one process (`WEB_CONCURRENCY=1`), a database pool of 5 connections plus 5
  overflow, and a separate pool of 3 plus 2 for model-backed requests. The AI bulkhead admits 8
  such requests at once and refuses the next with 503 after waiting 2 seconds.

## Running it

```sh
LLM_MODE=fake docker compose --env-file .env -f infra/compose.yml -f infra/compose.load.yml \
  up --detach --build --wait
make load SCENARIO=browse                 # 50 virtual users for 5 minutes
make load SCENARIO=ramp                   # steps up until a threshold fails
```

`make load` mints sign-in tokens for the demo people (they last 15 minutes) and ten `hr.read`
personal access tokens for the MCP scenario, runs the scenario in k6's own container on the
compose network, then revokes the tokens and deletes their file, whatever k6's result. Each
request is tagged with its route template, so every route's p95 can be read. Raw results stay in
`load/results/`, which git ignores.

## Browse

The everyday mix of reads, weighted as people use them: the Command Center summary (25%), the
people list (20%), a person's profile (15%), and leave balances, leave requests, attendance and
approvals (10% each), with 1 to 3 seconds between a person's requests. Target: p95 under 300 ms
at 50 virtual users, with under 1% of requests failing.

| | p50 | p95 | p99 | requests a second | errors |
|---|---|---|---|
| browse, 50 VUs, 5 min | 8 ms | 20 ms | 41 ms | 24.7 | 0.00% of 7,477 |

By route (p95): a person's profile 27 ms, approvals 24 ms, the Command Center summary 22 ms,
leave requests 19 ms, leave balances 18 ms, attendance 17 ms, the people list 16 ms.

## Where it saturates

The ramp runs the browse mix from 10 virtual users, adding 10 every 30 seconds up to `VUS`
(200 unless set), and stops at the first step whose p95 reaches 300 ms or whose failures reach 1%.
The first step warms the stack up (caches, the worker's start-up jobs) and is reported but not
judged. This run set `VUS=400`, with a minute's pause between the stack starting and k6.

| VUs | requests a second | p95 | errors |
|---|---|---|---|
| 10 (warm-up) | 5.2 | 118 ms | 0.00% |
| 50 | 25.6 | 18 ms | 0.00% |
| 100 | 49.2 | 14 ms | 0.00% |
| 150 | 74.8 | 14 ms | 0.00% |
| 200 | 99.0 | 17 ms | 0.00% |
| 250 | 124.4 | 18 ms | 0.00% |
| 280 | 136.5 | 93 ms | 0.00% |
| 300 | 149.9 | 27 ms | 0.00% |
| 310 | 153.5 | 39 ms | 5.52% |

Throughput grows in step with the users up to 300: 150 requests a second at a p95 of 27 ms, and
no step above 30 ms but one (280 users, 93 ms). The step at 310 users failed 5.5% of its requests,
every one a 401: the run had reached 15 minutes, the life of the sign-in tokens `make load` mints
before k6 starts. So the ramp found no saturation point up to 300 users and 150 requests a second.
A ramp to the default 200 users takes 10 minutes and stays within the tokens' life.

At 300 users the API container used about half of one CPU core and the database under a fifth of
one; Redis, the worker and the web server were mostly idle. With one API process, that one
core is the first limit in sight.

An earlier run stopped at 120 users after a 15-second rise in the p95 (from 12 ms to 790 ms, with
no failed request) that two later runs did not repeat; the laptop is shared, and a single step
can be disturbed by other work on it.

## Other scenarios

| scenario | what it does | p95 | errors | note |
|---|---|---|---|
| clock-in burst | every person clocks in once, spread over 60 seconds, up to 50 at a time | 21 ms | 0.00% | a second clock-in the same day answers 409 and is not a failure |
| leave | 20 people apply for a day of leave and their managers decide it, for 3 minutes | 43 ms | 0.00% | apply to decided, with a 0.5 to 1.5 s pause between: p95 1.5 s |
| Vera beside browse | 5 people talk to Vera on the fake model while 50 browse, for 5 minutes | browse 22 ms | 0.00% | a turn, streamed to its end: p95 484 ms |
| MCP reads | 10 AI-editor clients list the tools and read a team calendar, for 3 minutes | 247 ms | 0.00% | each client keeps under its limit of 60 calls a minute |

## Resilience

Six failure tests run in CI on every change, each with its own assertions. The Redis and worker
tests were also run locally on the compose stack under k6 load: Redis or the worker killed 60
seconds into a 3-minute run and started again from 90 seconds.

| the failure | what must hold | CI | under k6 locally |
|---|---|---|---|
| every model call answers 429 | assistant turns end degraded within 15 s on keyword rules; policy answers are flagged degraded; reads have no 5xx and a p95 within twice their usual | passes | not run |
| Redis cut for 10 s under 20 clients | no request fails; rate limits and model quotas fall back to memory; readiness reads `degraded`, then `ready` within 10 s of Redis's return | passes | Redis down 30 s under 50 browsing users: 4,520 requests, none failed, p95 18 ms outside the kill |
| the worker killed with SIGKILL while it holds a job | the stalled job is retried; all 30 jobs end done, none doubled (one notification per event and person, one e-mail per event) | passes | worker down about 45 s under 20 people applying for and deciding leave: 6,276 requests, none failed, p95 34 ms; the events queue empty 83 s after the restart, no job failed |
| the API killed right after an approved change commits, in the chat and over MCP | a second API process resumes the chat run with its stored result, and answers the repeated MCP confirmation from its stored row: one leave request either way | passes | not run |
| every database transaction waits 200 ms | reads succeed, each at least 200 ms later and within the pool's 10 s timeout; an assistant turn completes | passes | not run |
| the AI bulkhead and the AI pool full | the ninth model request waits 2 s, then gets 503 `ai-busy` with `Retry-After`; 50 reads keep their usual p95 plus 50 ms | passes | not run |

Under load, a Redis outage costs nothing a person sees: rate limits and model quotas count in the
API's memory until Redis is back. A killed worker costs only time: the jobs it held are picked up
again, and the backlog it left drains within a minute and a half of its return.

## Tools and licences

k6 and Grafana are AGPL-licensed. They run only locally, from their publishers' images, and are
never distributed or deployed with Verve; Verve's own licence is unchanged.
