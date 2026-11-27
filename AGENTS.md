# Project 16 operating agreement

Before a nontrivial task, read this file, CONTEXT.md, PROGRESS.md, and relevant decisions and technical docs. Inspect Git status and related source. Identify the assigned task and acceptance criteria, select the relevant project skill, and make a short implementation plan. Execute the approved scope, then test, review, document and hand off.

- Prioritize a working MVP and simple designs. Separate hardware acquisition, algorithms and output. Keep offline development independent of the Pi. Import hardware-specific dependencies lazily and preserve compatibility when practical.
- Use explicit units, clock domains, coordinate conventions and type hints on important Python interfaces. Handle errors explicitly. Keep credentials and machine-specific settings out of tracked files.
- Prefer verified local dependencies. Avoid reinstalling NumPy or OpenCV, system-Python pip installs and global OS upgrades. When a venv is needed, consider system-site-packages to reuse distro OpenCV and check Python compatibility. Keep Pi dependencies separate and verify the Pi Python version.
- Add unit tests for meaningful mathematical or configuration changes and integration tests for component boundaries. Label synthetic fixtures. Run hardware tests on confirmed devices. Record commands, exit statuses and evidence. An installed dependency is inventory evidence. Investigate failed tests and record any blockers.
- Use PLANNED, IN_PROGRESS, PASS, FAIL, BLOCKED, SKIPPED or UNVERIFIED. Use BLOCKED for unavailable prerequisites and UNVERIFIED for an outcome awaiting evidence.
- Obtain authorization for destructive operations or boot configuration changes. Disk formatting, unrestricted sudo, security control changes, unrelated repo changes, force pushes, destructive resets, credential collection and publishing private data are outside normal project work.
- Use English for source, commit messages, technical docs and academic reports. Communicate with the human operator in Vietnamese.
- Update PROGRESS.md after each task and write a handoff for substantial work. Update docs/DECISIONS.md for architectural changes, docs/HARDWARE.md for verified hardware changes and ROADMAP.md for milestone dependency changes. Scope documentation edits to the task.
