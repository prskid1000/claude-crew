const meta = {
 name: 'testy',
 description: 'Any test run (selection, smoke, regression, retest; local or test env) by checky: deployed tasks against their human testing docs, note audit, FAIL re-test, report, result rule',
 whenToUse: 'Deployed tasks on a test environment, each with a human testing doc, are to be tested by agents',
 phases: [
  { title: 'Prepare', detail: 'args.select: pokey.py prepare writes run.json; tasks not live are left out' },
  { title: 'Test', detail: 'one checky per guide; a pool per qa.lanes lane, one guide per device' },
  { title: 'Verify', detail: 'note audit, stronger retry, ENV-FIX (local items), re-test of every FAIL' },
  { title: 'Close', detail: 'report, tracker comment, result rule' },
  { title: 'Learn', detail: 'signals for /learny, cleanup' },
 ],
}

