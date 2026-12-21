const meta = {
 name: 'buildy',
 description: 'Multi-item dev flow (any stack): code, local loop, review, CI, merge, docs, tracker; deploy on a person\'s word',
 whenToUse: 'Coding (features, fixes, QA-raised bugs or failedTesting tasks) with `buildy.minItems` (default 3) or more items, 2+ repos, or one large item (new feature, migrations, many screens)',
 phases: [
  { title: 'Spike', detail: 'rechy answers args.openQuestions first' },
  { title: 'Build', detail: 'a devy per area: code, goals doc, local loop, MRs, testing docs' },
  { title: 'Decide', detail: 'items waiting on an owner decision or ENV-FIX resume after it' },
  { title: 'Review', detail: 'a revy per devy (+ datay on migrations) while CI runs' },
  { title: 'Fix', detail: 'fix round (blocking, CI) + local tests; re-review, else a decide ask; ordered merge, tracker' },
  { title: 'Deploy', detail: 'merged work joins the deploy batch; a person says deploy <env>' },
  { title: 'Learn', detail: 'signals from this wave, cleanup (/learny makes lessons)' },
 ],
}

