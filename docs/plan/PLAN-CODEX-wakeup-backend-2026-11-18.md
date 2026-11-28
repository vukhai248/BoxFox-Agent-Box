# Agent wake-ups and background jobs implementation plan

Spec: `docs/plan/BRIEF-CODEX-wakeup-backend-2026-11-18.md` (approved by the implementation request).

Constraints: no commits, pushes, stashes, resets, branch changes or installs. Preserve existing edits and line endings. Never edit agent_core or frontend; never read research_code, environment or credential files. All pytest invocations use `--basetemp D:/boxfox-pytest-tmp/wake`.

Architecture: CliRunner owns a JobService and WakeService. MCP and authenticated API routes share these services. Jobs have separate process groups and capped log files; pending job wakes are registered at launch and become due on exit. A small in-memory wake pump merges due wakes and submits through the runner's existing per-session lock. Acceptance rechecks readiness and cancellation generation after discovery awaits.

## Tasks

- [x] 1. Write failing jobs/wakes unit tests, implement process lifecycle, limits, logs, permission checks, timers, merging and cancellation guards.
- [x] 2. Write failing runner tests, integrate hints, wake user events and continuation guards, missed-wake detection and validated image files.
- [x] 3. Write failing MCP/API/schema tests, expose tools/routes, wire server start/stop/deletion and browser viewport.
- [x] 4. Run the brief's complete targeted suite, review changes and report exact results and limitations. No commit.

The suite was run, but final verification is blocked: the current sandbox cannot write the specified `D:/boxfox-pytest-tmp/wake` base directory. The final run reported `99 passed, 3 skipped, 169 errors in 6.18s`; the errors are pytest temporary-directory setup failures. Rerun the suite with that directory writable before treating it as verified.

## Review focus

- Stop/owner messages racing CLI discovery must invalidate pending wake delivery.
- Process spawning cancellation and harness shutdown must retain ownership until cleanup.
- Relative cwd, traversal and symlinks must resolve within the bound task workspace.
- Invalid image arrays, payloads, size/count caps and invocation retries must not create extra turns.
- Restart recovery reports old jobs as lost without resuming processes or firing wakes.

## Decisions / progress

- Use existing owner approval cards and shared shell permission decisions; explicitly block read-only/plan sessions.
- Reuse normal inline image caps; extend accepted MIME types to GIF as explicitly required by this brief.
- Recover lost jobs from existing session job events; pending wakes themselves remain memory-only.
- Work in the supplied checkout to extend the owner's uncommitted changes; the brief forbids branch changes and commits.
