# WP-AI-003 free provider assessment — 2026-12-24

**Disposition: candidate only; not activated and not accepted by bounded RCA evaluation.**
The requested zero monetary budget is mandatory. No provider request was sent:
this workspace has no configured authorized provider credential, and no host
credential store was inspected. Only sanitized synthetic payloads are in scope
for any later remote evaluation.

## Candidate comparison

| Candidate | Free eligibility and published quota | Contract fit | Data and reproducibility | Disposition |
|---|---|---|---|---|
| Groq `openai/gpt-oss-120b` | Groq publishes a Free Plan row of 10 RPM, 100 RPD, 8K TPM and 200K TPD. Exact organization limits must be checked in its account Limits page. The model page separately lists paid token prices, so the project must verify the actual account remains on the free plan and has no billing/paid-overage path before use. | Exact OpenAI-compatible chat transport family; official model page lists tools and JSON Schema mode. Strict schema mode is supported. Groq documents structured output and tool use as separate call modes; use tool calls in evidence phases and strict final schema output in the final phase, never assume simultaneous support. | Default inference inputs/outputs are not retained, but reliability/abuse monitoring may retain them up to 30 days; organization ZDR is available but unverified here. Data location is US GCP. API model ID is an alias. Existing transport records `system_fingerprint`; configuration must pin an expected nonempty fingerprint and reject missing/different response identity. | Strongest candidate for a bounded synthetic RCA evaluation, conditional on account-level free/no-billing proof, egress approval, fingerprint pinning, and measured acceptance. **Not selected for activation.** |
| Gemini `gemini-3.1-flash-lite` | Official pricing lists free input/output tokens, while free-tier quotas are subject to account/model availability and must be read from the authorized project. | Google documents OpenAI-compatible chat API. Structured output and tool calling must be tested through that compatibility endpoint, including the required sequence of tool phases and strict v2 result schema. | Unpaid-service terms allow submitted content and responses to be used to improve Google products and allow human review; sensitive, confidential, or personal data must not be submitted. The alias is mutable and no stable response fingerprint contract has been established in this project. | Rejected for this evaluation as the first candidate: free-tier data-use terms create more review burden, and reproducible revision binding is unresolved. It remains a free candidate for sanitized-only evaluation if governance and transport checks pass. |
| Local inference | No local inference server/runtime was found in the authorized read-only host inspection. Host snapshot: 8 CPU cores, about 30 GiB RAM, RTX 2060 SUPER with 8 GiB VRAM; swap was fully consumed at inspection. | No existing local provider endpoint or installed inference runtime is available to bind. | Would keep payloads on-host, but deployment/model digest, resource feasibility, reliability, and quality have not been established. | Not currently viable without a separately authorized deployment and model artifact decision. |

## Required behavior bundle and budget

Proposed first evaluation identity: `REMOTE / groq / openai/gpt-oss-120b`, exact
OpenAI-compatible endpoint from platform configuration, and a required
server-reported `system_fingerprint` pinned after the first controlled evaluation.
Do not treat the model alias alone as a frozen identity. The existing transport
supports an expected `ProviderIdentity.model_revision` check; keep it mandatory
for this candidate. Record the exact observed fingerprint in the content-addressed
bundle only after a real run.

Use the current strict `ai.root-cause-assessment.v2` output schema, the existing
fixed RCA phase policy, versioned tool catalog, exact approved retrieval profile,
prompt digest, and explicit sanitized-synthetic-only egress policy. Keep each
provider phase bounded to the existing budget guards. Monetary cost budget is
`USD 0.00`; no paid fallback, auto-upgrade, or paid overage is allowed. Treat
HTTP 429/quota exhaustion as a terminal provider-unavailable result for that run,
with no provider substitution or billing-tier change. The current transport maps
429 to `PROVIDER_RATE_LIMITED`.

## Unresolved activation evidence

- No live account evidence establishes Groq Free Plan enrollment, model quota,
  no billing/paid-overage, organization ZDR state, or endpoint identity.
- No bounded RCA synthetic corpus run exists, so quality, structured-output,
  tool-call, latency, and quota behavior have not been evaluated.
- No immutable provider fingerprint has been observed or pinned.
- Yavuz owns deployment endpoint and protected credential-reference provisioning;
  no secret value is needed in this record.

Therefore this assessment recommends a candidate, not a provider selection for
production activation. `AIBehaviorBundle` activation remains gated on the
account evidence, real bounded evaluation, accepted policy, and platform binding.

## Official sources checked

- [Groq free-plan rate limits](https://console.groq.com/docs/rate-limits)
- [Groq GPT-OSS 120B model, tools and JSON Schema support](https://console.groq.com/docs/model/openai%2Fgpt-oss-120b)
- [Groq structured outputs and strict-mode constraints](https://console.groq.com/docs/structured-outputs)
- [Groq tool-use model support](https://console.groq.com/docs/tool-use/overview)
- [Groq data retention, ZDR and data location](https://console.groq.com/docs/your-data)
- [Google Gemini pricing, including Gemini 3.1 Flash-Lite free-tier terms](https://aistudio.google.com/docs/pricing)
- [Google Gemini unpaid-services data-use terms](https://aistudio.google.com/docs/terms)
- [Google OpenAI-compatible Gemini API](https://aistudio.google.com/docs/openai)
