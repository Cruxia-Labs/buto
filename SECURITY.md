# Security and break reports

Draft. Not published.

**What counts as a break.** A record that `buto verify` passes although one of
these is true:

- an admitted number differs from what its named run recomputes to;
- the test data or the training seeds do not derive from the recorded prediction;
- the child model does not reproduce from its recorded training settings;
- the parent model is not the pinned public parent, and the report does not say so.

**Out of scope.** Running many episodes and showing one. Cutting entries off the
end of a record. Stolen keys. Denial of service.

**How to report.** Use a private security advisory on the repository. Attach the
output of `buto verify --report`. That output contains no paths, host names or keys.
Do not attach a record that holds a reply from a paid model unless you are free to
share it.

**What to expect.** Best effort. No bounty and no response-time promise.
Good-faith research on your own copies is welcome.
