## Package change

- Package path(s):
- Repo (`core` / `extra`) and profile:
- Version/release change:
- Source URL + SHA-256 + byte size locked:
- Spec/recipe verification checks added or changed:

## Checklist

- [ ] Sources are HTTPS, host allowlisted, and locked with SHA-256 + size.
- [ ] Recipe uses only `@package/` and `@source/` logical inputs and `allow_network` is false/omitted.
- [ ] No host paths (`/home/...`, `~/`) in recipe, spec, or commands.
- [ ] `python3 scripts/validate.py --all` passes locally.
- [ ] No signing keys, publish credentials, or B2/Cloudflare credentials are included.
- [ ] This change does not enable automatic signing, repository commits, publishing, or ISO builds in Actions.
- [ ] Release string remains **Lunareth 1.1.5 moonshot**; KDE stays out of base ISO; SELinux remains permissive/targeted.
