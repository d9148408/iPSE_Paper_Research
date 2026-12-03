# Project working agreements

- `skill/` is the version-controlled source tree. It is not a second active installation and must not be registered as another skill entry.
- Keep one active installation per execution environment. This computer uses the existing user `.agents/skills/ipse-paper-research` installation and the dedicated user `AppData/Local/ipse-paper-research/.env`.
- Keep real credentials, local environments, downloaded papers and raw audit artifacts out of Git and release packages. The only tracked environment template is `skill/references/env-template.env`, whose values must remain empty.
- Preserve released archives and their hashes. Changes to the skill require a new version and its own verification evidence; do not silently replace an existing release.
- Read `docs/DEVELOPMENT.md` before changing or packaging the skill. Keep installation instructions agent-neutral.
- Distinguish test-fixture results from live provider availability, credential validity and article access rights. Record confirmed review findings separately from optional improvements and documented limitations.
