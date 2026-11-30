# ABC Canvas

- This repository contains the distributable application, not a user's runtime data.
- Keep Windows BAT entry points portable. Resolve application files relative to their own folder.
- Do not introduce fixed drive letters, user names, credentials, conversation histories, or local service dependencies.
- Keep generated environments, settings, projects, databases and logs out of Git.
- Verify Windows startup from a fresh extraction, including a directory with spaces and non-ASCII characters.
- The application uses FastAPI and plain JavaScript. Preserve existing project data during updates.
- Run the relevant Python and JavaScript tests before publishing changes.
