# Brief template (copy into the task file; keep under 40 lines)
GOAL: one sentence, the outcome (not the method).
FILES / AREA: exact paths the child may read and edit. Nothing else.
CONTEXT: only facts it cannot find in those files (decisions made, constraints). No history.
DONE WHEN: a command whose output proves it (test, compile, row count, file exists). Give the command.
IGNORE: tempting side work (other bugs, refactors, other folders).
LIMITS: model/turns/time. Stop and report after 5 failed ideas.
REPORT: `RESULT:` line, the command you ran + its output (<=20 lines), what you did NOT verify.

- Progress: any job over ~2 min reports via `comm/jobprog.py` (Job(name,total).step(i,msg)/done()) so it shows in the web Runs tab.
