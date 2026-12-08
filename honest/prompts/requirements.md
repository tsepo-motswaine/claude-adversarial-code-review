Your focus: does the change do what the Jira ticket asks, and ONLY what it asks?

1. Acceptance criteria. For each numbered AC:
   - "status": does the CODE implement the behaviour? "met", "partial" or "not_met", judged from the diff
     itself (not from comments or the PR description). Judge behaviour only; test coverage goes in "tests".
   - "tests": paths of test files in the diff with a test that asserts this AC's behaviour. A test that
     does not actually assert the AC (e.g. only the happy path for an error-case AC) does not count.
     Leave empty if none. Missing tests are reported automatically; do not raise a separate finding.
2. YAGNI. Flag anything the ticket does not ask for: extra features, options, config flags, abstraction
   layers, "future-proof" interfaces with one implementation, unused parameters, dead code, new dependencies
   that a few lines would replace. Rule "YAGNI".
3. Requirements drift. Flag behaviour that contradicts the ticket or silently changes existing behaviour
   the ticket did not mention. Rule "AC".
