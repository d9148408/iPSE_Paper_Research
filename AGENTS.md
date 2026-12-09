# Project working agreements

- `skill/` is the version-controlled source tree. It is not a second active installation and must not be registered as another skill entry.
- The project is agent-neutral: any AI agent that can run Python may install the released package by following the guide of the same version. Installations on a development computer, such as one an agent made while testing, are not part of the project, and releases do not update them. Each execution environment keeps one active installation; the private configuration stays outside the skill directory (on Windows `%LOCALAPPDATA%/ipse-paper-research/.env`).
- Keep real credentials, local environments, downloaded papers and raw audit artifacts out of Git and release packages. The only tracked environment template is `skill/references/env-template.env`, whose values must remain empty.
- Preserve released archives and their hashes. Changes to the skill require a new version and its own verification evidence; do not silently replace an existing release.
- Read `docs/DEVELOPMENT.md` before changing or packaging the skill. Keep installation instructions agent-neutral.
- Distinguish test-fixture results from live provider availability, credential validity and article access rights. Record confirmed review findings separately from optional improvements and documented limitations.
