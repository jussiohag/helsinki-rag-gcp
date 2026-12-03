# Delivery pipeline

Every pull request into `main` runs the workflows in `.github/workflows/`. The one that
protects answer quality is the eval gate in `python-ci.yml`. Deployment is manual.

## Stages

| Stage | Workflow, job | What it rejects |
|---|---|---|
| PR title | `pr-title.yml` | A title that is not `feat`, `fix`, `docs`, `chore` or `test` in conventional form |
| PR hygiene | `pr-hygiene.yml` | Empty or placeholder PR body, AI footers, local environment paths in the tree or history |
| Lint | `python-ci.yml`, step Lint (`make lint`) | `ruff` findings in `src`, `tests`, `eval`, `scripts` |
| Unit tests | `python-ci.yml`, step Unit tests (`make test`) | Any failing pytest case (45 pass on the commit this was written against) |
| Eval gate | `python-ci.yml`, step Quality gate (`make eval`) | `hit_at_5` below 0.8 or `citation_ok` below 1.0 on the golden set |
| Terraform | `terraform.yml` (`make tf-validate`) | Unformatted or invalid Terraform in `infra/terraform` |
| Security and build | `ci.yml` | Secrets (gitleaks), Semgrep findings, HIGH or CRITICAL CVEs in the tree and the Docker image (Trivy), a Dockerfile that does not build, GPL-family Python licences |
| Dependency review | `dependency-review.yml` | New dependencies with known high severity advisories |

State on 2026-12-03: the `ci.yml` Trivy filesystem scan fails on `main` dependencies
(certifi, pyasn1, urllib3, 7 HIGH or CRITICAL findings with fixes available), so the
`detect-and-test` check is red on every pull request until the dependency upgrade in
the open pull request #18 lands.

`ci.yml` also runs pytest, but with `|| true`, so it cannot fail the build on tests.
Test failures are caught by `python-ci.yml`.

## The eval gate

`eval/run.py` runs 30 golden questions (English and Finnish, `eval/golden.jsonl`) through the
retriever with k = 5 and, for each, the answer generator.

- `hit_at_5`: share of questions where at least one expected service-point id is among the
  5 retrieved.
- `citation_ok`: share of answers whose cited ids are all among the retrieved ids.

Thresholds are defined once, in `THRESHOLDS` at the top of `eval/run.py`, with a comment
on each. Currently 0.8 and 1.0. The process exits 1 below either, which fails the job and
so the PR check.

The gate runs against the local retriever and the template generator, so it needs no cloud
credentials. It tests the retrieval logic and the data, not Vertex AI Search or Gemini.

Baseline on this branch, from a run I made: `hit_at_5` 1.00, `citation_ok` 1.00. With
`LocalRetriever` limited to `top 1` instead of 5 the gate still passed (`hit_at_5` 0.87),
so the golden set is lenient about ranking. It does catch a damaged index.

## What a developer sees when the gate fails

Real output with the index truncated to its first 5,000 rows (`MAX_ROWS = 5_000` in
`src/hrag/retrieval/local.py`), exit code 1. The list of missed cases is cut here for space;
all 21 are printed.

```text
metric             value  threshold
hit_at_5            0.30  >= 0.8
citation_ok         1.00  >= 1.0
p50_latency_ms      23.9  -
p95_latency_ms      35.2  -

missed 21 case(s):
  - What is the phone number for The Pusula health station, local health station?
  - Missä osoitteessa Leikkipuisto Loru sijaitsee, lähellä Töölönlahdenkatu 4?
  - Give me contact info for Kivenlahden neuvola at Merivalkama 2.
  ...

GATE FAILED: hit_at_5 0.30 < 0.8
```

In the pull request, the check `lint-test-eval` shows red. A degraded index fails two steps:
Unit tests, because `tests/test_eval.py` asserts the same thresholds, and Quality gate, which
prints the table above. Quality gate is set to run even when Unit tests fail so that its
output is always shown. A live run is in the section "Proof that the gate blocks".

## Deployment

Deployment is manual, because the repository has no cloud credentials available to GitHub
Actions (`gh secret list` and `gh variable list` both returned nothing). A deploy job
would not be runnable, so none is defined, and there is no automated post-deploy smoke
test either.

`deploy.sh` builds the image on Cloud Build, pushes it to Artifact Registry and applies
`infra/terraform` with that image tag. The live service `hrag-api` carries Cloud Run source-deploy
annotations (`run.googleapis.com/build-source-location`, client `gcloud`), so it was deployed
with `gcloud run deploy --source`, not with `deploy.sh`. The live service was not
changed for this work.

A manual smoke check after a deploy: `GET /` returns 200 and `POST /ask` returns a cited
answer, as used by `loadtest/loadtest.py`. The deployed revision predates `/healthz`, which
returns 404 there.

Branch protection: the `main` ruleset requires a pull request and blocks force pushes and
deletion. It does not list required status checks, so a red eval gate is visible on the
pull request but GitHub would still allow the merge. Adding `lint-test-eval` as a required
check is a repository setting change and has not been made.

## How a content change triggers a re-index

Nothing re-indexes automatically.

- The deployed revision retrieves from the CSV baked into the container image
  (`COPY data ./data` in the `Dockerfile`, `HRAG_RETRIEVER=local`). A content change is a
  change to `data/helsinki_service_points.csv`. The pull request runs the eval gate on the
  new data. After merge, a new image must be built and deployed by hand to serve it.
- For the Vertex AI Search retriever: `scripts/ingest_to_jsonl.py data/helsinki_service_points.csv build/documents.jsonl`
  rebuilds the JSONL, and `scripts/upload.sh` uploads it and imports it into the data store.
  Neither is run by CI.

## Proof that the gate blocks

A separate pull request, titled "DO NOT MERGE - proof the eval gate blocks a retrieval
regression", is branched from the pipeline pull request and truncates the index as above.
Its failing `lint-test-eval` check is the evidence. It stays open and is not to be merged.
