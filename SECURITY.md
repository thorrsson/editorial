# Security policy

## Supported versions

Only the latest commit on `main` is supported. This is a self-hosted tool: if
you run an older image or checkout, pull the latest `main` before reporting.

## Reporting a vulnerability

**Do not open a public issue for a security problem.**

Use GitHub's private vulnerability reporting:
<https://github.com/thorrsson/editorial/security/advisories/new>

Please include:

- what is affected (API route, UI flow, container image, workflow);
- steps to reproduce, or a proof of concept;
- the impact you believe it has;
- the commit or image tag you tested.

Acknowledgement is best effort, usually within a few business days. Please give
us a reasonable window to fix the issue before any public disclosure. Good-faith
research that follows this policy will not be pursued or reported.

## In scope

- Authentication, roles, and token handling (`src/editorial/auth.py`,
  `src/editorial/api/app.py`)
- Authorization gaps between `viewer`, `editor`, and `admin`
- Path traversal or arbitrary file access through uploads, exports, or reports
- Cross-origin or CSRF issues in the local review UI and API
- Injection into generated DOCX files or report packets
- Leaks of API keys, database URLs, or manuscript text in logs, responses, or
  exported artefacts
- Supply-chain issues in the Docker image, dependencies, or GitHub workflows

## Out of scope

- Findings that require a token or account already compromised
- Vulnerabilities in the LLM provider, PostgreSQL server, or LanguageTool, when
  used as documented
- Denial of service by resource exhaustion on a single-user local instance
- Automated scanner reports without a reproducible issue or concrete impact
- The documented limits: AI-writing signals are not authorship detection; fact
  claims are not verified; there is no SSO or per-imprint isolation yet

## Handling secrets and manuscripts

Never paste real API keys, database URLs, or unpublished manuscript text into a
public issue, pull request, or discussion. Use the private advisory form above
and redact identifiers.

If you deploy the container stack, change `POSTGRES_PASSWORD`, keep `.env` out
of version control, and prefer environment variables or a secret manager over
`settings.json` for production credentials. See the
[Azure notes](docs/azure.md).
