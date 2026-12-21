# Privacy Policy — Zero Secrets & Two-Tier Personal Data

> Red-Zone governance page (deploys with the workspace). The principles are binding; the engine enforces curated FORMS — the human filter remains the semantic gate (see the Honest boundary below).

## The two principles

1. **Zero secrets and keys.** No credentials, tokens, private keys, or `.env`-style secret material is ever stored in this attic. Detected as categories `PRIVATE_KEY` / `CREDENTIAL` — BLOCK / REFUSE-WRITE in every profile, in both directions (writes refused, exports blocked).
2. **Personal data only within corporate ethics.** Personal information is admitted in one tier and absolutely refused in the other (the two-tier ruling is the operator's binding annotation; examples below stay abstract by design — no real personal data ever appears in repository documents or fixtures):

| Tier | Examples (abstract) | Status |
|---|---|---|
| **BUSINESS** | a named executive's role and department affiliation; office address (street + building, no apartment); corporate reception landline; the professional «внутрянка» base | Legitimate attic knowledge — useful, and push-eligible to the hive attic |
| **PRIVATE** | home address with apartment number; private mobile phone; similar private-life data | **Absolutely inadmissible** in the repository |

The PRIVATE tier is detected as category **`PRIVATE_PII`** with BLOCK / REFUSE-WRITE posture in **both** profiles (same posture as secrets). Note what annotation 1 explicitly does NOT do: REVIEW-tier categories (`DOMAIN_ACCOUNT`, `EMAIL`, `SESSION_ID`) keep their attic posture — no escalation; business context passes.

## Category & posture table (engine truth lives in `scripts/_privacy.py`)

| Category | `corp-attic` | `portable-export` |
|---|---|---|
| `PRIVATE_KEY`, `CREDENTIAL` (secrets) | BLOCK (REFUSE-WRITE) | BLOCK (REFUSE-WRITE) |
| `PRIVATE_PII` (private tier) | BLOCK (REFUSE-WRITE) | BLOCK (REFUSE-WRITE) |
| `DOMAIN_ACCOUNT`, `EMAIL`, `SESSION_ID` | REVIEW (REVIEW-HUMAN) | REVIEW / REDACT per engine policy |
| Internal infra (IP / DNS / HOSTNAME / UNC / local paths) | ALLOW (legitimate attic content) | BLOCK / REDACT per engine policy |

## Curated PRIVATE_PII forms (conservative; corporate-Russian context first)

- **Full residential address:** street marker (`ул.` / `улица` / `пр-т` / `проспект` / `переулок` / `наб.` + declensions) + street name + house number + apartment (`кв.` / `квартира`).
- **Residential-verb context:** `живёт` / `проживает` / `прописан` / `место жительства` / `адрес прописки` followed by an apartment number.
- **Private mobile form:** `+7`/`8` trunk prefix + `9XX` area code (any separator style).

Deliberately NOT flagged (business tier passes by design): office addresses without an apartment, corporate landlines (e.g. 495-style city numbers), bare digit groups without a trunk prefix (order/article numbers), quarterly-report prose («1-й квартал 2026»).

## Honest boundary

Regex patterns detect curated FORMS, not biography. They are not exhaustive — declined or exotic street forms, non-Russian address systems, and bare mobile digits without a trunk prefix are out of curated scope — and in principle a pattern can fire on business prose that happens to carry a private form. The business-vs-private distinction is an ethics ruling enforced at the margins by form detection; the human filter (REVIEW-HUMAN posture, `SANITIZED_PENDING_REVIEW` discipline before any external transmission) remains mandatory. A pattern miss is a detection gap, never a license to store private-tier data.