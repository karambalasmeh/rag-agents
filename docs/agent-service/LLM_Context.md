# LLM Strategy (Low Cost)

Deterministic-first policy:

- routing, validation, confidence, escalation are deterministic.
- LLM is used only for:
  1. specialist answer generation
  2. bounded repair rewrite (max 2)
  3. optional fallback ministry classification
  4. report drafting for `POST /report`

Language enforcement:

- Question language is detected (`ar`/`en`) unless explicitly provided.
- Prompts include strict language instruction.
- Validator flags language mismatch.

Mode handling:

- `fast`: answer uses prompt + same-chat history, minimal retrieval.
- `thinking`: answer includes personalization, memory profile, and richer evidence context.

Legal handling:

- legal queries include explicit prompt constraints to prioritize latest law,
- answer adds an explicit offer to provide older law versions on user request.

Providers:

- `mock` (default): deterministic offline output.
- `vertex`: Gemini via Vertex AI.
