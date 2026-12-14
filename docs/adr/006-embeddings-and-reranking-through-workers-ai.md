# ADR 006: Embeddings and reranking come from Workers AI's free API, through the gateway

- Status: accepted
- Date: 2026-12-13

## Context
From v0.6 Verve answers questions about its policy documents. Retrieval needs two models besides
the language model:
- an embedding model, which turns passages and questions into vectors for pgvector (ADR 002);
- a cross-encoder, which scores how well a passage answers a question. Its score also decides
  whether Verve abstains, and whether each sentence of an answer is supported by the passages it
  cites.

The usual way runs both models inside the API process. Verve's demo is a single process that must
stay within 512 MiB, beside the child process that parses uploaded documents (ADR 016). Model
weights, an inference runtime and an ingestion batch would take much of that space, and a batch
that pushes past the limit gets the whole process killed. Verve also costs nothing to run: free
tiers only, and no paid API.

Groq, which serves the chat models, has no embedding or reranking model. Cloudflare Workers AI
serves BAAI's `bge-small-en-v1.5` (384 dimensions, at most 512 input tokens) and
`bge-reranker-base` (a cross-encoder with a 512-token window). Its free plan gives each account
10,000 neurons a day, reset at 00:00 UTC. Cloudflare's pages, read on 2026-12-10, said that plain
inference keeps no inputs or outputs and that customer content is not used for training.

## Decision
- **No model runs in Verve's processes.** Chat comes from Groq, embeddings and rerank scores come
  from Workers AI, and every call goes through one gateway (`verve.ai.llm`), the only code that
  talks to a model. The images hold no model weights and no inference runtime.
- **One gateway for all three operations.** `embed` and `rerank` share chat's model registry
  (`ai/llm/models.yaml`, tiers `embed` and `rerank`), quota scheduler, retries, usage ledger
  (`ai.llm_calls`, with the texts or pairs and the neurons of each call) and record and replay
  (ADR 009). The breaker is per provider endpoint, so a failing reranker does not stop embeddings
  on the same account. Callers never see a provider; they degrade on the gateway's typed errors.
- **Embeddings** (`@cf/baai/bge-small-en-v1.5`):
  - `cls` pooling, bge's own, is requested explicitly because Cloudflare's default is `mean`.
    Vectors are stored under `@cf/baai/bge-small-en-v1.5:cls`, because vectors of two poolings
    cannot be compared, and every passage records the model of its vector.
  - A question gets bge's instruction prefix, `Represent this sentence for searching relevant
    passages: `. A passage is sent as it is.
  - A call carries at most 32 texts, and each distinct text is sent once. Vectors are kept as
    float32 in `vector(384)`.
  - A text over 512 tokens, as sent, is refused as a programming error, rather than cut silently by
    the model. A passage is at most 440 tokens with its contextual header, which leaves room for
    the question when the reranker reads the pair. A question is at most 500 characters.
- **Rerank scores** (`@cf/baai/bge-reranker-base`):
  - A call scores at most 20 passages and sends no `top_k`, so every passage gets a score. More
    passages are split over several calls.
  - A raw score goes through the model's `score_transform` in the registry. `sigmoid` turns the
    model's logits into scores from 0 to 1. Cloudflare's schema does not say whether its scores
    are mapped already; if the first live recording shows they are, the transform becomes `none`.
  - The same score is the support score of each answer sentence against the passages it cites.
- **Tokens are counted without the tokenizer.** `verve.ai.text.tokens.count_tokens` gives the
  count of bge's own WordPiece tokenizer: lower case, accents stripped, punctuation split, the
  longest vocabulary match first, and one unknown token for a word over 100 characters.
  - The vocabulary ships as `ai/text/bge_vocab.hashes`: one 64-bit BLAKE2b digest per entry,
    30,522 lines. A lookup is a digest in a set, and the repository keeps no copy of the word list
    itself.
  - Forty golden counts, taken once from the reference tokenizer, pin the counter.
  - The counts size passages, enforce the 512-token limit and price every call in neurons before
    it is made.
- **Neurons are budgeted like tokens.**
  - A call reserves its exact bge token count times the model's neuron rate against the account's
    daily allowance, and settles the reservation afterwards.
  - Background calls (ingestion) and eval calls together stop at 60% of the allowance, so 40%
    stays for people's questions. Past that, the scheduler raises `QuotaExhausted` and the caller
    degrades.
  - The neuron rates, like Groq's rate limits, live in the registry, whose entries say where and
    when they were read from the providers' pages.
- **An embedding cache** (`ai.embedding_cache`) keeps each vector under the model's stored id and
  the SHA-256 of the exact text sent, so seeding, ingesting again and reindexing never pay for the
  same text twice.
  - Only vectors that a live provider made are cached. Fake and replayed vectors would otherwise be
    read back under a live model's id.
  - The cache holds vectors of restricted passages, so row-level security lets only the `system`
    context read or write it, in a transaction of its own.
  - A cache that cannot be read misses, and one that cannot be written is skipped. Neither fails the
    embedding.
- **Degrade, don't fail.**
  - Embeddings unavailable (out of quota, breaker open, provider down, no account configured):
    retrieval runs on full-text search and still reranks.
  - An upload is then indexed for keyword search with its vectors pending. The periodic job
    `verve.knowledge_embed` fills them, every 10 minutes, once the provider answers again.
  - Reranker unavailable, or turned off with `RERANKER_ENABLED=false`: the fused ranking stands,
    with its own abstention threshold, and answer sentences are checked by lexical overlap. The
    same switch is the ablation that measures what the reranker adds.
  - Both unavailable: keyword-only retrieval, with its own threshold.
  - Each case is flagged in the answer's stream, in the stored answer and on the page.
- **A new embedding model means a reindex.** `verve knowledge reindex` clears every vector made by
  a model other than the gateway's, and the periodic job makes them again. Retrieval compares only
  vectors of the current model, so passages still waiting for theirs are found by keywords
  meanwhile.
- **The fake provider runs everything without an account.**
  - `fake/hash-384-v1` hashes a text's content words and pairs of neighbouring words into 384
    dimensions, so cosine similarity follows the words two texts share.
  - `fake/lexical-v1` scores a passage by the share of the question's content words it holds.
  - Both give the same numbers on every platform and every run. Tests always use them, and
    `make env` writes `LLM_MODE=fake` into a new `.env`, so a fresh clone shows the whole feature
    with no key.

## Consequences
- The API image carries no weights and downloads no model, so its memory is the application's.
  `verve probe memory` runs the API, one ingestion and five answers in one process, as the
  single-process demo will. CI's `memory-512m` job runs it in the API image under 512 MiB without
  swap, and fails when the process and its largest child together pass 450 MiB.
- Every embedding and rerank is a network call, with the latency and the failures that brings.
  The scheduler, retries, the breaker and the degraded modes handle them, and the AI usage card
  shows the day's neurons against the allowance.
- Retrieval quality rests on a free plan. When the allowance is spent, answers fall back to
  keyword search until 00:00 UTC, and the reserve keeps ingestion and evals from spending the share
  meant for questions.
- Passages and questions are sent to Cloudflare, as chat prompts are sent to Groq. The account id
  appears only in the request URL and the token only in the `Authorization` header; neither reaches
  a log or an error message.
- The counter must keep up with the model's tokenizer. The tokenizer reads Unicode 8.0's tables and
  the counter reads Python's, so a few characters added to Unicode since then may count differently;
  none of them occur in everyday policy text. Another embedding model needs its own vocabulary file
  and golden counts. The vocabulary is BAAI's, under the MIT licence, credited in the README and the
  `ai/text` package.
- Changing the embedding model, its pooling or the reranker's transform is a deliberate step: a
  reindex, new recordings (ADR 009) and abstention thresholds calibrated again, since they are kept
  per model.

## Alternatives considered
- **Local models (fastembed, ONNX Runtime, sentence-transformers)**: no network call and no daily
  allowance, but weights and a runtime inside a 512 MiB process, a larger image, and a model to
  download or bake in.
- **Gemini's embedding API**: free, but its unpaid terms let prompts be used for training and limit
  use in some regions, so it stays out of the running application.
- **Groq for everything**: it serves no embedding or reranking model.
- **The `tokenizers` library for counting**: exact by construction, but it requires
  `huggingface-hub`, which brings a model-download client and several more packages into the API
  image, only to count tokens.
- **No reranker, fused ranking only**: one call fewer per question, but abstention and the check of
  each sentence would rest on rank positions and word overlap. It remains the degraded mode.
- **Cloudflare's default `mean` pooling**: bge's own pooling is CLS, and changing it later would
  mean embedding every passage again.
