# ADR-019: Spoken-digit redaction and dashboard static checks

Status: Accepted (2026-12-18, ScamShield 2.0 Phase 1)

## Context
`redact()` missed "double five", "triple zero", tens words ("twenty one"), slash/dot-separated runs and zero-width separators. The dashboard had no lint or type check, and CI had no code or secret scan.

## Decision
- `redact()` finds runs of digit tokens (digits, ones/teens/tens words, `double|triple <digit>`) joined by whitespace, comma, dot, slash or dash, counts the digits the run stands for (a unit after a tens word adds none) and masks runs of 4+. Zero-width characters are stripped first. Comma-thousands amounts (`4,500,000`) are exempt.
- Dashboard: ESLint (`eslint-config-next`) and `tsc --noEmit` with `checkJs` (non-strict, null checks on).
- CI: lint, typecheck, `bandit -ll`, `npm audit`, gitleaks.

## STRIDE note
- Information disclosure: this closes the spoken-number bypasses; "hundred"/"thousand" words are still not masked (residual risk, low entropy for codes).
- Tampering/DoS: the regex has no nested quantifiers over overlapping classes beyond `(?:SEP TOKEN)*`; a test run on 2000-char prompts (the relay cap) is bounded.
- Over-masking ("three thirty" reads as 5 digits) is accepted; redaction errs toward privacy.

## Sources
No Twilio API is involved. Tool docs: https://eslint.org/docs/latest/use/configure/configuration-files, https://nextjs.org/docs/app/api-reference/config/eslint, https://github.com/gitleaks/gitleaks-action
