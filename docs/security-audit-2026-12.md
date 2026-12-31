# Nexvra HRMS Audit Report

## Scope

Reviewed the Django backend configuration, authentication and authorization flow, file-upload handling, and repository hygiene in the current workspace. The focus was on security posture and operational safeguards rather than business-rule correctness.

## Executive Summary

The codebase shows a strong security baseline for an HRMS application. The backend enforces debug mode restrictions for deployed environments, requires a strong secret key in production, blocks wildcard hosts, sets secure cookies and HSTS when not in debug mode, and protects private file storage behind authenticated API access. Upload validation is also reasonably strict: file extensions, size limits, and file signatures are checked before save.

The main issue identified is not an application logic vulnerability but a repository hygiene risk: browser credential artifacts (`cookies.txt` and `headers.txt`) were present at the repository root and were not excluded from Git. If those files contain auth material, they can be leaked in a shared or public repository.

## Findings

### 1) Medium: browser-session artifacts are exposed in the repo root

- Evidence: root-level files `cookies.txt` and `headers.txt` existed in the workspace and were not listed in `.gitignore`.
- Why it matters: these files often contain HTTP cookies, session data, or request headers that can be replayed to access protected systems if copied into an issue, backup, or public repo.
- Recommendation: remove the files from the working tree if they are local-only artifacts, ensure they remain ignored with `.gitignore`, and rotate any authentication material that may have been included.
- Remediation status: addressed by adding the relevant entries to [.gitignore](../.gitignore).

### 2) Low: production secret enforcement depends on correct environment configuration

- Evidence: `[backend/config/settings.py](../backend/config/settings.py)` sets a development default secret key (`insecure-dev-key-change-me`) and only fails when debugging is off or the environment is deployed; it also rejects wildcard hosts and short keys in production.
- Why it matters: this is not a current production vulnerability if the environment is configured correctly, but it is a configuration-sensitive control. Misconfigured deployments could start with weak defaults if someone forgets to set the real secret.
- Recommendation: keep using environment variables only, fail-fast in CI/CD, and avoid sharing or committing `.env` content.

## Positive Security Controls Observed

- Secure session and CSRF hardening in `[backend/config/settings.py](../backend/config/settings.py)`
  - `DEBUG` is rejected in staging/production.
  - wildcard `ALLOWED_HOSTS` is blocked.
  - secure cookies and HSTS are activated outside debug mode.
  - `X-Frame-Options` and referrer/cross-origin policies are enforced.

- Authentication flow protection in `[backend/apps/accounts/views.py](../backend/apps/accounts/views.py)`
  - login and password-reset routes enforce CSRF.
  - password reset tokens are checked and invalidated after use.
  - login requests are throttled and audited.

- Private document handling in `[backend/apps/core/files.py](../backend/apps/core/files.py)`
  - extensions are restricted.
  - file size and content signatures are validated.
  - non-public storage uses random filenames and `X-Content-Type-Options: nosniff`.

- Message and document privacy in `[backend/apps/messaging/models.py](../backend/apps/messaging/models.py)` and `[backend/apps/documents/views.py](../backend/apps/documents/views.py)`
  - media is stored under private paths and not exposed as a public static asset.
  - access is gated by the same permission and scope checks as the metadata records.

## Overall Assessment

Overall risk level: Low with one repository hygiene issue.

The application’s core security controls are well-structured and largely aligned with secure Django deployment practices. The most important operational concern is not a vulnerability in the HRMS logic itself, but the accidental inclusion of browser credential files in source control. Removing those artifacts and keeping them ignored is the appropriate immediate action.
