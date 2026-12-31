# Security policy

## Reporting a vulnerability

Please report security issues privately. Use GitHub private vulnerability reporting on this repository (Security tab → Report a vulnerability). Do not open a public issue for an exploitable problem.

Include the affected commit or version, a short description, and the impact. Acknowledgement and remediation are best effort; no response SLA is promised.

## Supported versions

| Version | Supported |
|---|---|
| Default branch (`main`) | Yes |
| Older snapshots | Best effort |

## Before publishing

Run `python3 scripts/check_public.py` from the repository root before committing. It checks Git’s staged snapshot, including files added with force. After `pnpm build`, run `python3 scripts/check_public.py --export out` to check the static site. Both commands run offline and report a rule, file number and path fingerprint without quoting matched data. For a tracked file, use `git ls-files | cat -n` locally to locate the reported number. Keep diagnostics private.

The checks flag common credential formats, operator settings, personal contact and chat markers, local paths and collector artifacts. They cannot establish that arbitrary text or binary content is safe to share. Review every staged diff, screenshot, generated report and commit identity. Configure a GitHub no-reply address for public commits. Keep account settings and raw collection output outside the checkout or under the ignored collector output directory.

If sensitive data was pushed, revoke or rotate affected credentials immediately, notify maintainers privately and assess existing commits, build logs, downloads and deployments. A later deletion does not remove copies from Git history.
