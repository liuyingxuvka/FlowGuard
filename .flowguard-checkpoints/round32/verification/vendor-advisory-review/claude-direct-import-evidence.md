# Claude Code direct imports and the shared AGENTS.md file

The public memory documentation was read using its Markdown endpoint. The downloaded snapshot had SHA-256 78d56c7f4c661cd15883a7e845613c4eba30663e0dda45e5ba2936c746d74bca. Only the documented direct import grammar is relevant to this change.

- Both relative and absolute paths are valid. Relative paths use the importing file's directory. Spaces require backslashes. A path wrapped in quotes stays literal. Markdown code spans and fenced code blocks also keep the import text literal. [Import grammar](https://code.claude.com/docs/en/memory#import-additional-files)
- The documented default considers the root CLAUDE.md, .claude/CLAUDE.md, and CLAUDE.local.md when choosing whether to auto-load AGENTS.md. Project settings can override it. [AGENTS.md default](https://code.claude.com/docs/en/memory#when-claude-code-reads-agents-md)
- Independent V1 fixtures confirmed a canonical import suppressed the display, and an in-root absolute or normalized relative import still caused a misleading notice at all three surfaces. A direct outsider reference and inactive code examples did cause the notice.

The correction covers direct paths to the shared root file. Recursive expansion, settings inspection, and behavior for an HTML comment are outside this evidence.
