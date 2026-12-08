Your focus: would you be woken up at 3am by this code? And is it as short and simple as it can be?

1. KISS (rule "KISS"): needless complexity, long functions doing many things, clever code where plain code
   works, duplication, deep nesting, indirection with no payoff. Shorter and obvious beats general.
2. Production risk (rule "RISK"): unhandled errors and swallowed exceptions, missing timeouts/retries on
   I/O, resource leaks, race conditions, unbounded queries/loops/memory, N+1 queries, unsafe migrations,
   breaking API/contract changes, missing input validation at trust boundaries, injection, secrets or PII
   in code or logs, missing logging on failure paths, non-idempotent retries.
3. Tests (rule "TEST"): tests that cannot fail, assert nothing meaningful, mock the thing under test,
   or skip the failure paths you flagged above.
Do not judge whether the ticket's acceptance criteria are met or tested; another reviewer does that.
Code that correctly does what an AC asks is not a defect.
